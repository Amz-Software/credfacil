"""Relatórios de vendas e de solicitações (formulário e folha de impressão)."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import logging

from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db.models import Count, DecimalField, Exists, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import redirect
from django.utils import timezone
from django.views.generic import FormView, TemplateView

from vendas.forms import RelatorioSolicitacoesForm, RelatorioVendasForm
from vendas.models import Cliente, Loja, Pagamento, PreAnaliseRapida, Venda


logger = logging.getLogger(__name__)

ZERO = Decimal('0')

# Nome do TipoPagamento cujos pagamentos formam a coluna "Entrada em Dinheiro".
TIPO_PAGAMENTO_DINHEIRO = 'dinheiro'


def parse_filtro_sim_nao(valor):
    """Converte o valor de um filtro Sim/Não/Todos da querystring.

    'True'/'1' -> True, 'False'/'0' -> False; vazio ou qualquer outro -> None (Todos).
    """
    normalizado = (valor or '').strip().lower()
    if normalizado in ('true', '1'):
        return True
    if normalizado in ('false', '0'):
        return False
    return None


def _somar(vendas, atributo):
    return sum((getattr(venda, atributo) or ZERO for venda in vendas), ZERO)


def entrada_em_dinheiro_da_venda():
    """Expressão: soma dos pagamentos da venda cujo tipo é "Dinheiro" (0 quando não há).

    Subconsulta por venda para não multiplicar o valor quando a consulta de vendas
    faz join com produtos/análises (filtros) e usa `distinct()`.
    """
    dinheiro = DecimalField(max_digits=14, decimal_places=2)
    soma = (
        Pagamento.objects.filter(
            venda_id=OuterRef('pk'),
            tipo_pagamento__nome__iexact=TIPO_PAGAMENTO_DINHEIRO,
        )
        .order_by()
        .values('venda_id')
        .annotate(total=Sum('valor'))
        .values('total')
    )
    return Coalesce(Subquery(soma, output_field=dinheiro), Value(ZERO), output_field=dinheiro)


def _resumo_grupo_vendas(vendas):
    return {
        'quantidade': len(vendas),
        'valor': _somar(vendas, 'valor_total_venda'),
        'entrada': _somar(vendas, 'valor_entrada_cliente'),
        'juros': _somar(vendas, 'juros'),
        'repasse': _somar(vendas, 'repasse_logista'),
        'financiado': _somar(vendas, 'valor_financiado'),
    }


def resumo_comodato_vendas(vendas):
    """Separa quantidade e valores das vendas de comodato e das vendas comuns.

    No comodato o repasse ao lojista é zero: o valor financiado fica com a IPX
    (`comodato['financiado']`). Nas vendas comuns, `comum['repasse']` é o que vai ao lojista.
    """
    vendas = list(vendas)
    return {
        'comodato': _resumo_grupo_vendas([v for v in vendas if v.comodato]),
        'comum': _resumo_grupo_vendas([v for v in vendas if not v.comodato]),
    }


def repasse_no_pdf(comodato, repasse_logista):
    """Repasse mostrado nos PDFs de vendas: 0 no comodato; nas vendas comuns, o `repasse_logista`.

    No comodato o lojista não recebe repasse: a entrada é paga pelo cliente direto na loja e
    nunca passa pela IPX, então não entra em nenhuma soma de repasse. Só apresentação: o
    `repasse_logista` salvo e a baixa de repasse não mudam.
    """
    if comodato:
        return ZERO
    return repasse_logista or ZERO


def _clientes_quitados_por_loja(pagamento_ids):
    """Retorna IDs de clientes com pagamento IPX integralmente quitado por loja.

    `pagamento_ids` deve conter somente pagamentos que possuem ao menos uma
    parcela dentro do período selecionado. A quitação é avaliada sobre todas
    as parcelas do pagamento, e não apenas sobre as parcelas do período.
    """
    pagamento_ids = set(pagamento_ids)
    clientes_por_loja = defaultdict(set)
    if not pagamento_ids:
        return clientes_por_loja

    pagamentos_quitados = (
        Pagamento.objects.filter(
            id__in=pagamento_ids,
            tipo_pagamento__nome='IPX',
            venda__cliente_id__isnull=False,
        )
        .annotate(
            total_parcelas=Count('parcelas_pagamento', distinct=True),
            parcelas_pagas=Count(
                'parcelas_pagamento',
                filter=Q(parcelas_pagamento__pago=True),
                distinct=True,
            ),
        )
        .filter(total_parcelas__gt=0, total_parcelas=F('parcelas_pagas'))
        .values_list('venda__loja_id', 'venda__cliente_id')
        .distinct()
    )

    for loja_id, cliente_id in pagamentos_quitados:
        clientes_por_loja[loja_id].add(cliente_id)
    return clientes_por_loja


class RelatorioVendasView(PermissionRequiredMixin, FormView):
    template_name = 'relatorios/relatorio_vendas.html'
    form_class = RelatorioVendasForm
    permission_required = 'vendas.can_generate_report_sale'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['loja'] = self.request.session.get('loja_id')
        kwargs['user'] = self.request.user
        return kwargs


class RelatorioSolicitacoesView(PermissionRequiredMixin, FormView):
    template_name = 'relatorios/form_relatorio_solicitacao.html'
    form_class = RelatorioSolicitacoesForm
    permission_required = 'vendas.can_generate_report_sale'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['loja'] = self.request.session.get('loja_id')
        kwargs['user'] = self.request.user
        return kwargs


class FolhaRelatorioSolicitacoesView(PermissionRequiredMixin, TemplateView):
    template_name = 'relatorios/relatorio_solicitacoes.html'
    permission_required = 'vendas.can_generate_report_sale'

    def get(self, request, *args, **kwargs):
        # --- Extrai parâmetros ---
        data_inicial    = request.GET.get('data_inicial')
        data_final      = request.GET.get('data_final')
        produtos        = request.GET.getlist('produtos')
        marcas          = request.GET.getlist('marcas')
        iphone          = parse_filtro_sim_nao(request.GET.get('iphone'))
        vendedores      = request.GET.getlist('vendedores')
        loja_ids        = request.GET.getlist('lojas')
        status_solicitacao = request.GET.get('status_solicitacao')
        parcelas        = request.GET.get('parcelas')
        analise_serasa  = request.GET.get('analise_serasa')
        vr              = request.GET.get('venda_realizada', '').lower()
        analise_online  = request.GET.get('analise_online')
        comodato        = parse_filtro_sim_nao(request.GET.get('comodato'))

        filtros = {}
        user = request.user

        # status_solicitacao
        if status_solicitacao:
            filtros['analise_credito__status__in'] = status_solicitacao.split(',')

        # parcelas
        if parcelas:
            filtros['analise_credito__numero_parcelas__in'] = parcelas.split(',')

        # serasa
        if analise_serasa:
            filtros['comprovantes__restricao__in'] = analise_serasa.split(',')

        # venda realizada?
        if vr in ('true', '1'):
            filtros['analise_credito__venda__isnull'] = False
        elif vr in ('false', '0'):
            filtros['analise_credito__venda__isnull'] = True
            
        analise_online_normalizada = (analise_online or '').strip().lower()
        if analise_online_normalizada in ('true', 'false', '1', '0'):
            filtros['analise_credito__analise_online'] = analise_online_normalizada in ('true', '1')

        if comodato is not None:
            filtros['analise_credito__comodato'] = comodato

        # datas
        if data_inicial and data_final:
            di = datetime.strptime(data_inicial, '%Y-%m-%d')
            df = datetime.strptime(data_final, '%Y-%m-%d') + timedelta(days=1)
            filtros['criado_em__range'] = [
                timezone.make_aware(di),
                timezone.make_aware(df),
            ]
        elif data_inicial:
            di = datetime.strptime(data_inicial, '%Y-%m-%d')
            filtros['criado_em__gte'] = timezone.make_aware(di)
        elif data_final:
            df = datetime.strptime(data_final, '%Y-%m-%d')
            filtros['criado_em__lte'] = timezone.make_aware(df)

        # outros filtros simples
        if vendedores:
            filtros['analise_credito__criado_por__in'] = vendedores
        if produtos:
            filtros['analise_credito__produto__in'] = produtos
        if marcas:
            filtros['analise_credito__produto__marca__in'] = marcas
        if iphone is not None:
            filtros['analise_credito__produto__is_iphone'] = iphone

        # Loja: se não selecionou, pega a loja do usuário logado
        if loja_ids:
            filtros['loja__id__in'] = loja_ids
            self.loja = Loja.objects.filter(pk__in=loja_ids).first()
        else:
            loja_id = request.session.get('loja_id')
            if request.user.has_perm('vendas.can_view_all_stores'):
                # Usuário pode ver todas as lojas e não selecionou nenhuma: pega todas
                all_lojas = Loja.objects.values_list('id', flat=True)
                filtros['loja__id__in'] = list(all_lojas)
                self.loja = None
            elif loja_id:
                filtros['loja__id'] = loja_id
                self.loja = Loja.objects.filter(pk=loja_id).first()
            else:
                self.loja = None

        # executa consulta
        qs = Cliente.objects.filter(**filtros).distinct()
        if not qs.exists():
            messages.warning(request, 'Nenhuma solicitação encontrada com os filtros informados')
            return redirect('vendas:form_solicitacao_relatorio')

        # pré-carrega vendas para calcular totais
        self.solicitacoes = qs.prefetch_related('vendas')
        self.total_vendas = self.solicitacoes.count()

        self.total_valor = sum(
            venda.valor_total_venda
            for cliente in self.solicitacoes
            for venda in cliente.vendas.all()
        )
        self.total_repasse = sum(
            venda.repasse_logista
            for cliente in self.solicitacoes
            for venda in cliente.vendas.all()
        )
        self.total_entrada = sum(
            venda.valor_entrada_cliente
            for cliente in self.solicitacoes
            for venda in cliente.vendas.all()
        )
        self.total_juros = sum(
            venda.juros
            for cliente in self.solicitacoes
            for venda in cliente.vendas.all()
        )
        self.resumo_comodato = resumo_comodato_vendas(
            venda for cliente in self.solicitacoes for venda in cliente.vendas.all()
        )
        self.solicitacoes_comodato = self.solicitacoes.filter(analise_credito__comodato=True).count()

        # formata datas para exibição
        self.data_inicial_str = (
            datetime.strptime(data_inicial, '%Y-%m-%d').strftime('%d/%m/%Y')
            if data_inicial else None
        )
        if data_final:
            df_back = datetime.strptime(data_final, '%Y-%m-%d')
            self.data_final_str = df_back.strftime('%d/%m/%Y')
        else:
            self.data_final_str = None

        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update({
            'solicitacoes': self.solicitacoes,
            'total_vendas': self.total_vendas,
            'total_valor':   self.total_valor,
            'total_entrada': self.total_entrada,
            'total_repasse': self.total_repasse,
            'total_juros':   self.total_juros,
            'resumo_comodato': self.resumo_comodato,
            'solicitacoes_comodato': self.solicitacoes_comodato,
            'solicitacoes_comuns': self.total_vendas - self.solicitacoes_comodato,
            'data_inicial':  self.data_inicial_str,
            'data_final':    self.data_final_str,
            'lojas':         Loja.objects.filter(id__in=self.request.GET.getlist('lojas')) if self.loja else Loja.objects.all(),
        })
        return ctx


class FolhaRelatorioVendasView(PermissionRequiredMixin, TemplateView):
    template_name = 'relatorios/folha_relatorio_vendas.html'
    permission_required = 'vendas.can_generate_report_sale'

    def get(self, request, *args, **kwargs):
        # --- montamos filtros exatamente como antes ---
        data_inicial = request.GET.get('data_inicial')
        data_final = request.GET.get('data_final')
        produtos = request.GET.getlist('produtos')
        marcas = request.GET.getlist('marcas')
        iphone = parse_filtro_sim_nao(request.GET.get('iphone'))
        vendedores = request.GET.getlist('vendedores')
        analise_serasa = request.GET.getlist('analise_serasa')
        parcelas = request.GET.getlist('parcelas')
        loja_ids = request.GET.getlist('lojas')
        analise_online = request.GET.get('analise_online')
        comodato = parse_filtro_sim_nao(request.GET.get('comodato'))

        filtros = {}
        if comodato is not None:
            filtros['comodato'] = comodato

        # datas
        if data_inicial and data_final:
            di = datetime.strptime(data_inicial, '%Y-%m-%d')
            df = datetime.strptime(data_final, '%Y-%m-%d') + timedelta(days=1)
            filtros['data_venda__range'] = [
                timezone.make_aware(di),
                timezone.make_aware(df),
            ]
        elif data_inicial:
            di = datetime.strptime(data_inicial, '%Y-%m-%d')
            filtros['data_venda__gte'] = timezone.make_aware(di)
        elif data_final:
            df = datetime.strptime(data_final, '%Y-%m-%d')
            filtros['data_venda__lte'] = timezone.make_aware(df)

        # outros filtros simples
        if vendedores:
            filtros['vendedor__in'] = vendedores
        if analise_serasa:
            filtros['cliente__comprovantes__restricao__in'] = analise_serasa
        if parcelas:
            filtros['analises_credito_venda__numero_parcelas__in'] = parcelas
        if produtos:
            filtros['produtos__in'] = produtos
        if marcas:
            filtros['produtos__marca__in'] = marcas
        if iphone:
            filtros['produtos__is_iphone'] = True

        # Loja: se não selecionou, pega a loja do usuário logado
        if loja_ids:
            filtros['loja__id__in'] = loja_ids
            self.loja = Loja.objects.filter(pk__in=loja_ids).first()
        else:
            loja_id = request.session.get('loja_id')
            if request.user.has_perm('vendas.can_view_all_stores'):
                # Usuário pode ver todas as lojas e não selecionou nenhuma: pega todas
                all_lojas = Loja.objects.values_list('id', flat=True)
                filtros['loja__id__in'] = list(all_lojas)
                self.loja = None
            elif loja_id:
                filtros['loja__id'] = loja_id
                self.loja = Loja.objects.filter(pk=loja_id).first()
            else:
                self.loja = None
        
        analise_online_normalizada = (analise_online or '').strip().lower()
        if analise_online_normalizada in ('true', 'false', '1', '0'):
            filtros['analises_credito_venda__analise_online'] = analise_online_normalizada in ('true', '1')

        # faz a query
        segunda_compra_do_cliente = PreAnaliseRapida.objects.filter(
            cliente_gerado_id=OuterRef('cliente_id'), segunda_compra=True,
        )
        vendas = Venda.objects.filter(is_deleted=False, **filtros)
        if iphone is False:
            vendas = vendas.exclude(produtos__is_iphone=True)  # venda com algum iPhone não entra
        self.vendas = vendas.annotate(
            is_segunda_compra=Exists(segunda_compra_do_cliente),
            valor_entrada_dinheiro=entrada_em_dinheiro_da_venda(),
        ).distinct()

        # se não encontrou, redireciona antes de chamar get_context_data
        if not self.vendas.exists():
            messages.warning(request, 'Nenhuma venda encontrada com os filtros informados')
            return redirect('vendas:venda_relatorio')

        # pré-calcula totais para usar no contexto
        self.total_vendas = self.vendas.count()
        self.total_juros = sum(v.juros for v in self.vendas)
        self.total_valor = sum(v.valor_total_venda for v in self.vendas)
        self.total_entrada = sum(v.valor_entrada_cliente for v in self.vendas)
        self.total_entrada_dinheiro = sum((v.valor_entrada_dinheiro for v in self.vendas), ZERO)
        self.total_repasse = sum(v.repasse_logista for v in self.vendas)
        self.resumo_comodato = resumo_comodato_vendas(self.vendas)
        # No PDF o repasse do comodato é 0; a entrada fica fora da soma (ver repasse_no_pdf).
        self.total_repasse_pdf = sum((repasse_no_pdf(v.comodato, v.repasse_logista) for v in self.vendas), ZERO)

        # guarda strings formatadas
        self.data_inicial_str = datetime.strptime(data_inicial, '%Y-%m-%d').strftime("%d/%m/%Y") if data_inicial else None
        if data_final:
            df_back = datetime.strptime(data_final, '%Y-%m-%d')
            self.data_final_str = df_back.strftime("%d/%m/%Y")
        else:
            self.data_final_str = None

        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            'vendas': self.vendas,
            'total_vendas': self.total_vendas,
            'total_juros': self.total_juros,
            'total_valor': self.total_valor,
            'total_entrada': self.total_entrada,
            'total_entrada_dinheiro': self.total_entrada_dinheiro,
            'total_repasse': self.total_repasse,
            'total_repasse_pdf': self.total_repasse_pdf,
            'resumo_comodato': self.resumo_comodato,
            'data_inicial': self.data_inicial_str,
            'data_final': self.data_final_str,
            'lojas': Loja.objects.filter(id__in=self.request.GET.getlist('lojas')) if self.loja else Loja.objects.all(),
        })
        return context

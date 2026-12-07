"""PDF de um período de repasse: vendas da competência, total devido e repasses lançados.

Comodato: o repasse de uma venda de comodato é 0 no PDF. A entrada é paga pelo cliente
direto na loja (não passa pela IPX) e aparece na coluna "Entrada (paga na venda)", fora de
qualquer soma de repasse. É só apresentação: o valor salvo, a baixa do período
(`pagar_periodo`) e os demais relatórios continuam usando `repasse_logista`.
"""
from decimal import Decimal
from pathlib import Path

from django.http import HttpResponse
from django.template import Context, Engine
from django.utils import timezone

from backoffice_api.relatorios.pdf import TIPO_PDF, gerar_pdf, resposta_arquivo
from backoffice_api.vendas.pdfs import LOGO_IPIX, data, data_hora, formatar_cpf, imagem_estatica, moeda
from vendas.views.relatorios import resumo_comodato_vendas

from .repasse_periodo import ResumoDoPeriodo
from .servicos import ROTULOS_STATUS_REPASSE

PASTA_TEMPLATES = Path(__file__).resolve().parent / 'templates_pdf'
PASTA_BASE = Path(__file__).resolve().parent.parent / 'vendas' / 'templates_pdf'
_MOTOR = Engine(dirs=[str(PASTA_TEMPLATES), str(PASTA_BASE)], autoescape=True)
TEMPLATE = 'repasse_periodo.html'


def _produtos(venda) -> str:
    return ', '.join(item.produto.nome for item in venda.itens_venda.all())


def repasse_no_pdf(venda) -> Decimal:
    """Repasse mostrado no PDF: 0 no comodato (a entrada não é repasse); nas vendas comuns, o `repasse_logista` salvo."""
    if venda.comodato:
        return Decimal('0')
    return venda.repasse_logista or Decimal('0')


def _resumo_comodato(vendas: list) -> dict:
    """Resumo "Comodato x vendas comuns" do relatório web (repasse do comodato = 0)."""
    resumo = resumo_comodato_vendas(vendas)
    campos = ('quantidade', 'entrada', 'valor', 'juros', 'repasse', 'financiado')
    linhas = {
        grupo: {campo: moeda(valores[campo]) if campo != 'quantidade' else valores[campo] for campo in campos}
        for grupo, valores in resumo.items()
    }
    linhas['total'] = {
        campo: moeda(sum((resumo[g][campo] for g in ('comum', 'comodato')), Decimal('0')))
        for campo in ('entrada', 'valor', 'juros', 'repasse')
    }
    linhas['total']['quantidade'] = len(vendas)
    linhas['total']['financiado'] = linhas['comodato']['financiado']
    return linhas


def _contexto(resumo: ResumoDoPeriodo) -> dict:
    loja, periodo = resumo.loja, resumo.periodo
    lancado = sum((r.valor for r in resumo.repasses if r.status != 'cancelado'), Decimal('0'))
    total_pdf = sum((repasse_no_pdf(v) for v in resumo.vendas), Decimal('0'))
    return {
        'logo': imagem_estatica(LOGO_IPIX),
        'titulo': 'Repasse ao logista',
        'emitido_em': data_hora(timezone.now()),
        'loja': {'nome': loja.nome, 'endereco': loja.endereco or '', 'cnpj': loja.cnpj or ''},
        'periodo': {'data': data(periodo.data), 'inicio': data(periodo.inicio), 'fim': data(periodo.fim)},
        'vendas': [
            {
                'numero': venda.pk, 'data': data_hora(venda.data_venda), 'cliente': venda.cliente.nome,
                'cpf': formatar_cpf(venda.cliente.cpf), 'produtos': _produtos(venda),
                'comodato': venda.comodato, 'entrada': moeda(venda.valor_entrada_cliente),
                'repasse': moeda(repasse_no_pdf(venda)),
            }
            for venda in resumo.vendas
        ],
        'total': moeda(total_pdf),
        'tem_comodato': any(v.comodato for v in resumo.vendas),
        'resumo_comodato': _resumo_comodato(resumo.vendas),
        'repasses': [
            {
                'data': data(timezone.localtime(r.data).date()), 'valor': moeda(r.valor),
                'status': ROTULOS_STATUS_REPASSE.get(r.status, r.status), 'observacao': r.observacao or '',
            }
            for r in resumo.repasses
        ],
        'total_lancado': moeda(lancado),
    }


def resposta_pdf_do_periodo(resumo: ResumoDoPeriodo) -> HttpResponse:
    html = _MOTOR.get_template(TEMPLATE).render(Context(_contexto(resumo)))
    nome = f'repasse_{resumo.loja.pk}_{resumo.periodo.data:%Y%m%d}.pdf'
    return resposta_arquivo(gerar_pdf(html), TIPO_PDF, nome)

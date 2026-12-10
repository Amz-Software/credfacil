"""Opção de preço na solicitação e na venda (regra compartilhada de `vendas/services/opcao_preco.py`).

Exemplo da proposta: um aparelho com três opções 1200/350, 1300/550 e 1400/750 e a marca com
`Parcelamento` de 10x a 50% de juros.
"""
from decimal import Decimal

from django.test import TestCase

from backoffice_api.catalogo.servicos import simular_parcelas
from backoffice_api.credito.simulacao import simular_parcelamento
from estoque.models import EstoqueImei
from produtos.models import Marca, Parcelamento, Produto
from produtos.services.opcoes_preco import atualizar_principal, salvar_opcoes
from vendas.forms import AnaliseCreditoClienteForm
from vendas.models import AnaliseCreditoCliente, Loja, TipoPagamento
from vendas.services import ErroDeNegocio
from vendas.services.opcao_preco import (
    ErroDeCampo,
    congelar_opcao,
    resolver_opcao_da_analise,
    validar_entrada_da_opcao,
)
from vendas.services.proposta import calcular_proposta
from vendas.services.venda import (
    calcular_valores_venda,
    gerar_venda_da_analise,
    resumo_da_venda,
    sincronizar_comodato_da_venda,
)
from vendas.tests_services import criar_cliente, criar_usuario
from vendas.tests_apoio import dia_de_pagamento_valido

D = Decimal


class CenarioOpcoes:
    def montar(self):
        self.loja = Loja.objects.create(nome='loja centro')
        self.vendedor = criar_usuario('vendedor', self.loja, 'VENDEDOR')
        self.marca = Marca.objects.create(nome='Realme')
        Parcelamento.objects.create(
            marca=self.marca, qtd_vezes=10, porcentagem_juros=D('50'), porcentagem_desconto=D('5'),
        )
        self.produto = Produto.objects.create(nome='Realme C71', marca=self.marca)
        self.op1, self.op2, self.op3 = salvar_opcoes(self.produto, [
            {'valor': D('1200'), 'entrada_minima': D('350')},
            {'valor': D('1300'), 'entrada_minima': D('550')},
            {'valor': D('1400'), 'entrada_minima': D('750')},
        ])
        self.outro = Produto.objects.create(nome='Outro', marca=self.marca)
        (self.op_outro,) = salvar_opcoes(self.outro, [{'valor': D('900'), 'entrada_minima': D('100')}])
        TipoPagamento.objects.get_or_create(nome='ENTRADA', defaults={'caixa': True})
        TipoPagamento.objects.get_or_create(nome='IPX', defaults={'parcelas': True})

    def analise(self, opcao=None, *, cpf='11122233344', **campos):
        cliente = criar_cliente(self.loja, cpf=cpf)
        imei = EstoqueImei.objects.create(produto=self.produto, imei=f'35{cpf}0', loja=self.loja)
        analise = AnaliseCreditoCliente(
            cliente=cliente, produto=self.produto, loja=self.loja, status='A', status_aplicativo='I',
            imei=imei, data_pagamento=dia_de_pagamento_valido(), numero_parcelas='10', **campos,
        )
        congelar_opcao(analise, opcao)
        analise.save()
        return analise


class ResolverOpcaoTests(CenarioOpcoes, TestCase):
    def setUp(self):
        self.montar()

    def test_sem_opcao_vale_a_principal(self):
        self.assertEqual(resolver_opcao_da_analise(self.produto, None), self.op1)

    def test_opcao_enviada(self):
        self.assertEqual(resolver_opcao_da_analise(self.produto, str(self.op2.pk)), self.op2)

    def test_opcao_de_outro_produto_inativa_ou_invalida(self):
        analise = self.analise(self.op3)
        salvar_opcoes(self.produto, [  # tira a 1400/750: usada, fica inativa
            {'id': self.op1.pk, 'valor': D('1200'), 'entrada_minima': D('350')},
            {'id': self.op2.pk, 'valor': D('1300'), 'entrada_minima': D('550')},
        ])
        for opcao_id in (self.op_outro.pk, self.op3.pk, 'abc', 999999):
            with self.subTest(opcao_id=opcao_id), self.assertRaises(ErroDeCampo) as erro:
                resolver_opcao_da_analise(self.produto, opcao_id)
            self.assertEqual(erro.exception.campo, 'opcao_preco')
        # A já gravada continua aceita, mesmo inativa, se não mudou.
        analise.refresh_from_db()
        self.assertEqual(resolver_opcao_da_analise(self.produto, self.op3.pk, analise), self.op3)

    def test_produto_sem_opcao(self):
        sem_opcao = Produto.objects.create(nome='Sem preço', marca=self.marca)
        with self.assertRaises(ErroDeCampo) as erro:
            resolver_opcao_da_analise(sem_opcao, None)
        self.assertEqual(erro.exception.campo, 'produto')

    def test_edicao_sem_opcao_mantem_a_gravada_e_a_antiga_continua_sem(self):
        analise = self.analise(self.op2)
        self.assertEqual(resolver_opcao_da_analise(self.produto, None, analise), self.op2)
        antiga = self.analise(None, cpf='99988877766')
        self.assertIsNone(resolver_opcao_da_analise(self.produto, None, antiga))
        # Produto trocado: a principal do novo.
        self.assertEqual(resolver_opcao_da_analise(self.outro, None, analise), self.op_outro)

    def test_trava_da_entrada(self):
        validar_entrada_da_opcao(None, D('1300'), D('550'))
        validar_entrada_da_opcao(D('550'), D('1300'), D('550'))
        validar_entrada_da_opcao(D('1300'), D('1300'), D('550'))
        for entrada in (D('500'), D('1300.01')):
            with self.subTest(entrada=entrada), self.assertRaises(ErroDeCampo) as erro:
                validar_entrada_da_opcao(entrada, D('1300'), D('550'))
            self.assertEqual(erro.exception.campo, 'entrada_informada')
        with self.assertRaisesMessage(ErroDeCampo, 'R$ 550,00'):
            validar_entrada_da_opcao(D('500'), D('1300'), D('550'))


class FormularioDaSolicitacaoTests(CenarioOpcoes, TestCase):
    """`AnaliseCreditoClienteForm`: usado pela API do vendedor, tela Django e backoffice."""

    def setUp(self):
        self.montar()
        self.analista = criar_usuario('analista', self.loja, 'ANALISTA')

    def form(self, instance=None, user=None, **dados):
        base = {'produto': self.produto.pk, 'data_pagamento': dia_de_pagamento_valido(), 'numero_parcelas': '10'}
        return AnaliseCreditoClienteForm(
            {**base, **dados}, instance=instance, user=user or self.vendedor, loja=self.loja,
        )

    def gravar(self, form):
        self.assertTrue(form.is_valid(), form.errors)
        analise = form.save(commit=False)
        if analise.cliente_id is None:
            analise.cliente = criar_cliente(self.loja, cpf='55566677788')
        analise.loja = self.loja
        analise.save()
        return analise

    def test_cria_com_a_opcao_escolhida_e_congela(self):
        analise = self.gravar(self.form(opcao_preco=self.op2.pk, entrada_informada='700'))
        self.assertEqual((analise.opcao_preco, analise.valor_produto, analise.entrada_minima),
                         (self.op2, D('1300'), D('550')))
        self.assertEqual(analise.entrada_informada, D('700'))

    def test_cria_sem_opcao_usa_a_principal(self):
        analise = self.gravar(self.form())
        self.assertEqual((analise.opcao_preco, analise.valor_produto, analise.entrada_minima),
                         (self.op1, D('1200'), D('350')))

    def test_erros_por_campo(self):
        casos = [
            ({'opcao_preco': self.op_outro.pk}, 'opcao_preco'),
            ({'opcao_preco': self.op2.pk, 'entrada_informada': '500'}, 'entrada_informada'),
            ({'opcao_preco': self.op2.pk, 'entrada_informada': '1300.01'}, 'entrada_informada'),
        ]
        for dados, campo in casos:
            with self.subTest(dados=dados):
                form = self.form(**dados)
                self.assertFalse(form.is_valid())
                self.assertIn(campo, form.errors)
        sem_opcao = Produto.objects.create(nome='Sem preço', marca=self.marca)
        form = self.form(produto=sem_opcao.pk)
        self.assertFalse(form.is_valid())
        self.assertIn('produto', form.errors)

    def test_edicao_de_outro_campo_nao_trava_solicitacao_antiga(self):
        antiga = self.analise(None, entrada_informada=D('100'))  # abaixo da mínima atual (350)
        antiga.status = 'EA'
        antiga.save()
        form = self.form(instance=antiga, user=self.analista, entrada_informada='100', data_pagamento='20')
        analise = self.gravar(form)
        self.assertIsNone(analise.opcao_preco)
        self.assertIsNone(analise.valor_produto)

    def test_analista_troca_a_opcao_antes_da_venda(self):
        analise = self.analise(self.op1)
        analise.status = 'EA'
        analise.save()
        analise = self.gravar(self.form(instance=analise, user=self.analista, opcao_preco=self.op3.pk))
        self.assertEqual((analise.opcao_preco, analise.valor_produto, analise.entrada_minima),
                         (self.op3, D('1400'), D('750')))

    def test_trocar_o_produto_com_a_opcao_antiga_no_corpo_usa_a_principal_do_novo(self):
        analise = self.analise(self.op2)
        analise = self.gravar(self.form(
            instance=analise, user=self.analista, produto=self.outro.pk, opcao_preco=self.op2.pk,
        ))
        self.assertEqual((analise.opcao_preco, analise.valor_produto), (self.op_outro, D('900')))


class VendaPelaOpcaoTests(CenarioOpcoes, TestCase):
    def setUp(self):
        self.montar()

    def gerar(self, analise):
        return gerar_venda_da_analise(analise.cliente, self.vendedor, bloquear_imei_de_venda_cancelada=True)

    def test_venda_com_cada_uma_das_tres_opcoes(self):
        # (valor − mínima) × 1,5 em 10x; repasse = valor − entrada
        esperados = {
            0: (D('350'), D('1275.00'), D('850.00')),
            1: (D('550'), D('1125.00'), D('750.00')),
            2: (D('750'), D('975.00'), D('650.00')),
        }
        for i, opcao in enumerate((self.op1, self.op2, self.op3)):
            with self.subTest(opcao=str(opcao)):
                venda = self.gerar(self.analise(opcao, cpf=f'1112223334{i}'))
                entrada, ipx, repasse = esperados[i]
                self.assertEqual(venda.pagamentos.get(tipo_pagamento__nome='ENTRADA').valor, entrada)
                self.assertEqual(venda.pagamentos.get(tipo_pagamento__nome='IPX').valor, ipx)
                self.assertEqual(venda.repasse_logista, repasse)

    def test_opcao_editada_depois_nao_muda_a_venda(self):
        analise = self.analise(self.op2)
        salvar_opcoes(self.produto, [
            {'id': self.op1.pk, 'valor': D('1200'), 'entrada_minima': D('350')},
            {'id': self.op2.pk, 'valor': D('1350'), 'entrada_minima': D('600')},
            {'id': self.op3.pk, 'valor': D('1400'), 'entrada_minima': D('750')},
        ])
        analise.refresh_from_db()
        venda = self.gerar(analise)
        self.assertEqual(venda.repasse_logista, D('750.00'))
        self.assertEqual(venda.pagamentos.get(tipo_pagamento__nome='ENTRADA').valor, D('550.00'))

    def test_analise_antiga_sem_congelados_usa_o_produto(self):
        venda = self.gerar(self.analise(None))
        self.assertEqual(venda.repasse_logista, D('850.00'))  # 1200 − 350, como hoje

    def test_entrada_fora_da_faixa_na_geracao(self):
        for entrada in (D('500'), D('1300.01')):
            with self.subTest(entrada=entrada):
                analise = AnaliseCreditoCliente(produto=self.produto, numero_parcelas='10', entrada_informada=entrada)
                congelar_opcao(analise, self.op2)
                with self.assertRaises(ErroDeNegocio):
                    calcular_valores_venda(analise)

    def test_comodato_liga_e_desliga_pelo_preco_da_analise(self):
        venda = self.gerar(self.analise(self.op2))
        atualizar_principal(self.produto, D('2000'), D('100'))  # muda o espelho do produto
        sincronizar_comodato_da_venda(venda, True)
        self.assertEqual(venda.repasse_logista, D('0'))
        venda = type(venda).objects.get(pk=venda.pk)
        self.assertEqual(venda.valor_financiado, D('750.00'))
        sincronizar_comodato_da_venda(venda, False)
        venda.refresh_from_db()
        self.assertEqual(venda.repasse_logista, D('750.00'))

    def test_mesmos_numeros_em_resumo_simulacoes_e_proposta(self):
        analise = self.analise(self.op2, entrada_informada=D('600'))
        resumo = resumo_da_venda(analise)
        credito = simular_parcelamento(analise)['selecionada']
        catalogo = next(o for o in simular_parcelas(self.produto, D('600'), opcao=self.op2)['opcoes'] if o['qtd_vezes'] == 10)
        proposta = calcular_proposta(self.produto, opcao=self.op2, entrada=D('600'), numero_parcelas=10)

        self.assertEqual(resumo['valor_produto'], '1300.00')
        self.assertEqual(resumo['total_financiado'], '1050.00')  # (1300 − 600) × 1,5
        self.assertEqual(D(credito['valor_total']), D(resumo['total_financiado']))
        self.assertEqual(catalogo['valor_total'], D(resumo['total_financiado']))
        self.assertEqual(proposta.total_financiado, D(resumo['total_financiado']))
        self.assertEqual(
            {D(resumo['valor_parcela']), D(credito['valor_parcela']), catalogo['valor_parcela'], proposta.valor_parcela},
            {D('105.00')},
        )
        self.assertEqual(proposta.preco, D('1300.00'))


class EdicaoDePagamentosDaVendaTests(CenarioOpcoes, TestCase):
    """`VendaEdicaoEspecialView._preco_base`: venda de análise usa o preço congelado."""

    def setUp(self):
        self.montar()

    def preco_base(self, venda, produto):
        from vendas.views.vendas import VendaEdicaoEspecialView

        view = VendaEdicaoEspecialView()
        view.object = venda
        return view._preco_base(produto)

    def test_venda_de_analise_usa_preco_e_entrada_da_analise(self):
        analise = self.analise(self.op2, entrada_informada=D('600'))
        venda = gerar_venda_da_analise(analise.cliente, self.vendedor, bloquear_imei_de_venda_cancelada=True)
        atualizar_principal(self.produto, D('2000'), D('100'))
        self.produto.refresh_from_db()
        self.assertEqual(self.preco_base(venda, self.produto), (D('1300'), D('600')))

    def test_venda_manual_usa_o_produto(self):
        from vendas.models import Venda

        venda = Venda.objects.create(
            cliente=criar_cliente(self.loja, cpf='22233344455'), vendedor=self.vendedor, loja=self.loja,
            repasse_logista=D('0'),
        )
        self.produto.refresh_from_db()
        self.assertEqual(self.preco_base(venda, self.produto), (D('1200.00'), D('350.00')))

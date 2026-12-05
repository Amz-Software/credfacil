"""Opção de preço na tela do analista: lista, detalhe, simulação, opções de edição e edição."""
from decimal import Decimal

from produtos.services.opcoes_preco import salvar_opcoes
from vendas.models import AnaliseCreditoCliente, Venda
from vendas.services.opcao_preco import congelar_opcao

from .fabricas import CenarioCredito

D = Decimal


class OpcaoNoCreditoTests(CenarioCredito):
    def setUp(self):
        super().setUp()
        # Mesmo produto (marca com 10x a 20%) com três opções; a principal continua 1200/200.
        self.op1, self.op2, self.op3 = salvar_opcoes(self.produto, [
            {'valor': D('1200'), 'entrada_minima': D('200')},
            {'valor': D('1300'), 'entrada_minima': D('550')},
            {'valor': D('1400'), 'entrada_minima': D('750')},
        ])
        self.analise = self.sol_a.analise_credito
        congelar_opcao(self.analise, self.op2)
        self.analise.save()

    def test_lista_e_detalhe_usam_o_preco_da_analise(self):
        salvar_opcoes(self.produto, [  # catálogo muda depois: a análise não muda
            {'id': self.op1.pk, 'valor': D('1200'), 'entrada_minima': D('200')},
            {'id': self.op2.pk, 'valor': D('1350'), 'entrada_minima': D('600')},
            {'id': self.op3.pk, 'valor': D('1400'), 'entrada_minima': D('750')},
        ])
        cliente = self.logar(self.analista)

        item = next(i for i in cliente.get(self.url()).json()['results'] if i['id'] == self.sol_a.pk)
        self.assertEqual((item['valor'], item['entrada']), ('1300.00', '550.00'))

        detalhe = cliente.get(self.url(self.sol_a.pk)).json()
        analise = detalhe['analise']
        self.assertEqual((analise['opcao_preco'], analise['valor_produto'], analise['entrada_minima']),
                         (self.op2.pk, '1300.00', '550.00'))
        parcelamento = detalhe['parcelamento']
        self.assertEqual((parcelamento['valor_produto'], parcelamento['entrada_minima']), ('1300.00', '550.00'))
        # (1300 − 550) × 1,2 = 900 em 10x
        self.assertEqual(parcelamento['selecionada']['valor_total'], '900.00')

    def test_solicitacao_antiga_continua_lendo_o_produto(self):
        AnaliseCreditoCliente.objects.filter(pk=self.analise.pk).update(
            opcao_preco=None, valor_produto=None, entrada_minima=None,
        )
        analise = self.logar(self.analista).get(self.url(self.sol_a.pk)).json()['analise']
        self.assertEqual((analise['opcao_preco'], analise['valor_produto'], analise['entrada_minima']),
                         (None, '1200.00', '200.00'))

    def test_opcoes_de_edicao_trazem_ativas_e_a_gravada(self):
        salvar_opcoes(self.produto, [  # a 1300/550 em uso fica inativa
            {'id': self.op1.pk, 'valor': D('1200'), 'entrada_minima': D('200')},
            {'id': self.op3.pk, 'valor': D('1400'), 'entrada_minima': D('750')},
        ])
        resposta = self.logar(self.analista).get(self.url(self.sol_a.pk, 'opcoes-edicao'))

        self.assertEqual(resposta.status_code, 200, resposta.content)
        produto = next(p for p in resposta.json()['produtos'] if p['id'] == self.produto.pk)
        self.assertEqual(
            [(o['id'], o['valor'], o['ativo']) for o in produto['opcoes_preco']],
            [(self.op1.pk, '1200.00', True), (self.op3.pk, '1400.00', True), (self.op2.pk, '1300.00', False)],
        )

    def test_analista_troca_a_opcao_e_a_simulacao_acompanha(self):
        cliente = self.logar(self.analista)
        resposta = cliente.patch(self.url(self.sol_a.pk), {'opcao_preco': self.op3.pk}, format='json')

        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.analise.refresh_from_db()
        self.assertEqual((self.analise.opcao_preco, self.analise.valor_produto, self.analise.entrada_minima),
                         (self.op3, D('1400.00'), D('750.00')))
        parcelamento = cliente.get(self.url(self.sol_a.pk)).json()['parcelamento']
        self.assertEqual(parcelamento['selecionada']['valor_total'], '780.00')  # (1400 − 750) × 1,2

    def test_trava_da_entrada_e_opcao_invalida(self):
        cliente = self.logar(self.analista)
        for corpo, campo in (
            ({'opcao_preco': self.op3.pk, 'entrada_informada': '700'}, 'entrada_informada'),
            ({'entrada_informada': '1300.01'}, 'entrada_informada'),
            ({'opcao_preco': 999999}, 'opcao_preco'),
        ):
            with self.subTest(corpo=corpo):
                resposta = cliente.patch(self.url(self.sol_a.pk), corpo, format='json')
                self.assertEqual(resposta.status_code, 400, resposta.content)
                self.assertIn(campo, resposta.json()['erro']['campos'])
        self.analise.refresh_from_db()
        self.assertEqual(self.analise.opcao_preco, self.op2)
        resposta = cliente.patch(self.url(self.sol_a.pk), {'entrada_informada': '800'}, format='json')
        self.assertEqual(resposta.status_code, 200, resposta.content)

    def test_trava_apos_a_venda(self):
        venda = Venda.objects.create(cliente=self.sol_a, vendedor=self.vendedor, loja=self.loja_a, repasse_logista=0)
        self.analise.venda = venda
        self.analise.save()

        resposta = self.logar(self.admin).patch(self.url(self.sol_a.pk), {'opcao_preco': self.op3.pk}, format='json')

        self.assertEqual(resposta.status_code, 400, resposta.content)
        self.assertIn('opcao_preco', resposta.json()['erro']['campos'])
        self.analise.refresh_from_db()
        self.assertEqual(self.analise.opcao_preco, self.op2)

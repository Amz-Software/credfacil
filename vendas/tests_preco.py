"""`preco_da_analise`: valores congelados na análise; análise antiga cai no produto."""
from decimal import Decimal

from django.test import TestCase

from produtos.models import Produto
from produtos.services.opcoes_preco import salvar_opcoes
from vendas.models import AnaliseCreditoCliente
from vendas.services.preco import preco_da_analise

D = Decimal


class PrecoDaAnaliseTests(TestCase):
    def setUp(self):
        self.produto = Produto.objects.create(nome='Realme C71', valor=D('1200'), entrada_cliente=D('350'))
        self.principal, self.segunda = salvar_opcoes(
            self.produto,
            [{'valor': D('1200'), 'entrada_minima': D('350')}, {'valor': D('1300'), 'entrada_minima': D('550')}],
        )

    def test_analise_antiga_sem_congelados_usa_o_produto(self):
        analise = AnaliseCreditoCliente(produto=self.produto)
        self.assertEqual(preco_da_analise(analise), (D('1200'), D('350')))

    def test_produto_sem_valor(self):
        analise = AnaliseCreditoCliente(produto=Produto(nome='Sem valor', valor=None))
        self.assertEqual(preco_da_analise(analise), (None, D('0')))

    def test_congelados_valem_mesmo_depois_de_editar_a_opcao(self):
        analise = AnaliseCreditoCliente(
            produto=self.produto, opcao_preco=self.segunda,
            valor_produto=self.segunda.valor, entrada_minima=self.segunda.entrada_minima,
        )
        salvar_opcoes(
            self.produto,
            [{'id': self.segunda.pk, 'valor': D('1350'), 'entrada_minima': D('600')},
             {'id': self.principal.pk, 'valor': D('1200'), 'entrada_minima': D('350')}],
        )
        self.produto.refresh_from_db()
        self.assertEqual(self.produto.valor, D('1350'))
        self.assertEqual(preco_da_analise(analise), (D('1300'), D('550')))

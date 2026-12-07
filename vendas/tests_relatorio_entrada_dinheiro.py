"""Relatório de vendas (folha): coluna "Entrada em Dinheiro".

Entrada em dinheiro = soma, por venda, dos pagamentos cujo tipo se chama "Dinheiro"
(sem diferenciar maiúsculas). Venda com pagamento misto mostra só a parte em
dinheiro; venda sem pagamento em dinheiro mostra 0,00.
"""

from datetime import date
from decimal import Decimal

from vendas.models import Pagamento, ProdutoVenda, TipoPagamento
from vendas.tests_relatorio_comodato import RelatorioComodatoCenario
from vendas.views import FolhaRelatorioVendasView


class RelatorioVendasEntradaDinheiroTests(RelatorioComodatoCenario):
    """Cenário herdado: duas vendas com ENTRADA R$ 200 + IPX R$ 1.200, sem dinheiro."""

    def setUp(self):
        super().setUp()
        self.tipo_dinheiro = TipoPagamento.objects.create(nome='Dinheiro', caixa=True)

    def _pagamento(self, venda, tipo, valor):
        return Pagamento.objects.create(
            venda=venda, tipo_pagamento=tipo, valor=valor, parcelas=1,
            loja=self.loja, data_primeira_parcela=date.today(),
        )

    def _por_venda(self, response):
        return {v.pk: v.valor_entrada_dinheiro for v in response.context_data['vendas']}

    def test_venda_sem_pagamento_em_dinheiro_mostra_zero(self):
        response = self._get(FolhaRelatorioVendasView)

        self.assertEqual(
            self._por_venda(response),
            {self.venda_comum.pk: Decimal('0'), self.venda_comodato.pk: Decimal('0')},
        )
        self.assertEqual(response.context_data['total_entrada_dinheiro'], Decimal('0'))

    def test_venda_mista_mostra_so_a_parte_em_dinheiro(self):
        # Arrange: a venda comum já tem ENTRADA 200 + IPX 1.200; ganha 150 em dinheiro
        self._pagamento(self.venda_comum, self.tipo_dinheiro, Decimal('150.00'))

        # Act
        response = self._get(FolhaRelatorioVendasView)

        # Assert
        self.assertEqual(self._por_venda(response)[self.venda_comum.pk], Decimal('150.00'))
        self.assertEqual(self._por_venda(response)[self.venda_comodato.pk], Decimal('0'))
        self.assertEqual(response.context_data['total_entrada_dinheiro'], Decimal('150.00'))

    def test_soma_varios_pagamentos_em_dinheiro_e_ignora_caixa_do_nome(self):
        outro_tipo_dinheiro = TipoPagamento.objects.create(nome='DINHEIRO', caixa=True)
        self._pagamento(self.venda_comum, self.tipo_dinheiro, Decimal('100.00'))
        self._pagamento(self.venda_comum, outro_tipo_dinheiro, Decimal('50.50'))
        self._pagamento(self.venda_comodato, self.tipo_dinheiro, Decimal('30.00'))

        response = self._get(FolhaRelatorioVendasView)

        self.assertEqual(self._por_venda(response)[self.venda_comum.pk], Decimal('150.50'))
        self.assertEqual(self._por_venda(response)[self.venda_comodato.pk], Decimal('30.00'))
        self.assertEqual(response.context_data['total_entrada_dinheiro'], Decimal('180.50'))

    def test_join_de_produtos_no_filtro_nao_duplica_o_valor(self):
        # Dois itens do mesmo produto: o filtro por produto junta a venda duas vezes
        ProdutoVenda.objects.create(
            venda=self.venda_comum, produto=self.produto, valor_unitario=Decimal('1200.00'),
            quantidade=1, loja=self.loja,
        )
        self._pagamento(self.venda_comum, self.tipo_dinheiro, Decimal('150.00'))

        response = self._get(FolhaRelatorioVendasView, {'produtos': [self.produto.pk]})

        self.assertEqual(self._por_venda(response)[self.venda_comum.pk], Decimal('150.00'))
        self.assertEqual(response.context_data['total_entrada_dinheiro'], Decimal('150.00'))

    def test_nao_altera_os_totais_existentes(self):
        self._pagamento(self.venda_comum, self.tipo_dinheiro, Decimal('150.00'))

        response = self._get(FolhaRelatorioVendasView)

        # ENTRADA continua sendo só o tipo ENTRADA; o valor total passa a contar o dinheiro
        # pela regra que já existia (pagamentos que não são `nao_contabilizar`).
        self.assertEqual(response.context_data['total_entrada'], Decimal('400.00'))
        self.assertEqual(response.context_data['total_repasse'], Decimal('1000.00'))
        self.assertEqual(response.context_data['total_valor'], Decimal('2950.00'))

    def test_folha_mostra_coluna_e_total(self):
        self._pagamento(self.venda_comum, self.tipo_dinheiro, Decimal('150.00'))

        html = self._get(FolhaRelatorioVendasView).render().content.decode()

        self.assertIn('<th>Entrada em Dinheiro</th>', html)
        self.assertIn('<td>R$ 150,00</td>', html)
        self.assertIn('<td>R$ 0,00</td>', html)
        self.assertIn('Total Entrada em Dinheiro: R$ 150,00', html)
        # colunas existentes continuam lá
        for coluna in ('Entrada (paga na venda)', 'Valor de Repasse'):
            self.assertIn(f'<th>{coluna}</th>', html)
        for coluna in ('Valor Total', 'Valor Juros'):
            self.assertNotIn(f'<th>{coluna}</th>', html)
        self.assertNotIn('Total Valor:', html)
        self.assertNotIn('Total Juros:', html)

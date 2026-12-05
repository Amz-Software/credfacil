"""Simulação livre de produto (valor, entrada, juros, parcelas e desconto editáveis) e o PDF dela."""
from decimal import Decimal

from backoffice_api.models import RegistroAuditoria
from backoffice_api.tests.fabricas import cliente_logado, criar_usuario
from backoffice_api.tests.pdf import A4_PAISAGEM, tamanho_da_pagina
from produtos.models import Parcelamento, Produto
from vendas.models import Venda
from vendas.services.venda import calcular_financiamento

from .test_produtos import VER, ProdutosBase, url_produto

TRES_OPCOES = [
    {'qtd_vezes': 2, 'porcentagem_juros': '10'},
    {'qtd_vezes': 7, 'porcentagem_juros': '35', 'porcentagem_desconto': '0'},
    {'qtd_vezes': 10, 'porcentagem_juros': '50'},
]


def url_livre(produto, pdf: bool = False) -> str:
    return url_produto(produto, 'simulacao-livre/pdf' if pdf else 'simulacao-livre')


class SimulacaoLivreBase(ProdutosBase):
    def setUp(self):
        self.cliente = cliente_logado(criar_usuario('vend', permissoes=VER, lojas=(self.loja_a,)))

    def simular(self, corpo: dict, produto=None, cliente=None, **extra):
        return (cliente or self.cliente).post(url_livre(produto or self.produto), corpo, format='json', **extra)


class CalculoDaSimulacaoLivreTests(SimulacaoLivreBase):
    def test_calcula_todas_as_opcoes_na_ordem_enviada(self):
        corpo = {'valor': '1000', 'entrada': '200', 'porcentagem_desconto': '5', 'parcelamentos': TRES_OPCOES}
        resposta = self.simular(corpo)
        self.assertEqual(resposta.status_code, 200, resposta.content)
        dados = resposta.json()
        self.assertEqual((dados['valor'], dados['entrada'], dados['entrada_minima']), ('1000.00', '200.00', '200.00'))
        self.assertFalse(dados['entrada_abaixo_da_minima'])
        self.assertEqual(dados['avisos'], [])
        self.assertEqual(dados['opcoes'], [
            {'qtd_vezes': 2, 'porcentagem_juros': '10.00', 'porcentagem_desconto': '5.00',
             'valor_financiado': '800.00', 'valor_total': '880.00', 'valor_parcela': '440.00'},
            {'qtd_vezes': 7, 'porcentagem_juros': '35.00', 'porcentagem_desconto': '0.00',
             'valor_financiado': '800.00', 'valor_total': '1080.00', 'valor_parcela': '154.29'},
            {'qtd_vezes': 10, 'porcentagem_juros': '50.00', 'porcentagem_desconto': '5.00',
             'valor_financiado': '800.00', 'valor_total': '1200.00', 'valor_parcela': '120.00'},
        ])
        self.assertEqual(dados['produto']['id'], self.produto.pk)
        self.assertEqual(dados['produto']['marca']['nome'], 'Samsung')

    def test_valor_e_entrada_ausentes_usam_o_cadastro_e_desconto_padrao_zero(self):
        dados = self.simular({'parcelamentos': [{'qtd_vezes': 4, 'porcentagem_juros': '20'}]}).json()
        self.assertEqual((dados['valor'], dados['entrada']), ('1000.00', '200.00'))
        self.assertEqual(dados['opcoes'][0]['porcentagem_desconto'], '0.00')

    def test_mesmo_resultado_da_simulacao_pela_tabela(self):
        tabela = self.cliente.get(url_produto(self.produto)).json()['simulacao']['opcoes']
        sugeridas = [
            {k: opcao[k] for k in ('qtd_vezes', 'porcentagem_juros', 'porcentagem_desconto')} for opcao in tabela
        ]
        livre = self.simular({'parcelamentos': sugeridas}).json()['opcoes']
        self.assertEqual(livre, tabela)

    def test_independe_da_tabela_da_marca(self):
        cliente = cliente_logado(criar_usuario('gerente', permissoes=VER, gerente_de=(self.loja_b,)))
        self.assertFalse(Parcelamento.objects.filter(marca=self.da_loja_b.marca).exists())
        resposta = self.simular({'parcelamentos': [{'qtd_vezes': 3, 'porcentagem_juros': '0'}]},
                                produto=self.da_loja_b, cliente=cliente)
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(resposta.json()['opcoes'][0]['valor_parcela'], '266.67')

    def test_aceita_qtd_vezes_repetida_e_120_parcelas(self):
        corpo = {'parcelamentos': [
            {'qtd_vezes': 120, 'porcentagem_juros': '0'}, {'qtd_vezes': 120, 'porcentagem_juros': '100'},
        ]}
        opcoes = self.simular(corpo).json()['opcoes']
        self.assertEqual([o['valor_total'] for o in opcoes], ['800.00', '1600.00'])

    def test_nao_grava_nada(self):
        antes = Produto.objects.values().get(pk=self.produto.pk)
        auditoria, parcelamentos = RegistroAuditoria.objects.count(), Parcelamento.objects.count()
        corpo = {'valor': '5000', 'entrada': '0', 'parcelamentos': TRES_OPCOES}
        self.assertEqual(self.simular(corpo).status_code, 200)
        self.assertEqual(Produto.objects.values().get(pk=self.produto.pk), antes)
        self.assertEqual((RegistroAuditoria.objects.count(), Parcelamento.objects.count()), (auditoria, parcelamentos))
        self.assertFalse(Venda.objects.exists())

    def test_conta_compartilhada_com_a_venda(self):
        self.assertEqual(
            calcular_financiamento(Decimal('1000'), Decimal('200'), Decimal('20')),
            (Decimal('800'), Decimal('960')),
        )


class AvisosDaSimulacaoLivreTests(SimulacaoLivreBase):
    def test_entrada_abaixo_da_minima_e_aceita_com_aviso(self):
        resposta = self.simular({'entrada': '150', 'parcelamentos': [{'qtd_vezes': 4, 'porcentagem_juros': '20'}]})
        self.assertEqual(resposta.status_code, 200, resposta.content)
        dados = resposta.json()
        self.assertTrue(dados['entrada_abaixo_da_minima'])
        self.assertEqual(dados['avisos'], [
            'Entrada de R$ 150,00 abaixo da mínima do produto (R$ 200,00): a venda não aceita esse valor.'
        ])
        self.assertEqual(dados['opcoes'][0]['valor_financiado'], '850.00')

    def test_entrada_igual_ao_valor_zera_as_opcoes(self):
        dados = self.simular({'entrada': '1000', 'parcelamentos': [{'qtd_vezes': 4, 'porcentagem_juros': '20'}]}).json()
        self.assertIn('A entrada cobre o valor todo: não há valor a financiar.', dados['avisos'])
        self.assertEqual(dados['opcoes'][0]['valor_parcela'], '0.00')

    def test_aviso_formata_milhar(self):
        Produto.objects.filter(pk=self.produto.pk).update(entrada_cliente=Decimal('2000'))
        aviso = self.simular({'valor': '12500', 'entrada': '1234.5',
                              'parcelamentos': [{'qtd_vezes': 2, 'porcentagem_juros': '0'}]}).json()['avisos'][0]
        self.assertIn('R$ 1.234,50', aviso)
        self.assertIn('R$ 2.000,00', aviso)


class ValidacaoDaSimulacaoLivreTests(SimulacaoLivreBase):
    UMA = [{'qtd_vezes': 4, 'porcentagem_juros': '20'}]

    def test_valor_precisa_ser_positivo(self):
        for valor in ('0', '-10', 'abc', '100000000'):
            with self.subTest(valor=valor):
                self.assertErro(self.simular({'valor': valor, 'parcelamentos': self.UMA}), 400, 'validacao', 'valor')

    def test_produto_sem_valor_exige_valor_no_corpo(self):
        Produto.objects.filter(pk=self.produto.pk).update(valor=None)
        self.assertErro(self.simular({'parcelamentos': self.UMA}), 400, 'validacao', 'valor')
        resposta = self.simular({'valor': '500', 'entrada': '100', 'parcelamentos': self.UMA})
        self.assertEqual(resposta.status_code, 200, resposta.content)

    def test_entrada_entre_zero_e_valor(self):
        self.assertErro(self.simular({'entrada': '-1', 'parcelamentos': self.UMA}), 400, 'validacao', 'entrada')
        self.assertErro(self.simular({'entrada': '1000.01', 'parcelamentos': self.UMA}), 400, 'validacao', 'entrada')
        self.assertErro(self.simular({'valor': '100', 'parcelamentos': self.UMA}), 400, 'validacao', 'entrada')

    def test_lista_de_parcelamentos_com_limites(self):
        self.assertErro(self.simular({}), 400, 'validacao', 'parcelamentos')
        self.assertErro(self.simular({'parcelamentos': []}), 400, 'validacao', 'parcelamentos')
        self.assertErro(self.simular({'parcelamentos': self.UMA * 13}), 400, 'validacao', 'parcelamentos')
        self.assertEqual(self.simular({'parcelamentos': self.UMA * 12}).status_code, 200)

    def test_campos_de_cada_opcao(self):
        casos = [
            ({'qtd_vezes': 0, 'porcentagem_juros': '1'}, 'qtd_vezes'),
            ({'qtd_vezes': 121, 'porcentagem_juros': '1'}, 'qtd_vezes'),
            ({'porcentagem_juros': '1'}, 'qtd_vezes'),
            ({'qtd_vezes': 2}, 'porcentagem_juros'),
            ({'qtd_vezes': 2, 'porcentagem_juros': '-1'}, 'porcentagem_juros'),
            ({'qtd_vezes': 2, 'porcentagem_juros': '1000'}, 'porcentagem_juros'),
            ({'qtd_vezes': 2, 'porcentagem_juros': '1', 'porcentagem_desconto': '-1'}, 'porcentagem_desconto'),
            ({'qtd_vezes': 2, 'porcentagem_juros': '1', 'porcentagem_desconto': '100.01'}, 'porcentagem_desconto'),
        ]
        for opcao, campo in casos:
            with self.subTest(opcao=opcao):
                resposta = self.simular({'parcelamentos': self.UMA + [opcao]})
                self.assertErro(resposta, 400, 'validacao', f'parcelamentos.1.{campo}')

    def test_desconto_padrao_fora_da_faixa(self):
        self.assertErro(self.simular({'porcentagem_desconto': '101', 'parcelamentos': self.UMA}), 400, 'validacao',
                        'porcentagem_desconto')


class PermissaoDaSimulacaoLivreTests(SimulacaoLivreBase):
    CORPO = {'parcelamentos': [{'qtd_vezes': 4, 'porcentagem_juros': '20'}]}

    def test_sem_permissao_recebe_403(self):
        sem_perm = cliente_logado(criar_usuario('semperm', lojas=(self.loja_a,)))
        self.assertErro(self.simular(self.CORPO, cliente=sem_perm), 403, 'proibido')
        resposta = sem_perm.post(url_livre(self.produto, pdf=True), self.CORPO, format='json')
        self.assertErro(resposta, 403, 'proibido')

    def test_produto_fora_do_escopo_recebe_404(self):
        self.assertErro(self.simular(self.CORPO, produto=self.da_loja_b), 404, 'nao_encontrado')
        self.assertErro(self.simular(self.CORPO, produto=self.bloqueado), 404, 'nao_encontrado')
        self.assertErro(self.simular(self.CORPO, produto=self.inativo), 404, 'nao_encontrado')

    def test_loja_fora_do_escopo_no_cabecalho_recebe_403(self):
        self.assertErro(self.simular(self.CORPO, HTTP_X_LOJA=str(self.loja_b.pk)), 403, 'proibido')

    def test_gerente_da_loja_simula_produto_exclusivo(self):
        gerente = cliente_logado(criar_usuario('gerente', permissoes=VER, gerente_de=(self.loja_b,)))
        self.assertEqual(self.simular(self.CORPO, produto=self.da_loja_b, cliente=gerente).status_code, 200)

    def test_administrador_global_sem_loja_escolhida(self):
        admin = cliente_logado(criar_usuario('global', permissoes=VER + ('vendas.can_view_all_stores',)))
        resposta = self.simular(self.CORPO, produto=self.da_loja_b, cliente=admin, HTTP_X_LOJA='todas')
        self.assertEqual(resposta.status_code, 200, resposta.content)

    def test_get_responde_405(self):
        self.assertErro(self.cliente.get(url_livre(self.produto)), 405, 'metodo_nao_permitido')
        self.assertErro(self.cliente.get(url_livre(self.produto, pdf=True)), 405, 'metodo_nao_permitido')


class PDFDaSimulacaoLivreTests(SimulacaoLivreBase):
    CORPO = {'valor': '1000', 'entrada': '150', 'parcelamentos': TRES_OPCOES}

    def test_pdf_com_todas_as_opcoes(self):
        resposta = self.cliente.post(url_livre(self.produto, pdf=True), self.CORPO, format='json',
                                     HTTP_X_LOJA=str(self.loja_a.pk))
        self.assertEqual(resposta.status_code, 200, resposta.content[:300])
        self.assertEqual(resposta['Content-Type'], 'application/pdf')
        self.assertTrue(resposta.content.startswith(b'%PDF'))
        self.assertIn(f'simulacao-{self.produto.codigo}.pdf', resposta['Content-Disposition'])
        self.assertEqual(tamanho_da_pagina(resposta.content), (595, 842))

    def test_pdf_aceita_papel_e_accept_pdf(self):
        resposta = self.cliente.post(f'{url_livre(self.produto, pdf=True)}?orientacao=paisagem', self.CORPO,
                                     format='json', HTTP_ACCEPT='application/pdf')
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(tamanho_da_pagina(resposta.content), A4_PAISAGEM)

    def test_pdf_com_corpo_invalido_responde_json(self):
        resposta = self.cliente.post(url_livre(self.produto, pdf=True), {'parcelamentos': []}, format='json')
        self.assertErro(resposta, 400, 'validacao', 'parcelamentos')
        papel = self.cliente.post(f'{url_livre(self.produto, pdf=True)}?papel=A9', self.CORPO, format='json')
        self.assertErro(papel, 400, 'validacao', 'papel')

    def test_template_mostra_parametros_avisos_e_opcoes(self):
        from django.template.loader import render_to_string
        from django.utils import timezone

        from ..pdf import TEMPLATE_PDF_SIMULACAO
        from ..servicos import simular_livre

        simulacao = simular_livre(
            self.produto, valor=Decimal('1000'), entrada=Decimal('150'), porcentagem_desconto=None,
            parcelamentos=[{'qtd_vezes': 7, 'porcentagem_juros': Decimal('35')}],
        )
        html = render_to_string(TEMPLATE_PDF_SIMULACAO, {**simulacao, 'loja': self.loja_a,
                                                         'gerado_em': timezone.now()})
        for trecho in ('Galaxy A15', 'R$ 1.000,00', 'R$ 150,00', 'abaixo da mínima', 'R$ 1.147,50', '7x de R$ 163,93',
                       'Loja A', 'Simulação sem valor de proposta'):
            self.assertIn(trecho, html)

"""Opções de preço no catálogo do backoffice: leitura, gravação da lista, simulação e PDFs."""
from decimal import Decimal
from unittest import mock

from backoffice_api.tests.fabricas import cliente_logado, criar_usuario
from produtos.models import OpcaoPreco, Produto
from produtos.services.opcoes_preco import salvar_opcoes
from vendas.models import AnaliseCreditoCliente
from vendas.tests_services import criar_cliente

from .test_produtos import URL_PRODUTOS, VER, ProdutosBase, url_produto

D = Decimal
ALTERAR = VER + ('produtos.change_produto',)
TRES = [
    {'valor': '1200.00', 'entrada_minima': '350.00'},
    {'valor': '1300.00', 'entrada_minima': '550.00'},
    {'valor': '1400.00', 'entrada_minima': '750.00'},
]


def _linhas(opcoes) -> list[tuple]:
    return [(o['valor'], o['entrada_minima'], o.get('repasse'), o['ativo']) for o in opcoes]


class OpcoesBase(ProdutosBase):
    def setUp(self):
        self.editor = criar_usuario('editor', permissoes=ALTERAR + ('produtos.add_produto',), lojas=(self.loja_a,))
        self.cliente = cliente_logado(self.editor)

    def gravar(self, corpo, produto=None, cliente=None):
        return (cliente or self.cliente).patch(url_produto(produto or self.produto), corpo, format='json')

    def usar_na_analise(self, opcao):
        cliente = criar_cliente(self.loja_a)
        return AnaliseCreditoCliente.objects.create(
            cliente=cliente, produto=opcao.produto, loja=self.loja_a, opcao_preco=opcao,
            valor_produto=opcao.valor, entrada_minima=opcao.entrada_minima,
        )


class GravacaoDaListaTests(OpcoesBase):
    def test_cria_tres_opcoes_com_repasse_na_leitura_e_espelho_da_principal(self):
        resposta = self.gravar({'opcoes_preco': [{**TRES[0], 'repasse': '1.00'}, *TRES[1:]]})

        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(_linhas(resposta.json()['opcoes_preco']), [
            ('1200.00', '350.00', '850.00', True),
            ('1300.00', '550.00', '750.00', True),
            ('1400.00', '750.00', '650.00', True),
        ])
        self.produto.refresh_from_db()
        self.assertEqual((self.produto.valor, self.produto.entrada_cliente), (D('1200.00'), D('350.00')))

        lista = self.cliente.get(URL_PRODUTOS).json()['results']
        item = next(p for p in lista if p['id'] == self.produto.pk)
        self.assertEqual([o['repasse'] for o in item['opcoes_preco']], ['850.00', '750.00', '650.00'])

    def test_criar_produto_com_opcoes(self):
        corpo = {'nome': 'Realme C71', 'marca': self.marca.pk, 'opcoes_preco': TRES}
        resposta = self.cliente.post(URL_PRODUTOS, corpo, format='json', HTTP_X_LOJA=str(self.loja_a.pk))

        self.assertEqual(resposta.status_code, 201, resposta.content)
        produto = Produto.objects.get(pk=resposta.json()['id'])
        self.assertEqual(produto.opcoes_preco.filter(ativo=True).count(), 3)
        self.assertEqual(produto.valor, D('1200.00'))

    def test_editar_reordenar_e_remover(self):
        self.gravar({'opcoes_preco': TRES})
        op1, op2, op3 = OpcaoPreco.objects.filter(produto=self.produto).order_by('ordem')
        self.usar_na_analise(op2)

        resposta = self.gravar({'opcoes_preco': [
            {'id': op3.pk, 'valor': '1450.00', 'entrada_minima': '750.00'},
            {'id': op1.pk, 'valor': '1200.00', 'entrada_minima': '350.00'},
        ]})

        self.assertEqual(resposta.status_code, 200, resposta.content)
        # Detalhe: ativas em ordem e depois a inativa usada (a 1300/550); nenhuma apagada de uso.
        self.assertEqual(_linhas(resposta.json()['opcoes_preco']), [
            ('1450.00', '750.00', '700.00', True),
            ('1200.00', '350.00', '850.00', True),
            ('1300.00', '550.00', '750.00', False),
        ])
        self.produto.refresh_from_db()
        self.assertEqual(self.produto.valor, D('1450.00'))

    def test_erros_por_linha_e_nada_gravado(self):
        resposta = self.gravar({'opcoes_preco': [
            {'valor': '1400.00', 'entrada_minima': '1500.00'},
            {'valor': '1300.00', 'entrada_minima': '550.00'},
            {'valor': '1300.00', 'entrada_minima': '550.00'},
            {'valor': 'abc', 'entrada_minima': '1'},
        ]})

        erro = self.assertErro(resposta, 400, 'validacao')
        self.assertIn('opcoes_preco.3.valor', erro['campos'])
        self.assertFalse(OpcaoPreco.objects.filter(produto=self.produto).exists())

        resposta = self.gravar({'opcoes_preco': [
            {'valor': '1400.00', 'entrada_minima': '1500.00'},
            {'valor': '1300.00', 'entrada_minima': '550.00'},
            {'valor': '1300.00', 'entrada_minima': '550.00'},
        ]})
        erro = self.assertErro(resposta, 400, 'validacao')
        self.assertIn('opcoes_preco.0.entrada_minima', erro['campos'])
        self.assertIn('opcoes_preco.2.valor', erro['campos'])
        self.assertFalse(OpcaoPreco.objects.filter(produto=self.produto).exists())

    def test_opcao_de_outro_produto_400(self):
        (alheia,) = salvar_opcoes(self.bloqueado, [{'valor': D('500'), 'entrada_minima': D('50')}])
        resposta = self.gravar({'opcoes_preco': [{'id': alheia.pk, 'valor': '1000.00', 'entrada_minima': '1.00'}]})
        self.assertErro(resposta, 400, 'validacao', 'opcoes_preco.0.id')
        alheia.refresh_from_db()
        self.assertEqual(alheia.valor, D('500.00'))

    def test_corpo_antigo_e_corpo_ambiguo(self):
        self.gravar({'opcoes_preco': TRES})
        resposta = self.gravar({'valor': '1250.00'})
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(
            [o['valor'] for o in resposta.json()['opcoes_preco']], ['1250.00', '1300.00', '1400.00'],
        )

        resposta = self.gravar({'valor': '1100.00', 'opcoes_preco': TRES})
        self.assertErro(resposta, 400, 'validacao', 'opcoes_preco')
        self.produto.refresh_from_db()
        self.assertEqual(self.produto.valor, D('1250.00'))

    def test_permissao_e_escopo(self):
        sem_permissao = cliente_logado(criar_usuario('vend', permissoes=VER, lojas=(self.loja_a,)))
        self.assertErro(self.gravar({'opcoes_preco': TRES}, cliente=sem_permissao), 403, 'proibido')
        # Produto da marca exclusiva da loja B: fora das lojas efetivas do editor da loja A.
        self.assertErro(self.gravar({'opcoes_preco': TRES}, produto=self.da_loja_b), 404, 'nao_encontrado')
        admin = cliente_logado(criar_usuario('admin', permissoes=ALTERAR + ('produtos.view_all_produtos',)))
        self.assertEqual(self.gravar({'opcoes_preco': TRES}, produto=self.da_loja_b, cliente=admin).status_code, 200)


class SimulacaoPorOpcaoTests(OpcoesBase):
    def setUp(self):
        super().setUp()
        self.gravar({'opcoes_preco': TRES})
        self.op1, self.op2, self.op3 = OpcaoPreco.objects.filter(produto=self.produto).order_by('ordem')

    def test_get_simulacao_pela_opcao(self):
        resposta = self.cliente.get(url_produto(self.produto, 'simulacao'), {'opcao': self.op2.pk})

        self.assertEqual(resposta.status_code, 200, resposta.content)
        dados = resposta.json()
        self.assertEqual((dados['opcao'], dados['valor'], dados['entrada']), (self.op2.pk, '1300.00', '550.00'))
        dez = next(o for o in dados['opcoes'] if o['qtd_vezes'] == 10)
        self.assertEqual((dez['valor_financiado'], dez['valor_total']), ('750.00', '1125.00'))  # juros 50%

    def test_detalhe_usa_a_principal(self):
        simulacao = self.cliente.get(url_produto(self.produto)).json()['simulacao']
        self.assertEqual((simulacao['opcao'], simulacao['valor'], simulacao['entrada']),
                         (self.op1.pk, '1200.00', '350.00'))

    def test_opcao_de_outro_produto_400(self):
        (alheia,) = salvar_opcoes(self.iphone, [{'valor': D('5000'), 'entrada_minima': D('500')}])
        resposta = self.cliente.get(url_produto(self.produto, 'simulacao'), {'opcao': alheia.pk})
        self.assertErro(resposta, 400, 'validacao', 'opcao')
        livre = self.cliente.post(
            url_produto(self.produto, 'simulacao-livre'),
            {'opcao': alheia.pk, 'parcelamentos': [{'qtd_vezes': 10, 'porcentagem_juros': '50'}]}, format='json',
        )
        self.assertErro(livre, 400, 'validacao', 'opcao')

    def test_simulacao_livre_e_pdf_pela_opcao(self):
        corpo = {'opcao': self.op3.pk, 'entrada': '700', 'parcelamentos': [{'qtd_vezes': 10, 'porcentagem_juros': '50'}]}
        resposta = self.cliente.post(url_produto(self.produto, 'simulacao-livre'), corpo, format='json')

        self.assertEqual(resposta.status_code, 200, resposta.content)
        dados = resposta.json()
        self.assertEqual((dados['opcao'], dados['valor'], dados['entrada_minima']), (self.op3.pk, '1400.00', '750.00'))
        self.assertTrue(dados['entrada_abaixo_da_minima'])
        self.assertIn('R$ 750,00', dados['avisos'][0])

        pdf = self.cliente.post(url_produto(self.produto, 'simulacao-livre/pdf'), corpo, format='json')
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')


class RelatorioComOpcoesTests(OpcoesBase):
    def test_pdf_lista_as_opcoes_com_repasse(self):
        self.gravar({'opcoes_preco': TRES})
        with mock.patch('weasyprint.HTML') as html:
            html.return_value.write_pdf.return_value = b'%PDF-teste'
            resposta = self.cliente.get(f'{URL_PRODUTOS}relatorio.pdf', {'busca': 'galaxy a15'})
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(resposta['Content-Type'], 'application/pdf')
        conteudo = html.call_args.kwargs['string']
        self.assertIn('R$ 1300,00 / R$ 550,00 / R$ 750,00', conteudo)

    def test_pdf_de_verdade(self):
        self.gravar({'opcoes_preco': TRES})
        resposta = self.cliente.get(f'{URL_PRODUTOS}relatorio.pdf')
        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(resposta.content.startswith(b'%PDF'))

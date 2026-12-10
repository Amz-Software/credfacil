"""Opção de preço na API do vendedor: produtos, solicitação (criação/edição) e proposta em PDF."""
from decimal import Decimal
from unittest import mock

from django.urls import reverse
from rest_framework.test import APITestCase

from backoffice_api.credito.tests.fabricas import png
from backoffice_api.tests.fabricas import criar_usuario
from estoque.models import EstoqueImei
from produtos.models import Marca, Parcelamento, Produto
from produtos.services.opcoes_preco import salvar_opcoes
from vendas.models import AnaliseCreditoCliente, Cliente, Loja, TipoPagamento
from vendas.services.venda import gerar_venda_da_analise
from vendas.tests_apoio import dia_de_pagamento_valido

D = Decimal
LISTA_SOLICITACOES = reverse('solicitacao-list')
LISTA_PRODUTOS = reverse('produto-list')
PROPOSTA = reverse('solicitacao-proposta-pdf')
VENDEDOR = ('vendas.add_cliente', 'vendas.change_cliente', 'vendas.view_cliente', 'produtos.view_produto')


def detalhe(cliente_id) -> str:
    return reverse('solicitacao-detail', args=[cliente_id])


class Cenario(APITestCase):
    def setUp(self):
        self.loja = Loja.objects.create(nome='Loja Centro')
        self.outra_loja = Loja.objects.create(nome='Loja Bairro')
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
        self.outro = Produto.objects.create(nome='Realme Note', marca=self.marca)
        (self.op_outro,) = salvar_opcoes(self.outro, [{'valor': D('900'), 'entrada_minima': D('100')}])
        self.sem_opcao = Produto.objects.create(nome='Realme Sem Preço', marca=self.marca)
        self.vendedor = criar_usuario('vendedor', permissoes=VENDEDOR, grupos=('VENDEDOR',), lojas=(self.loja,))
        self.analista = criar_usuario(
            'analista', permissoes=VENDEDOR + ('vendas.change_status_analise', 'vendas.view_all_analise_credito'),
            grupos=('ANALISTA',), lojas=(self.loja,),
        )
        self.client.force_authenticate(self.vendedor)

    def corpo(self, cpf='39053344705', **extra) -> dict:
        return {
            'loja': self.loja.pk, 'marca': self.marca.pk,
            'nome': 'Joana Prado', 'cpf': cpf, 'telefone': '91988881111', 'nascimento': '1990-05-17',
            'rg': '1234567', 'cep': '66000000',
            'endereco': 'Rua das Flores, 10', 'bairro': 'Centro', 'cidade': 'Belém', 'profissao': 'Autônoma',
            'quantidade_dependentes': 0, 'total_renda': '2500.00', 'recebe_auxilio': 'False',
            'nome_adicional': 'Carlos Prado', 'contato': '91977776666', 'endereco_adicional': 'Rua B, 20',
            'produto': self.produto.pk, 'numero_parcelas': '10', 'data_pagamento': dia_de_pagamento_valido(), 'analise_online': 'False',
            **extra,
        }

    def criar(self, **extra):
        arquivos = {
            campo: png(f'{campo}.png')
            for campo in ('documento_identificacao_frente', 'documento_identificacao_verso',
                          'comprovante_residencia', 'foto_cliente')
        }
        dados = {chave: valor for chave, valor in {**self.corpo(), **extra}.items() if valor is not None}
        return self.client.post(LISTA_SOLICITACOES, {**dados, **arquivos}, format='multipart')

    def erros(self, resposta) -> dict:
        return resposta.json()['errors']['analise_credito']


class ProdutosDoVendedorTests(Cenario):
    def test_lista_traz_opcoes_ativas_em_ordem_sem_repasse_e_esconde_produto_sem_opcao(self):
        resposta = self.client.get(LISTA_PRODUTOS, {'loja': self.loja.pk, 'marca': self.marca.pk})

        self.assertEqual(resposta.status_code, 200, resposta.content)
        itens = resposta.json()
        itens = itens['results'] if isinstance(itens, dict) else itens
        por_id = {item['id']: item for item in itens}
        self.assertNotIn(self.sem_opcao.pk, por_id)
        self.assertEqual(
            por_id[self.produto.pk]['opcoes_preco'],
            [
                {'id': self.op1.pk, 'valor': '1200.00', 'entrada_minima': '350.00', 'ordem': 1},
                {'id': self.op2.pk, 'valor': '1300.00', 'entrada_minima': '550.00', 'ordem': 2},
                {'id': self.op3.pk, 'valor': '1400.00', 'entrada_minima': '750.00', 'ordem': 3},
            ],
        )
        self.assertEqual(por_id[self.produto.pk]['valor'], '1200.00')  # espelho da principal


class CriacaoDaSolicitacaoTests(Cenario):
    def test_com_opcao_grava_congelados_e_responde_os_valores(self):
        resposta = self.criar(opcao_preco=self.op2.pk, entrada_informada='700')

        self.assertEqual(resposta.status_code, 201, resposta.content)
        analise = AnaliseCreditoCliente.objects.get(cliente__cpf='39053344705')
        self.assertEqual((analise.opcao_preco, analise.valor_produto, analise.entrada_minima),
                         (self.op2, D('1300.00'), D('550.00')))
        self.assertEqual(analise.entrada_informada, D('700.00'))
        dados = resposta.json()['analise_credito']
        self.assertEqual((dados['opcao_preco'], dados['valor_produto'], dados['entrada_minima']),
                         (self.op2.pk, '1300.00', '550.00'))

        recarga = self.client.get(detalhe(analise.cliente_id), {'loja': self.loja.pk})
        self.assertEqual(recarga.status_code, 200, recarga.content)
        self.assertEqual(recarga.json()['analise_credito']['valor_produto'], '1300.00')

    def test_entrada_igual_a_minima_e_sem_opcao_usa_a_principal(self):
        resposta = self.criar(entrada_informada='350')

        self.assertEqual(resposta.status_code, 201, resposta.content)
        analise = AnaliseCreditoCliente.objects.get(cliente__cpf='39053344705')
        self.assertEqual((analise.opcao_preco, analise.valor_produto), (self.op1, D('1200.00')))

    def test_erros_nao_gravam_nada(self):
        casos = [
            ({'opcao_preco': self.op_outro.pk}, 'opcao_preco'),
            ({'opcao_preco': self.op2.pk, 'entrada_informada': '500'}, 'entrada_informada'),
            ({'opcao_preco': self.op2.pk, 'entrada_informada': '1400'}, 'entrada_informada'),
            ({'produto': self.sem_opcao.pk}, 'produto'),
        ]
        for extra, campo in casos:
            with self.subTest(extra=extra):
                resposta = self.criar(**extra)
                self.assertEqual(resposta.status_code, 400, resposta.content)
                self.assertIn(campo, self.erros(resposta))
        self.assertFalse(Cliente.objects.filter(cpf='39053344705').exists())
        self.assertIn('R$ 550,00', str(self.erros(self.criar(opcao_preco=self.op2.pk, entrada_informada='500'))))

    def test_opcao_inativa_recusada(self):
        cliente_antigo = self._solicitacao_existente(self.op3)
        salvar_opcoes(self.produto, [  # a 1400/750 está em uso: fica inativa
            {'id': self.op1.pk, 'valor': D('1200'), 'entrada_minima': D('350')},
            {'id': self.op2.pk, 'valor': D('1300'), 'entrada_minima': D('550')},
        ])
        self.op3.refresh_from_db()
        self.assertFalse(self.op3.ativo)
        resposta = self.criar(opcao_preco=self.op3.pk)
        self.assertEqual(resposta.status_code, 400, resposta.content)
        self.assertIn('opcao_preco', self.erros(resposta))
        cliente_antigo.analise_credito.refresh_from_db()
        self.assertEqual(cliente_antigo.analise_credito.valor_produto, D('1400.00'))

    def _solicitacao_existente(self, opcao, cpf='52998224725'):
        self.client.force_authenticate(self.vendedor)
        resposta = self.criar(cpf=cpf, opcao_preco=opcao.pk)
        self.assertEqual(resposta.status_code, 201, resposta.content)
        return Cliente.objects.get(cpf=cpf)


class EscopoDaSolicitacaoTests(Cenario):
    def test_loja_nao_vinculada_e_produto_bloqueado_400_mesmo_com_opcao_valida(self):
        resposta = self.criar(loja=self.outra_loja.pk, opcao_preco=self.op2.pk)
        self.assertEqual(resposta.status_code, 400, resposta.content)
        self.assertIn('loja', resposta.json()['errors'])

        self.loja.produtos_bloqueados.add(self.produto)
        resposta = self.criar(opcao_preco=self.op2.pk)
        self.assertEqual(resposta.status_code, 400, resposta.content)
        self.assertIn('produto', self.erros(resposta))

    def test_gerente_da_loja_cria(self):
        gerente = criar_usuario('gerente', permissoes=VENDEDOR, gerente_de=(self.loja,), lojas=(self.loja,))
        self.client.force_authenticate(gerente)
        self.assertEqual(self.criar(opcao_preco=self.op3.pk).status_code, 201)

    def test_administrador_global_cria_em_qualquer_loja(self):
        admin = criar_usuario('admin', permissoes=VENDEDOR + ('vendas.can_view_all_stores',))
        self.client.force_authenticate(admin)
        resposta = self.criar(loja=self.outra_loja.pk, opcao_preco=self.op2.pk)
        self.assertEqual(resposta.status_code, 201, resposta.content)
        self.assertEqual(Cliente.objects.get(cpf='39053344705').loja, self.outra_loja)


class EdicaoDaSolicitacaoTests(Cenario):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.criar(opcao_preco=self.op1.pk).status_code, 201)
        self.cliente = Cliente.objects.get(cpf='39053344705')
        self.client.force_authenticate(self.analista)

    def editar(self, **extra):
        dados = {chave: valor for chave, valor in {**self.corpo(), **extra}.items() if valor is not None}
        return self.client.patch(detalhe(self.cliente.pk), dados, format='multipart')

    def test_troca_de_opcao_antes_da_venda(self):
        resposta = self.editar(opcao_preco=self.op3.pk)

        self.assertEqual(resposta.status_code, 200, resposta.content)
        analise = AnaliseCreditoCliente.objects.get(pk=self.cliente.analise_credito.pk)
        self.assertEqual((analise.opcao_preco, analise.valor_produto, analise.entrada_minima),
                         (self.op3, D('1400.00'), D('750.00')))

    def test_edicao_sem_mexer_no_produto_mantem_a_solicitacao_antiga(self):
        AnaliseCreditoCliente.objects.filter(pk=self.cliente.analise_credito.pk).update(
            opcao_preco=None, valor_produto=None, entrada_minima=None, entrada_informada=D('100'),
        )
        resposta = self.editar(entrada_informada='100.00', telefone='91911112222')

        self.assertEqual(resposta.status_code, 200, resposta.content)
        analise = AnaliseCreditoCliente.objects.get(pk=self.cliente.analise_credito.pk)
        self.assertIsNone(analise.opcao_preco)
        self.assertIsNone(analise.valor_produto)

    def test_depois_da_venda_trocar_a_opcao_e_403(self):
        analise = self.cliente.analise_credito
        TipoPagamento.objects.get_or_create(nome='ENTRADA', defaults={'caixa': True})
        TipoPagamento.objects.get_or_create(nome='IPX', defaults={'parcelas': True})
        analise.status, analise.status_aplicativo = 'A', 'I'
        analise.imei = EstoqueImei.objects.create(produto=self.produto, imei='350000000000009', loja=self.loja)
        analise.save()
        gerar_venda_da_analise(self.cliente, self.analista, bloquear_imei_de_venda_cancelada=True)

        resposta = self.editar(opcao_preco=self.op2.pk)

        self.assertEqual(resposta.status_code, 403, resposta.content)
        self.assertEqual(resposta.json()['campos_bloqueados'], ['opcao_preco'])
        analise.refresh_from_db()
        self.assertEqual(analise.opcao_preco, self.op1)


class PropostaComOpcaoTests(Cenario):
    def pedir(self, **corpo):
        dados = {'produto': self.produto.pk, 'numero_parcelas': 10, 'loja': self.loja.pk, **corpo}
        with mock.patch('weasyprint.HTML') as html:
            html.return_value.write_pdf.return_value = b'%PDF-teste'
            resposta = self.client.post(PROPOSTA, dados, format='json')
        return resposta, (html.call_args.kwargs['string'] if html.called else None)

    def test_pdf_da_segunda_opcao_sem_entrada(self):
        resposta, html = self.pedir(opcao_preco=self.op2.pk)

        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(resposta['Content-Type'], 'application/pdf')
        self.assertIn('R$ 1.300,00', html)
        self.assertIn('R$ 550,00', html)
        self.assertIn('10 parcelas de R$ 112,50', html)  # (1300 − 550) × 1,5 / 10

    def test_corpo_antigo_usa_a_principal(self):
        resposta, html = self.pedir(entrada='350')
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertIn('R$ 1.200,00', html)

    def test_opcao_invalida_e_entrada_fora_da_faixa_400_sem_gravar(self):
        for corpo, campo in (
            ({'opcao_preco': self.op_outro.pk}, 'opcao_preco'),
            ({'opcao_preco': self.op2.pk, 'entrada': '500'}, 'entrada'),
        ):
            with self.subTest(corpo=corpo):
                resposta, _ = self.pedir(**corpo)
                self.assertEqual(resposta.status_code, 400, resposta.content)
                self.assertIn(campo, resposta.json()['errors'])
        self.assertFalse(AnaliseCreditoCliente.objects.exists())

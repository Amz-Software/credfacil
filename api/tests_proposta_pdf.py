"""PDF da proposta comercial do vendedor: POST /api/solicitacoes/proposta-pdf/."""
import json
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import User
from backoffice_api.tests.pdf import tamanho_da_pagina
from produtos.models import Marca, Parcelamento, Produto
from vendas.models import AnaliseCreditoCliente, Cliente, ComprovantesCliente, Loja
from vendas.services import ErroDeNegocio
from vendas.services.proposta import calcular_proposta

URL = reverse('solicitacao-proposta-pdf')
A4_RETRATO = (595, 842)


def _usuario(username: str, *codenames: str, lojas=()) -> User:
    user = User.objects.create_user(username=username, email=f'{username}@example.com', password='x')
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    for loja in lojas:
        loja.usuarios.add(user)
    return User.objects.get(pk=user.pk)


class PropostaBase(APITestCase):
    def setUp(self):
        self.loja = Loja.objects.create(nome='Loja Centro')
        self.outra_loja = Loja.objects.create(nome='Loja Bairro')
        self.marca = Marca.objects.create(nome='Samsung')
        self.produto = Produto.objects.create(
            nome='Galaxy A15 128GB', valor=Decimal('2500.50'), entrada_cliente=Decimal('300'), marca=self.marca,
        )
        Parcelamento.objects.create(
            marca=self.marca, qtd_vezes=10, porcentagem_juros=Decimal('50'), porcentagem_desconto=Decimal('5'),
        )
        self.vendedor = _usuario('vendedor', 'add_cliente', lojas=(self.loja,))
        self.client.force_authenticate(self.vendedor)

    def pedir(self, **corpo):
        dados = {'produto': self.produto.pk, 'entrada': '300', 'numero_parcelas': 10, **corpo}
        return self.client.post(URL, dados, format='json')

    def pedir_capturando_html(self, **corpo):
        """Faz o pedido sem rodar o WeasyPrint e devolve (resposta, HTML que viraria o PDF)."""
        with mock.patch('weasyprint.HTML') as html:
            html.return_value.write_pdf.return_value = b'%PDF-teste'
            resposta = self.pedir(**corpo)
        return resposta, (html.call_args.kwargs['string'] if html.called else None)


class CalculoDaPropostaTests(PropostaBase):
    def test_calcula_no_servidor_pela_tabela_da_marca(self):
        proposta = calcular_proposta(self.produto, entrada=Decimal('300'), numero_parcelas=10)
        # (2500,50 − 300) × 1,5 = 3300,75 ; 3300,75 / 10 = 330,075 → 330,08
        self.assertEqual(proposta.preco, Decimal('2500.50'))
        self.assertEqual(proposta.entrada, Decimal('300.00'))
        self.assertEqual(proposta.total_financiado, Decimal('3300.75'))
        self.assertEqual(proposta.numero_parcelas, 10)
        self.assertEqual(proposta.valor_parcela, Decimal('330.08'))

    def test_pdf_traz_os_valores_em_formato_brasileiro(self):
        resposta, html = self.pedir_capturando_html()
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(resposta['Content-Type'], 'application/pdf')
        self.assertIn('proposta-', resposta['Content-Disposition'])
        for trecho in (
            'Proposta comercial', 'Loja Centro', 'Galaxy A15 128GB',
            timezone.localdate().strftime('%d/%m/%Y'),
            'R$ 2.500,50', 'R$ 300,00', 'R$ 3.300,75', '10 parcelas de R$ 330,08',
        ):
            self.assertIn(trecho, html)

    def test_ignora_valores_enviados_pelo_navegador(self):
        resposta, html = self.pedir_capturando_html(valor_parcela='1.00', total_financiado='10.00', preco='5')
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertIn('10 parcelas de R$ 330,08', html)
        self.assertNotIn('R$ 1,00', html)

    def test_sem_entrada_usa_a_entrada_minima(self):
        resposta, html = self.pedir_capturando_html(entrada=None)
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertIn('R$ 300,00', html)

    def test_entrada_maior_que_a_minima_reduz_o_financiado(self):
        resposta, html = self.pedir_capturando_html(entrada='500')
        self.assertEqual(resposta.status_code, 200, resposta.content)
        # (2500,50 − 500) × 1,5 = 3000,75
        self.assertIn('R$ 3.000,75', html)

    def test_nao_grava_nada(self):
        antes = (Cliente.objects.count(), AnaliseCreditoCliente.objects.count(), Produto.objects.count())
        self.assertEqual(self.pedir_capturando_html()[0].status_code, 200)
        depois = (Cliente.objects.count(), AnaliseCreditoCliente.objects.count(), Produto.objects.count())
        self.assertEqual(antes, depois)

    def test_pdf_real_a4_retrato(self):
        resposta = self.pedir()
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertTrue(resposta.content.startswith(b'%PDF'))
        self.assertEqual(tamanho_da_pagina(resposta.content), A4_RETRATO)


class ConteudoSemDadosPessoaisTests(PropostaBase):
    def test_html_nao_traz_dados_de_cliente_nem_da_analise(self):
        cliente = Cliente.objects.create(
            nome='Maria Cliente Sigilosa', cpf='12345678900', telefone='91988887777',
            nascimento=date(1990, 1, 1), rg='998877', cep='66000000', endereco='Rua Secreta 10',
            bairro='Centro', cidade='Belém', loja=self.loja,
            comprovantes=ComprovantesCliente.objects.create(loja=self.loja),
        )
        AnaliseCreditoCliente.objects.create(
            cliente=cliente, produto=self.produto, numero_parcelas='10', loja=self.loja,
            email_icloud='maria@icloud.com', senha_icloud='segredo',
        )
        resposta, html = self.pedir_capturando_html()
        self.assertEqual(resposta.status_code, 200, resposta.content)
        for proibido in (
            'Maria Cliente Sigilosa', '12345678900', '123.456.789-00', '91988887777', '998877',
            'Rua Secreta', 'maria@icloud.com', 'segredo', 'CPF', 'iCloud', 'juros', 'desconto', 'repasse',
        ):
            self.assertNotIn(proibido, html)


class ValidacaoDaPropostaTests(PropostaBase):
    def assertErro(self, resposta, status_http: int, trecho: str):
        self.assertEqual(resposta.status_code, status_http, resposta.content)
        self.assertEqual(resposta['Content-Type'], 'application/json')
        self.assertIn(trecho, str(resposta.json()))

    def test_parcelas_nao_cadastradas_para_a_marca(self):
        self.assertErro(self.pedir(numero_parcelas=7), 400, 'Nenhum parcelamento cadastrado para 7x')

    def test_accept_pdf_aceito_e_erro_continua_com_corpo_json(self):
        with mock.patch('weasyprint.HTML') as html:
            html.return_value.write_pdf.return_value = b'%PDF-teste'
            ok = self.client.post(URL, {'produto': self.produto.pk, 'numero_parcelas': 10}, format='json',
                                  HTTP_ACCEPT='application/pdf')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.content, b'%PDF-teste')
        erro = self.client.post(URL, {'produto': self.produto.pk, 'numero_parcelas': 7}, format='json',
                                HTTP_ACCEPT='application/pdf')
        self.assertEqual(erro.status_code, 400)
        self.assertIn('7x', json.loads(erro.content)['detail'])

    def test_parcelas_invalidas(self):
        self.assertErro(self.pedir(numero_parcelas=0), 400, 'numero_parcelas')
        self.assertErro(self.pedir(numero_parcelas='abc'), 400, 'numero_parcelas')

    def test_entrada_abaixo_da_minima(self):
        self.assertErro(self.pedir(entrada='299.99'), 400, 'entrada mínima')

    def test_entrada_negativa_ou_maior_que_o_preco(self):
        self.assertErro(self.pedir(entrada='-1'), 400, 'entre zero e o preço')
        self.assertErro(self.pedir(entrada='2500.51'), 400, 'entre zero e o preço')

    def test_entrada_igual_ao_preco_e_aceita(self):
        proposta = calcular_proposta(self.produto, entrada=Decimal('2500.50'), numero_parcelas=10)
        self.assertEqual((proposta.total_financiado, proposta.valor_parcela), (Decimal('0.00'), Decimal('0.00')))

    def test_produto_sem_marca(self):
        self.produto.marca = None
        self.produto.save()
        with self.assertRaisesMessage(ErroDeNegocio, 'sem marca'):
            calcular_proposta(self.produto, entrada=None, numero_parcelas=10)

    def test_produto_inexistente_ou_sem_campo(self):
        self.assertErro(self.pedir(produto=999999), 404, 'Produto não disponível')
        self.assertErro(self.client.post(URL, {'numero_parcelas': 10}, format='json'), 400, 'produto')


class EscopoDaPropostaTests(PropostaBase):
    def test_produto_de_marca_restrita_a_outra_loja_e_negado(self):
        self.marca.lojas_permitidas.add(self.outra_loja)
        resposta = self.pedir()
        self.assertEqual(resposta.status_code, 404, resposta.content)
        self.assertIn('Produto não disponível para esta loja', resposta.json()['detail'])

    def test_produto_bloqueado_na_loja_e_negado(self):
        self.loja.produtos_bloqueados.add(self.produto)
        self.assertEqual(self.pedir().status_code, 404)

    def test_produto_inativo_e_negado(self):
        self.produto.ativo = False
        self.produto.save()
        self.assertEqual(self.pedir().status_code, 404)

    def test_loja_alheia_no_corpo_e_negada(self):
        resposta = self.pedir(loja=self.outra_loja.pk)
        self.assertEqual(resposta.status_code, 403, resposta.content)
        self.assertIn('Sem acesso', resposta.json()['detail'])

    def test_loja_alheia_na_sessao_e_negada(self):
        sessao = self.client.session
        sessao['loja_id'] = self.outra_loja.pk
        sessao.save()
        self.assertEqual(self.pedir().status_code, 403)

    def test_loja_do_corpo_vinculada_e_aceita(self):
        self.outra_loja.usuarios.add(self.vendedor)
        resposta, html = self.pedir_capturando_html(loja=self.outra_loja.pk)
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertIn('Loja Bairro', html)

    def test_gerente_da_loja_e_aceito(self):
        gerente = _usuario('gerente', 'add_cliente')
        self.outra_loja.gerentes.add(gerente)
        self.client.force_authenticate(gerente)
        resposta, html = self.pedir_capturando_html()
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertIn('Loja Bairro', html)

    def test_usuario_com_varias_lojas_precisa_informar_a_loja(self):
        self.outra_loja.usuarios.add(self.vendedor)
        self.assertEqual(self.pedir().status_code, 400)

    def test_acesso_global_escolhe_qualquer_loja(self):
        admin = _usuario('admin', 'add_cliente', 'can_view_all_stores')
        self.client.force_authenticate(admin)
        resposta, html = self.pedir_capturando_html(loja=self.outra_loja.pk)
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertIn('Loja Bairro', html)


class PermissaoDaPropostaTests(PropostaBase):
    def test_sem_autenticacao(self):
        self.client.force_authenticate(None)
        self.assertIn(self.pedir().status_code, (401, 403))

    def test_sem_permissao_de_criar_solicitacao(self):
        self.client.force_authenticate(_usuario('so_leitura', 'view_cliente', lojas=(self.loja,)))
        self.assertEqual(self.pedir().status_code, 403)

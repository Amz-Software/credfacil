"""Opções de preço do produto: modelo, migração de dados, `salvar_opcoes`/`atualizar_principal` e espelho."""
import importlib
from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
from io import StringIO

from django.apps import apps as apps_atuais
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import ProtectedError
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from backoffice_api.tests.fabricas import cliente_logado, criar_loja, criar_usuario
from produtos.forms import ProdutoForms
from produtos.models import Marca, OpcaoPreco, Produto
from produtos.services.opcoes_preco import ErroOpcoesPreco, atualizar_principal, salvar_opcoes
from vendas.models import AnaliseCreditoCliente, Cliente, ComprovantesCliente

D = Decimal
HASH_RAPIDO = ['django.contrib.auth.hashers.MD5PasswordHasher']
MIGRACAO_DADOS = importlib.import_module('produtos.migrations.0033_opcaopreco_dados')


def linha(valor: str, entrada: str, opcao: OpcaoPreco | None = None) -> dict:
    dados = {'valor': D(valor), 'entrada_minima': D(entrada)}
    if opcao is not None:
        dados['id'] = opcao.pk
    return dados


def pares(produto: Produto, **filtros) -> list[tuple]:
    return list(
        produto.opcoes_preco.filter(**filtros).order_by('ordem', 'pk').values_list('valor', 'entrada_minima', 'ordem')
    )


def criar_analise_com(opcao: OpcaoPreco) -> AnaliseCreditoCliente:
    loja = criar_loja('Loja da análise')
    cliente = Cliente.objects.create(loja=loja,
        nome='Cliente Teste', telefone='91999999999', cpf='11122233344', nascimento=date(1990, 1, 1), rg='1',
        cep='66000000', endereco='Rua A', bairro='Centro', cidade='Belém',
        comprovantes=ComprovantesCliente.objects.create(),
    )
    return AnaliseCreditoCliente.objects.create(
        cliente=cliente, loja=loja, produto=opcao.produto, numero_parcelas='10',
        opcao_preco=opcao, valor_produto=opcao.valor, entrada_minima=opcao.entrada_minima,
    )


class OpcaoPrecoModeloTests(TestCase):
    def setUp(self):
        self.produto = Produto.objects.create(nome='Realme C71')

    def criar(self, valor, entrada, **extras):
        with transaction.atomic():
            return OpcaoPreco.objects.create(produto=self.produto, valor=D(valor), entrada_minima=D(entrada), **extras)

    def test_constraints_recusam_valor_zero_entrada_negativa_e_entrada_maior_que_valor(self):
        for valor, entrada in (('0', '0'), ('-1', '0'), ('100', '-1'), ('100', '100.01')):
            with self.subTest(valor=valor, entrada=entrada), self.assertRaises(IntegrityError):
                self.criar(valor, entrada)
        self.assertEqual(self.criar('100', '100').repasse, D('0'))

    def test_repasse_e_opcao_principal(self):
        self.assertIsNone(self.produto.opcao_principal)
        segunda = self.criar('1300', '550', ordem=2)
        self.criar('1200', '350', ordem=1, ativo=False)
        terceira = self.criar('1400', '750', ordem=3)
        self.assertEqual(segunda.repasse, D('750'))
        self.assertEqual(self.produto.opcao_principal, segunda)
        com_prefetch = Produto.objects.prefetch_related('opcoes_preco').get(pk=self.produto.pk)
        with self.assertNumQueries(0):
            self.assertEqual(com_prefetch.opcao_principal, segunda)
        segunda.ativo = False
        segunda.save()
        self.assertEqual(self.produto.opcao_principal, terceira)

    def test_opcao_usada_por_analise_nao_pode_ser_apagada(self):
        opcao = self.criar('1200', '350')
        criar_analise_com(opcao)
        with self.assertRaises(ProtectedError):
            opcao.delete()

    def test_gravacao_fica_no_historico(self):
        opcao = self.criar('1200', '350')
        opcao.valor = D('1250')
        opcao.save()
        self.assertEqual(list(opcao.history.order_by('history_id').values_list('valor', flat=True)), [D('1200'), D('1250')])


class SalvarOpcoesTests(TestCase):
    def setUp(self):
        self.user = criar_usuario('cadastro')
        self.produto = Produto.objects.create(nome='Realme C71', valor=D('1200'), entrada_cliente=D('350'))

    def salvar(self, *linhas):
        return salvar_opcoes(self.produto, list(linhas), user=self.user)

    def assertEspelho(self, valor, entrada):
        self.produto.refresh_from_db()
        self.assertEqual((self.produto.valor, self.produto.entrada_cliente), (valor, entrada))

    def test_cria_tres_opcoes_na_ordem_e_espelha_a_primeira(self):
        self.salvar(linha('1200', '350'), linha('1300', '550'), linha('1400', '750'))
        self.assertEqual(pares(self.produto), [(D('1200'), D('350'), 1), (D('1300'), D('550'), 2), (D('1400'), D('750'), 3)])
        self.assertEspelho(D('1200'), D('350'))
        self.assertEqual(self.produto.opcao_principal.criado_por, self.user)

    def test_edita_e_reordena_muda_a_principal(self):
        a, b, c = self.salvar(linha('1200', '350'), linha('1300', '550'), linha('1400', '750'))
        self.salvar(linha('1300', '550', b), linha('1250', '350', a), linha('1400', '750', c))
        self.assertEqual(pares(self.produto), [(D('1300'), D('550'), 1), (D('1250'), D('350'), 2), (D('1400'), D('750'), 3)])
        self.assertEqual(set(self.produto.opcoes_preco.values_list('pk', flat=True)), {a.pk, b.pk, c.pk})
        self.assertEspelho(D('1300'), D('550'))

    def test_remover_opcao_usada_desativa_e_a_analise_mantem_os_congelados(self):
        a, b = self.salvar(linha('1200', '350'), linha('1300', '550'))
        analise = criar_analise_com(b)
        self.salvar(linha('1200', '350', a))
        b.refresh_from_db()
        self.assertFalse(b.ativo)
        analise.refresh_from_db()
        self.assertEqual((analise.opcao_preco, analise.valor_produto, analise.entrada_minima), (b, D('1300'), D('550')))

    def test_remover_opcao_nao_usada_apaga(self):
        a, b = self.salvar(linha('1200', '350'), linha('1300', '550'))
        self.salvar(linha('1300', '550', b))
        self.assertFalse(OpcaoPreco.objects.filter(pk=a.pk).exists())
        self.assertEspelho(D('1300'), D('550'))

    def test_lista_vazia_deixa_o_produto_sem_valor(self):
        self.salvar(linha('1200', '350'))
        self.salvar()
        self.assertFalse(self.produto.opcoes_preco.exists())
        self.assertEspelho(None, D('0'))

    def test_opcao_de_outro_produto_e_recusada_sem_gravar_nada(self):
        outro = Produto.objects.create(nome='Outro')
        (alheia,) = salvar_opcoes(outro, [linha('900', '100')])
        with self.assertRaises(ErroOpcoesPreco) as erro:
            self.salvar(linha('1200', '350'), linha('900', '100', alheia))
        self.assertEqual(set(erro.exception.campos), {'opcoes_preco.1.id'})
        self.assertFalse(self.produto.opcoes_preco.exists())
        self.assertEqual(alheia.produto_id, OpcaoPreco.objects.get(pk=alheia.pk).produto_id)

    def test_par_repetido_e_linhas_invalidas_apontam_a_linha(self):
        with self.assertRaises(ErroOpcoesPreco) as erro:
            self.salvar(linha('1200', '350'), linha('1200.00', '350.00'), linha('1400', '1500'), linha('0', '0'))
        self.assertEqual(
            set(erro.exception.campos),
            {'opcoes_preco.1.valor', 'opcoes_preco.2.entrada_minima', 'opcoes_preco.3.valor'},
        )
        self.assertIn('linha 1', erro.exception.campos['opcoes_preco.1.valor'][0])
        self.assertFalse(self.produto.opcoes_preco.exists())
        self.assertEspelho(D('1200'), D('350'))

    def test_mesmo_id_duas_vezes_e_recusado(self):
        (a,) = self.salvar(linha('1200', '350'))
        with self.assertRaises(ErroOpcoesPreco) as erro:
            self.salvar(linha('1200', '350', a), linha('1300', '550', a))
        self.assertEqual(set(erro.exception.campos), {'opcoes_preco.1.id'})

    def test_reenviar_opcao_inativa_reativa(self):
        a, b = self.salvar(linha('1200', '350'), linha('1300', '550'))
        criar_analise_com(b)
        self.salvar(linha('1200', '350', a))
        self.salvar(linha('1200', '350', a), linha('1300', '550', b))
        b.refresh_from_db()
        self.assertTrue(b.ativo)

    def test_par_igual_a_opcao_inativa_e_aceito(self):
        a, b = self.salvar(linha('1200', '350'), linha('1300', '550'))
        criar_analise_com(b)
        self.salvar(linha('1200', '350', a))
        self.salvar(linha('1200', '350', a), linha('1300', '550'))
        self.assertEqual(self.produto.opcoes_preco.filter(valor=D('1300')).count(), 2)


class AtualizarPrincipalTests(TestCase):
    def setUp(self):
        self.produto = Produto.objects.create(nome='Realme C71', valor=D('1200'), entrada_cliente=D('350'))

    def test_cria_a_principal_quando_nao_existe(self):
        principal = atualizar_principal(self.produto, D('1200'), D('350'))
        self.assertEqual(pares(self.produto), [(D('1200'), D('350'), 1)])
        self.assertEqual(principal, self.produto.opcao_principal)

    def test_muda_so_a_principal_e_o_espelho(self):
        salvar_opcoes(self.produto, [linha('1200', '350'), linha('1300', '550'), linha('1400', '750')])
        atualizar_principal(self.produto, D('1250'), D('350'))
        self.assertEqual(pares(self.produto), [(D('1250'), D('350'), 1), (D('1300'), D('550'), 2), (D('1400'), D('750'), 3)])
        self.produto.refresh_from_db()
        self.assertEqual((self.produto.valor, self.produto.entrada_cliente), (D('1250'), D('350')))

    def test_valor_vazio_tira_a_principal(self):
        salvar_opcoes(self.produto, [linha('1200', '350')])
        self.assertIsNone(atualizar_principal(self.produto, None, D('0')))
        self.assertFalse(self.produto.opcoes_preco.exists())
        self.produto.refresh_from_db()
        self.assertIsNone(self.produto.valor)

    def test_recusa_entrada_maior_e_par_igual_a_outra_ativa(self):
        salvar_opcoes(self.produto, [linha('1200', '350'), linha('1300', '550')])
        with self.assertRaises(ErroOpcoesPreco) as erro:
            atualizar_principal(self.produto, D('1300'), D('1400'))
        self.assertIn('entrada_cliente', erro.exception.campos)
        with self.assertRaises(ErroOpcoesPreco) as erro:
            atualizar_principal(self.produto, D('1300'), D('550'))
        self.assertIn('valor', erro.exception.campos)
        self.assertEqual(pares(self.produto)[0], (D('1200'), D('350'), 1))


@override_settings(PASSWORD_HASHERS=HASH_RAPIDO)
class EscritoresAntigosEspelhamTests(TestCase):
    """Todo escritor de `valor`/`entrada_cliente` mantém a opção principal."""

    @classmethod
    def setUpTestData(cls):
        cls.loja = criar_loja('Loja A')
        cls.marca = Marca.objects.create(nome='Realme')
        cls.admin = criar_usuario(
            'admin', lojas=(cls.loja,),
            permissoes=('produtos.view_produto', 'produtos.view_all_produtos', 'produtos.add_produto', 'produtos.change_produto'),
        )

    def setUp(self):
        self.produto = Produto.objects.create(nome='Realme C71', marca=self.marca, valor=D('1200'), entrada_cliente=D('350'))
        salvar_opcoes(self.produto, [linha('1200', '350'), linha('1300', '550')])

    def api_vendedor(self) -> APIClient:
        cliente = APIClient()
        cliente.force_authenticate(self.admin)
        return cliente

    def assertPrincipal(self, produto, valor, entrada, total_ativas):
        produto.refresh_from_db()
        self.assertEqual((produto.valor, produto.entrada_cliente), (D(valor), D(entrada)))
        principal = produto.opcao_principal
        self.assertEqual((principal.valor, principal.entrada_minima), (D(valor), D(entrada)))
        self.assertEqual(produto.opcoes_preco.filter(ativo=True).count(), total_ativas)

    def test_api_do_vendedor_edita_e_cria(self):
        url = f'/api/produtos/{self.produto.pk}/'
        resposta = self.api_vendedor().patch(url, {'valor': '1250.00'}, format='json')
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(resposta.json()['valor'], '1250.00')
        self.assertPrincipal(self.produto, '1250', '350', 2)
        self.assertEqual(pares(self.produto)[1], (D('1300'), D('550'), 2))

        resposta = self.api_vendedor().patch(url, {'nome': 'Realme C71 128GB'}, format='json')
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertPrincipal(self.produto, '1250', '350', 2)

        resposta = self.api_vendedor().post(
            f'/api/produtos/?loja={self.loja.pk}', {'nome': 'Novo', 'valor': '900.00', 'entrada_cliente': '100.00'}, format='json'
        )
        self.assertEqual(resposta.status_code, 201, resposta.content)
        self.assertPrincipal(Produto.objects.get(pk=resposta.json()['id']), '900', '100', 1)

    def test_api_do_vendedor_recusa_entrada_maior_e_par_repetido(self):
        url = f'/api/produtos/{self.produto.pk}/'
        resposta = self.api_vendedor().patch(url, {'entrada_cliente': '1300.00'}, format='json')
        self.assertEqual(resposta.status_code, 400, resposta.content)
        resposta = self.api_vendedor().patch(url, {'valor': '1300.00', 'entrada_cliente': '550.00'}, format='json')
        self.assertEqual(resposta.status_code, 400, resposta.content)
        self.assertPrincipal(self.produto, '1200', '350', 2)

    def test_backoffice_corpo_antigo_edita_e_cria(self):
        cliente = cliente_logado(self.admin)
        url = f'/api/bo/v1/catalogo/produtos/{self.produto.pk}/'
        resposta = cliente.patch(url, {'entrada_cliente': '400.00'}, format='json')
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertPrincipal(self.produto, '1200', '400', 2)

        resposta = cliente.patch(url, {'valor': '1300.00', 'entrada_cliente': '550.00'}, format='json')
        self.assertEqual(resposta.status_code, 400, resposta.content)
        self.assertIn('valor', resposta.json()['erro']['campos'])

        corpo = {'nome': 'Novo', 'valor': '900.00', 'entrada_cliente': '100.00', 'marca': self.marca.pk}
        resposta = cliente.post('/api/bo/v1/catalogo/produtos/', corpo, format='json', HTTP_X_LOJA=str(self.loja.pk))
        self.assertEqual(resposta.status_code, 201, resposta.content)
        novo = Produto.objects.get(pk=resposta.json()['id'])
        self.assertPrincipal(novo, '900', '100', 1)
        self.assertEqual(novo.opcao_principal.criado_por, self.admin)

    def test_tela_django_edita_e_cria(self):
        dados = {'nome': 'Realme C71', 'valor': '1210.00', 'entrada_cliente': '350.00', 'marca': self.marca.pk, 'is_iphone': 'False'}
        form = ProdutoForms(dados, instance=self.produto, user=self.admin)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assertPrincipal(self.produto, '1210', '350', 2)

        form = ProdutoForms({**dados, 'valor': '1300.00', 'entrada_cliente': '550.00'}, instance=self.produto, user=self.admin)
        self.assertFalse(form.is_valid())
        self.assertIn('valor', form.errors)

        form = ProdutoForms({**dados, 'nome': 'Novo', 'valor': '800.00', 'entrada_cliente': '50.00'}, user=self.admin)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertPrincipal(form.save(), '800', '50', 1)

    def test_admin_django_edita(self):
        self.admin.is_staff = self.admin.is_superuser = True
        self.admin.save()
        self.client.force_login(self.admin)
        dados = {'nome': 'Realme C71', 'valor': '1220.00', 'entrada_cliente': '350.00', 'marca': self.marca.pk,
                 'ativo': 'on', 'codigo': self.produto.codigo}
        resposta = self.client.post(f'/admin/produtos/produto/{self.produto.pk}/change/', dados)
        self.assertEqual(resposta.status_code, 302, resposta.content[:2000])
        self.assertPrincipal(self.produto, '1220', '350', 2)


class MigracaoDadosFuncoesTests(TestCase):
    """`criar_opcoes`/`apagar_opcoes` da migração 0033 sobre os modelos atuais."""

    def rodar(self, funcao) -> str:
        saida = StringIO()
        with redirect_stdout(saida):
            funcao(apps_atuais, None)
        return saida.getvalue()

    def test_ida_e_volta(self):
        comum = Produto.objects.create(nome='Comum', valor=D('1200'), entrada_cliente=D('400'))
        gemeo = Produto.objects.create(nome='Comum', valor=D('1200'), entrada_cliente=D('600'))
        sem_valor = Produto.objects.create(nome='Sem valor', valor=None)
        zerado = Produto.objects.create(nome='Zerado', valor=D('0'))
        torto = Produto.objects.create(nome='Torto', valor=D('500'), entrada_cliente=D('700'))

        saida = self.rodar(MIGRACAO_DADOS.criar_opcoes)
        self.assertEqual(pares(comum), [(D('1200'), D('400'), 1)])
        self.assertEqual(pares(gemeo), [(D('1200'), D('600'), 1)])
        self.assertEqual(pares(sem_valor) + pares(zerado), [])
        self.assertEqual(pares(torto), [(D('500'), D('500'), 1)])
        self.assertIn(f'produto {torto.pk}', saida)
        self.assertNotIn(f'produto {comum.pk} ', saida)

        self.rodar(MIGRACAO_DADOS.criar_opcoes)  # rodar de novo não duplica
        self.assertEqual(OpcaoPreco.objects.count(), 3)

        self.rodar(MIGRACAO_DADOS.apagar_opcoes)
        self.assertFalse(OpcaoPreco.objects.exists())
        comum.refresh_from_db()
        self.assertEqual((comum.valor, comum.entrada_cliente), (D('1200'), D('400')))


class MigracaoDadosGrafoTests(TransactionTestCase):
    """A migração real, pelo executor: estado anterior → 0033 → volta."""

    ANTES = [('produtos', '0032_opcaopreco'), ('vendas', '0162_historicalparcela_origem_baixa_parcela_origem_baixa')]
    DEPOIS = [('produtos', '0033_opcaopreco_dados')]

    def migrar(self, alvos):
        executor = MigrationExecutor(connection)
        with redirect_stdout(StringIO()):
            executor.migrate(alvos)
        executor.loader.build_graph()
        return executor.loader.project_state(alvos).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_ida_e_volta(self):
        apps = self.migrar(self.ANTES)
        Produto_ = apps.get_model('produtos', 'Produto')
        comum = Produto_.objects.create(nome='Comum', valor=D('1200'), entrada_cliente=D('400'))
        Produto_.objects.create(nome='Sem valor', valor=None, entrada_cliente=D('0'))

        apps = self.migrar(self.DEPOIS)
        OpcaoPreco_ = apps.get_model('produtos', 'OpcaoPreco')
        self.assertEqual(
            list(OpcaoPreco_.objects.values_list('produto_id', 'valor', 'entrada_minima', 'ordem', 'ativo')),
            [(comum.pk, D('1200'), D('400'), 1, True)],
        )

        apps = self.migrar(self.ANTES)
        self.assertFalse(apps.get_model('produtos', 'OpcaoPreco').objects.exists())
        self.assertEqual(apps.get_model('produtos', 'Produto').objects.count(), 2)

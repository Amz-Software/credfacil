"""Lista com filtros e contadores, detalhe, leitura, cursor de mensagens e nova conversa."""
from crm.models import Conversa, Mensagem

from .base import CrmApiTestCase, url


class ListaTests(CrmApiTestCase):
    def test_filas_contadores_e_campos_do_item(self):
        self.receber('Oi', telefone='5591999990001')
        self.conversa_com_humano()
        api = self.api()

        minhas = api.get(url('conversas/'), {'fila': 'minhas'}).json()
        sem_dono = api.get(url('conversas/'), {'fila': 'sem_dono'}).json()

        self.assertEqual(minhas['count'], 1)
        self.assertEqual(sem_dono['count'], 1)
        self.assertEqual(minhas['contadores'], {'minhas': 1, 'sem_dono': 1, 'automatico': 0, 'todas': 2})
        item = sem_dono['results'][0]
        self.assertEqual(item['modo'], 'AGUARDANDO')
        self.assertTrue(item['janela']['aberta'])
        self.assertIsNotNone(item['motivo_transferencia'])
        self.assertEqual(item['ultima_mensagem']['direcao'], 'SAIDA')  # boas-vindas automática
        self.assertEqual(item['telefone_formatado'], '+55 (91) 99999-0001')
        self.assertNotIn('clientes', item)  # nomes de clientes só no painel (escopo de lojas)

    def test_busca_por_texto_e_telefone(self):
        self.receber('Quero um iPhone 15', telefone='5591988887777')
        self.receber('Outra coisa', telefone='5591911112222')
        api = self.api()

        por_texto = api.get(url('conversas/'), {'fila': 'todas', 'busca': 'iphone'}).json()
        por_telefone = api.get(url('conversas/'), {'fila': 'todas', 'busca': '88887777'}).json()

        self.assertEqual((por_texto['count'], por_telefone['count']), (1, 1))

    def test_filtros_nao_lidas_situacao_e_ordem(self):
        self.receber('Oi', telefone='5591999990001')
        conversa = self.receber('Oi', telefone='5591999990002').conversa
        Conversa.objects.filter(pk=conversa.pk).update(nao_lidas=0, situacao='RESOLVIDA')
        api = self.api()

        nao_lidas = api.get(url('conversas/'), {'fila': 'todas', 'nao_lidas': 'true'}).json()
        resolvidas = api.get(url('conversas/'), {'fila': 'todas', 'situacao': 'RESOLVIDA'}).json()
        espera = api.get(url('conversas/'), {'fila': 'todas', 'ordenar': 'espera'})

        self.assertEqual(nao_lidas['count'], 1)
        self.assertEqual([c['id'] for c in resolvidas['results']], [conversa.pk])
        self.assertEqual(espera.status_code, 200)

    def test_filtro_categoria_da_fila_automatico(self):
        from datetime import date

        from crm.models import TentativaContato
        from crm.tests.fabrica_cobranca import criar_cliente, criar_parcelas
        from vendas.models import Loja

        loja = Loja.objects.create(nome='Loja Teste')
        cliente_dia_10 = criar_cliente(loja, 'Cliente Dez', '91988880010', '00000000010')
        parcela_10 = criar_parcelas(cliente_dia_10, self.atendente, [date(2026, 12, 10)])[0]
        aviso = self.receber('Oi', telefone='5591999990010').conversa
        compra = self.receber('Oi', telefone='5591999990011').conversa
        sozinha = self.receber('Oi', telefone='5591999990012').conversa
        mensagem_aviso = Mensagem.objects.create(
            conversa=aviso, direcao=Mensagem.Direcao.SAIDA, autor=Mensagem.Autor.AUTOMATICO,
            tipo=Mensagem.Tipo.TEXTO, texto='Lembrete', origem=Mensagem.Origem.COBRANCA)
        TentativaContato.objects.create(
            cliente=cliente_dia_10, numero='5591988880010', tipo=TentativaContato.Tipo.AVISO_ANTES,
            parcela=parcela_10, mensagem=mensagem_aviso)
        Mensagem.objects.create(
            conversa=compra, direcao=Mensagem.Direcao.SAIDA, autor=Mensagem.Autor.AUTOMATICO,
            tipo=Mensagem.Tipo.TEXTO, texto='Compra confirmada', origem=Mensagem.Origem.COMPRA)
        api = self.api()

        def ids(categoria: str) -> set[int]:
            resposta = api.get(url('conversas/'), {'fila': 'todas', 'categoria': categoria})
            self.assertEqual(resposta.status_code, 200)
            return {c['id'] for c in resposta.json()['results']}

        self.assertEqual(ids('venc_10'), {aviso.pk})
        self.assertEqual(ids('venc_1'), set())
        self.assertEqual(ids('boas_vindas'), {compra.pk})
        self.assertEqual(ids('cliente'), {sozinha.pk})
        self.assertEqual(api.get(url('conversas/'), {'fila': 'todas', 'categoria': 'outra'}).status_code, 400)

    def test_mais_prazo_no_item_e_no_filtro(self):
        from datetime import date, timedelta

        from crm.tests.fabrica_cobranca import criar_cliente, criar_parcelas
        from vendas.models import Loja, Pagamento

        loja = Loja.objects.create(nome='Loja Teste')
        vencimento = date.today() + timedelta(days=5)
        com_prazo = criar_cliente(loja, 'Cliente Prazo', '91988880020', '00000000020')
        quitado = criar_cliente(loja, 'Cliente Quitado', '91988880021', '00000000021')
        sem_marca = criar_cliente(loja, 'Cliente Normal', '91988880022', '00000000022')
        pagamentos = {c.pk: criar_parcelas(c, self.atendente, [vencimento])[0].pagamento_id
                      for c in (com_prazo, quitado, sem_marca)}
        Pagamento.objects.filter(pk=pagamentos[com_prazo.pk]).update(mais_prazo=True)
        # Conta quitada com a marca antiga não conta: não há mais o que cobrar.
        Pagamento.objects.filter(pk=pagamentos[quitado.pk]).update(mais_prazo=True, quitado=True)
        conversas = {}
        for final, cliente in (('20', com_prazo), ('21', quitado), ('22', sem_marca)):
            conversas[cliente.pk] = self.receber('Oi', telefone=f'55919999900{final}').conversa
            conversas[cliente.pk].clientes.add(cliente)
        sem_cliente = self.receber('Oi', telefone='5591999990023').conversa
        api = self.api()

        todas = api.get(url('conversas/'), {'fila': 'todas'}).json()['results']
        filtradas = api.get(url('conversas/'), {'fila': 'todas', 'mais_prazo': 'true'}).json()

        self.assertEqual({c['id']: c['mais_prazo'] for c in todas}, {
            conversas[com_prazo.pk].pk: True, conversas[quitado.pk].pk: False,
            conversas[sem_marca.pk].pk: False, sem_cliente.pk: False,
        })
        self.assertEqual([c['id'] for c in filtradas['results']], [conversas[com_prazo.pk].pk])
        self.assertEqual(filtradas['contadores']['todas'], 4)  # filtro não mexe nos contadores das filas

    def test_paginacao(self):
        for final in range(3):
            self.receber('Oi', telefone=f'559199999000{final}')

        pagina = self.api().get(url('conversas/'), {'fila': 'todas', 'page_size': 2, 'page': 2}).json()

        self.assertEqual((pagina['count'], pagina['total_pages'], len(pagina['results'])), (3, 2, 1))

    def test_filtro_invalido_recebe_400_com_campos(self):
        resposta = self.api().get(url('conversas/'), {'fila': 'outra', 'ordenar': 'nome'})

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(set(self.erro(resposta)['campos']), {'fila', 'ordenar'})


class ConversaTests(CrmApiTestCase):
    def test_detalhe_nao_marca_como_lida_e_mostra_bloqueio(self):
        conversa = self.receber('Oi').conversa

        detalhe = self.api().get(url(f'conversas/{conversa.pk}/')).json()

        conversa.refresh_from_db()
        self.assertEqual(conversa.nao_lidas, 1)
        self.assertEqual(detalhe['bloqueio']['motivo'], 'NAO_ASSUMIDA')
        self.assertFalse(detalhe['pode_responder'])
        self.assertTrue(detalhe['acoes']['assumir'])
        self.assertFalse(detalhe['acoes']['puxar'])
        self.assertEqual(len(detalhe['notas']), 1)  # nota de transferência
        self.assertEqual(detalhe['painel'], {'clientes': [], 'sugeridos': []})
        self.assertEqual(detalhe['programadas'], [])

    def test_ler_zera_nao_lidas_e_manda_recibo(self):
        conversa = self.receber('Oi').conversa

        with self.em_commit():
            resposta = self.api().post(url(f'conversas/{conversa.pk}/ler/'))

        conversa.refresh_from_db()
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual((resposta.json()['nao_lidas'], conversa.nao_lidas), (0, 0))
        entrada = Mensagem.objects.get(conversa=conversa, direcao='ENTRADA')
        self.assertIsNotNone(entrada.lida_em)

    def test_detalhe_para_quem_nao_e_dono(self):
        conversa = self.conversa_com_humano(self.outro)

        detalhe = self.api().get(url(f'conversas/{conversa.pk}/')).json()

        self.assertEqual(detalhe['bloqueio']['motivo'], 'OUTRO_DONO')
        self.assertTrue(detalhe['acoes']['puxar'])
        self.assertFalse(detalhe['acoes']['atribuir'])
        self.assertEqual(detalhe['assumida_por']['id'], self.outro.pk)


class MensagensTests(CrmApiTestCase):
    def test_cursor_volta_no_tempo_sem_repetir(self):
        conversa = self.conversa_com_humano()
        for i in range(60):
            Mensagem.objects.create(conversa=conversa, direcao='SAIDA', autor='HUMANO', texto=f'm{i}',
                                    status='ENVIADO')
        total = Mensagem.objects.filter(conversa=conversa).count()
        api = self.api()

        primeira = api.get(url(f'conversas/{conversa.pk}/mensagens/')).json()
        segunda = api.get(url(f'conversas/{conversa.pk}/mensagens/'),
                          {'antes': primeira['proximo_cursor']}).json()

        self.assertEqual(len(primeira['results']), 50)
        self.assertTrue(primeira['tem_mais_antigas'])
        self.assertEqual(primeira['results'][-1]['texto'], 'm59')  # ordem cronológica
        self.assertEqual(primeira['proximo_cursor'], primeira['results'][0]['id'])
        self.assertFalse(segunda['tem_mais_antigas'])
        self.assertIsNone(segunda['proximo_cursor'])
        ids = [m['id'] for m in segunda['results'] + primeira['results']]
        self.assertEqual((len(ids), len(set(ids))), (total, total))

    def test_limite_e_cursor_invalidos(self):
        conversa = self.conversa_com_humano()
        outra = self.receber('Oi', telefone='5591988880000').conversa
        alheia = Mensagem.objects.filter(conversa=outra).first()
        api = self.api()

        limite = api.get(url(f'conversas/{conversa.pk}/mensagens/'), {'limite': 500})
        cursor = api.get(url(f'conversas/{conversa.pk}/mensagens/'), {'antes': alheia.pk})
        pequeno = api.get(url(f'conversas/{conversa.pk}/mensagens/'), {'limite': 1}).json()

        self.assertEqual((limite.status_code, cursor.status_code), (400, 400))
        self.assertIn('antes', self.erro(cursor)['campos'])
        self.assertEqual(len(pequeno['results']), 1)
        self.assertTrue(pequeno['tem_mais_antigas'])

    def test_campos_da_mensagem(self):
        conversa = self.conversa_com_humano()

        mensagem = self.api().get(url(f'conversas/{conversa.pk}/mensagens/')).json()['results'][0]

        for campo in ('id', 'direcao', 'autor', 'autor_nome', 'tipo', 'tipo_display', 'texto', 'status',
                      'status_display', 'criado_em', 'responde_a', 'reacao_cliente', 'midia', 'pode_reenviar'):
            with self.subTest(campo=campo):
                self.assertIn(campo, mensagem)
        self.assertEqual((mensagem['direcao'], mensagem['autor_nome']), ('ENTRADA', 'Maria Souza'))


class IniciarTests(CrmApiTestCase):
    def test_iniciar_com_abertura_aprovada(self):
        modelo = self.abertura_aprovada('Boas notícias', 'Olá {nome}, temos uma novidade sobre seu pedido.')

        resposta = self.api(self.gestor).post(url('conversas/iniciar/'), {
            'telefone': '(91) 98888-1111', 'modelo': modelo.chave, 'nome': 'João Lima'}, format='json')

        conversa = Conversa.objects.get(telefone='5591988881111')
        self.assertEqual(resposta.status_code, 201)
        self.assertEqual(resposta.json()['id'], conversa.pk)
        self.assertEqual(conversa.assumida_por, self.gestor)
        self.assertEqual(Mensagem.objects.get(conversa=conversa).origem, Mensagem.Origem.ABERTURA)

    def test_iniciar_sem_abertura_aprovada_recebe_409(self):
        resposta = self.api().post(url('conversas/iniciar/'), {'telefone': '91988881111', 'modelo': 'nao-existe'},
                                   format='json')

        self.assertEqual(resposta.status_code, 409)
        self.assertEqual(self.erro(resposta)['codigo'], 'conflito')
        self.assertFalse(Conversa.objects.exists())

    def test_iniciar_sem_campos_recebe_400(self):
        resposta = self.api().post(url('conversas/iniciar/'), {}, format='json')

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(set(self.erro(resposta)['campos']), {'telefone', 'modelo'})

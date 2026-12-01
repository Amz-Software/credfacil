"""Contexto do turno: resposta a aviso de cobrança e "ok" depois de um atendimento encerrado não recebem o menu."""
from datetime import timedelta

from django.utils import timezone

from crm.models import Conversa, Mensagem
from crm.services.assistente import contexto, identidade, instrucoes
from crm.tests.test_assistente import AssistenteBase, ferramenta, texto

TELEFONE = '5591999990000'
AVISO = 'Oi, Maria! A parcela de R$ 240,00 do seu aparelho vence hoje, 01/12/2026.'


class ContextoBase(AssistenteBase):
    def conversa_com_aviso(self, ha: timedelta = timedelta(minutes=10)) -> Conversa:
        conversa = Conversa.objects.create(telefone=TELEFONE)
        aviso = Mensagem.objects.create(
            conversa=conversa, direcao=Mensagem.Direcao.SAIDA, autor=Mensagem.Autor.AUTOMATICO,
            origem=Mensagem.Origem.COBRANCA, texto=AVISO, status=Mensagem.Status.ENTREGUE,
            dados={'cobranca': {'tipo': 'AVISO_DIA', 'parcela_id': 1, 'sequencia': 0}, 'pessoal': True})
        Mensagem.objects.filter(pk=aviso.pk).update(criado_em=timezone.now() - ha)
        return conversa

    def menus_enviados(self) -> int:
        return Mensagem.objects.filter(direcao=Mensagem.Direcao.SAIDA, dados__menu=True).count()


class MenuNaCobrancaTests(ContextoBase):
    def test_bom_dia_depois_do_aviso_nao_recebe_o_menu(self):
        self.conversa_com_aviso()
        roteiro = self.com_roteiro(
            ferramenta('mostrar_menu', {}),
            texto('Bom dia! Quer que eu te mande o PIX dessa parcela? Se já pagou, me envia o comprovante.'))

        self.receber('Bom dia', telefone=TELEFONE, wamid='w1')

        self.assertEqual(self.menus_enviados(), 0)
        self.assertIn('cobrança', roteiro.resultado(1)['content'])
        ultima = Mensagem.objects.filter(direcao=Mensagem.Direcao.SAIDA).latest('id')
        self.assertIn('comprovante', ultima.texto)

    def test_cliente_que_pede_o_menu_recebe_mesmo_depois_do_aviso(self):
        self.conversa_com_aviso()
        self.com_roteiro(ferramenta('mostrar_menu', {'cliente_pediu': True}), texto(''))

        self.receber('me manda as opções', telefone=TELEFONE, wamid='w1')

        self.assertEqual(self.menus_enviados(), 1)

    def test_aviso_antigo_nao_impede_o_menu(self):
        self.conversa_com_aviso(ha=contexto.JANELA_COBRANCA + timedelta(hours=1))
        self.com_roteiro(ferramenta('mostrar_menu', {}), texto(''))

        self.receber('oi', telefone=TELEFONE, wamid='w1')

        self.assertEqual(self.menus_enviados(), 1)

    def test_contexto_do_turno_avisa_que_a_conversa_veio_da_cobranca(self):
        conversa = self.conversa_com_aviso()

        bloco = instrucoes.bloco_turno(conversa)

        self.assertIn('aviso automático de cobrança', bloco)
        self.assertIn('comprovante', bloco)
        self.assertIn('Não use mostrar_menu', bloco)


class OkDepoisDoEncerramentoTests(ContextoBase):
    def test_ok_logo_depois_do_encerramento_nao_recebe_o_menu(self):
        conversa = self.conversa_com_aviso(ha=timedelta(minutes=30))
        identidade.marcar_encerramento(conversa)
        roteiro = self.com_roteiro(ferramenta('mostrar_menu', {}), texto('Por nada! Qualquer coisa, é só chamar.'))

        self.receber('Ok', telefone=TELEFONE, wamid='w1')

        self.assertEqual(self.menus_enviados(), 0)
        self.assertIn('encerrado', roteiro.resultado(1)['content'])

    def test_contexto_do_encerramento_tem_prioridade_sobre_o_aviso(self):
        conversa = self.conversa_com_aviso(ha=timedelta(minutes=30))
        identidade.marcar_encerramento(conversa)

        bloco = instrucoes.bloco_turno(conversa)

        self.assertIn('acabou de ser encerrado', bloco)
        self.assertNotIn('aviso automático de cobrança', bloco)

    def test_conversa_nova_sem_contexto_continua_com_o_menu(self):
        conversa = Conversa.objects.create(telefone=TELEFONE)

        self.assertEqual(contexto.motivo_sem_menu(conversa), '')

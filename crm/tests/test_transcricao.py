"""Transcrição de áudio: o Whisper só aceita o arquivo pela extensão do nome (ogg, mp3, webm...)."""
import tempfile
from unittest import mock

from django.core.files.base import ContentFile

from crm.models import Mensagem
from crm.services import midias
from crm.tests.base import CrmTestCase

MIME_WHATSAPP = 'audio/ogg; codecs=opus'


def _resposta_whisper(texto: str) -> mock.Mock:
    resposta = mock.Mock()
    resposta.json.return_value = {'text': texto}
    resposta.raise_for_status.return_value = None
    return resposta


class TranscricaoTests(CrmTestCase):
    def _audio_recebido(self) -> Mensagem:
        self.receber('', tipo='AUDIO', midia_id='media.audio', midia_meta={'mime': MIME_WHATSAPP})
        return Mensagem.objects.get(tipo=Mensagem.Tipo.AUDIO)

    def _transcrever(self, mensagem: Mensagem, texto: str = 'quero pagar a parcela') -> mock.Mock:
        Mensagem.objects.filter(pk=mensagem.pk).update(transcricao_status=Mensagem.Transcricao.PENDENTE)
        mensagem.refresh_from_db()
        with mock.patch.dict('os.environ', {'OPENAI_API_KEY': 'chave-de-teste'}), \
                mock.patch('crm.services.midias.modo_integracao', return_value='real'), \
                mock.patch('crm.services.midias.requests.post', return_value=_resposta_whisper(texto)) as post:
            midias.transcrever(mensagem)
        return post

    def test_audio_do_whatsapp_e_salvo_com_extensao_ogg(self):
        mensagem = self._audio_recebido()
        temporario = tempfile.NamedTemporaryFile(delete=False)
        temporario.write(b'OggS-audio')
        temporario.close()

        with mock.patch('crm.whatsapp.ProviderSimulado.baixar_midia',
                        return_value=(temporario.name, MIME_WHATSAPP, '')):
            midias.baixar(mensagem.midia)

        mensagem.midia.refresh_from_db()
        self.assertTrue(mensagem.midia.arquivo.name.endswith('.ogg'), mensagem.midia.arquivo.name)

    def test_transcricao_manda_nome_ogg_mesmo_com_arquivo_antigo_bin(self):
        mensagem = self._audio_recebido()
        midia = mensagem.midia
        midia.arquivo.save('antigo.bin', ContentFile(b'OggS-audio'), save=False)
        midia.status = midia.Status.OK
        midia.save()

        post = self._transcrever(mensagem)

        nome, _conteudo, mime = post.call_args.kwargs['files']['file']
        mensagem.refresh_from_db()
        self.assertEqual((nome, mime), ('audio.ogg', 'audio/ogg'))
        self.assertEqual(mensagem.texto, 'quero pagar a parcela')
        self.assertEqual(mensagem.transcricao_status, Mensagem.Transcricao.OK)

    def test_extensao_pelo_tipo_do_audio(self):
        self.assertEqual(midias.extensao_do_mime(MIME_WHATSAPP), '.ogg')
        self.assertEqual(midias.extensao_do_mime('audio/webm'), '.webm')
        self.assertEqual(midias.extensao_do_mime('audio/mpeg'), '.mp3')
        self.assertEqual(midias.extensao_do_mime('application/x-desconhecido'), '.bin')

"""Contexto que o histórico não mostra ao assistente.

- A conversa veio de um aviso automático de cobrança: o cliente já está falando de uma parcela.
- O atendimento acabou de ser encerrado: o histórico recomeça do zero, então um "ok" ou "obrigado"
  pareceria o primeiro contato.

Nos dois casos o menu de boas-vindas não cabe (casos reais em produção, 2026-12).
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.utils import timezone

from crm.models import Conversa, Mensagem, TentativaContato
from crm.services.assistente import identidade

JANELA_COBRANCA = timedelta(days=3)
JANELA_ENCERRAMENTO = timedelta(hours=6)

MENU_APOS_ENCERRAMENTO = ('Menu não enviado: o atendimento anterior acabou de ser encerrado. Responda com uma '
                          'frase curta e cordial, sem menu; se o cliente só agradeceu ou confirmou, use '
                          'encerrar_atendimento.')
MENU_APOS_COBRANCA = ('Menu não enviado: a conversa veio de um aviso automático de cobrança. Responda a partir '
                      'dele: cumprimente, pergunte se quer receber o PIX da parcela e, se já pagou, peça o '
                      'comprovante.')


@dataclass(frozen=True)
class Situacao:
    encerrada_em: datetime | None = None
    aviso: Mensagem | None = None


def _aviso_recente(conversa: Conversa) -> Mensagem | None:
    return (Mensagem.objects
            .filter(conversa=conversa, direcao=Mensagem.Direcao.SAIDA, origem=Mensagem.Origem.COBRANCA,
                    criado_em__gte=timezone.now() - JANELA_COBRANCA)
            .exclude(status=Mensagem.Status.ERRO)
            .order_by('-criado_em', '-id').first())


def situacao(conversa: Conversa) -> Situacao:
    """O que vale agora: o encerramento recente ou o aviso de cobrança, o que for mais novo."""
    encerrada = identidade.encerrada_em(conversa)
    if encerrada and timezone.now() - encerrada > JANELA_ENCERRAMENTO:
        encerrada = None
    aviso = _aviso_recente(conversa)
    if encerrada and (aviso is None or encerrada > aviso.criado_em):
        return Situacao(encerrada_em=encerrada)
    return Situacao(aviso=aviso)


def _etapa(aviso: Mensagem) -> str:
    tipo = ((aviso.dados or {}).get('cobranca') or {}).get('tipo')
    return TentativaContato.Tipo(tipo).label.lower() if tipo in TentativaContato.Tipo.values else 'cobrança'


def linhas_do_turno(conversa: Conversa) -> list[str]:
    atual = situacao(conversa)
    if atual.encerrada_em:
        minutos = max(1, int((timezone.now() - atual.encerrada_em).total_seconds() // 60))
        return [f'O atendimento anterior acabou de ser encerrado (há {minutos} min). Se o cliente só agradecer, '
                'confirmar ou se despedir (ok, obrigado, blz), responda com uma frase curta e cordial e use '
                'encerrar_atendimento. Não use mostrar_menu. Se ele trouxer um assunto novo, atenda normalmente.']
    if atual.aviso:
        quando = timezone.localtime(atual.aviso.criado_em)
        return [f'Esta conversa veio de um aviso automático de cobrança ({_etapa(atual.aviso)}) enviado em '
                f'{quando:%d/%m às %H:%M}: o cliente está respondendo a ele. Não use mostrar_menu, a não ser que '
                'o cliente peça as opções. Se ele só cumprimentar ou disser ok/blz, cumprimente e pergunte se quer '
                'receber o PIX da parcela; se já pagou, peça para enviar o comprovante por aqui.']
    return []


def motivo_sem_menu(conversa: Conversa) -> str:
    """Instrução para o modelo quando o menu não cabe; '' quando pode mandar."""
    atual = situacao(conversa)
    if atual.encerrada_em:
        return MENU_APOS_ENCERRAMENTO
    if atual.aviso:
        return MENU_APOS_COBRANCA
    return ''

"""PDF da proposta comercial do vendedor (etapa Produto da nova solicitação).

Só gera o arquivo: não grava nada nem envia para o cliente. Produto, opção de preço (opcional,
padrão: a principal), entrada e parcelas vêm do navegador; preço, total financiado e parcela são recalculados aqui.
"""
from django.http import HttpResponse
from drf_spectacular.utils import extend_schema, OpenApiTypes
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from api.escopo import ids_lojas_do_usuario, loja_no_escopo
from api.pdf import gerar_pdf_proposta
from api.serializers import PropostaComercialInputSerializer
from backoffice_api.catalogo.views.produtos import PDFRenderer
from vendas.models import Loja
from vendas.services import ErroDeNegocio
from vendas.services.erros import NAO_ENCONTRADO, PROIBIDO
from vendas.services.opcao_preco import ErroDeCampo, opcao_para_simular
from vendas.services.proposta import calcular_proposta

from .comum import _resposta_de_erro


class PropostaComercialMixin:
    @extend_schema(
        tags=["Solicitacoes"],
        request=PropostaComercialInputSerializer,
        responses={(200, "application/pdf"): OpenApiTypes.BINARY, 400: OpenApiTypes.OBJECT},
    )
    @action(
        detail=False, methods=["post"], url_path="proposta-pdf", renderer_classes=[JSONRenderer, PDFRenderer],
    )
    def proposta_pdf(self, request):
        entrada = PropostaComercialInputSerializer(data=request.data)
        if not entrada.is_valid():
            return Response(
                {"detail": "Erros de validacao.", "errors": entrada.errors}, status=status.HTTP_400_BAD_REQUEST,
            )
        dados = entrada.validated_data

        try:
            loja = self._loja_da_proposta(request, dados)
            produto = loja.produtos_permitidos_qs().select_related("marca").filter(pk=dados["produto"]).first()
            if produto is None:
                raise ErroDeNegocio("Produto não disponível para esta loja.", codigo=NAO_ENCONTRADO)
            opcao = opcao_para_simular(produto, dados.get("opcao_preco"))
            proposta = calcular_proposta(
                produto, opcao=opcao, entrada=dados.get("entrada"), numero_parcelas=dados["numero_parcelas"],
            )
        except ErroDeCampo as erro:
            campo = "entrada" if erro.campo == "entrada_informada" else erro.campo
            return Response(
                {"detail": erro.mensagem, "errors": {campo: [erro.mensagem]}}, status=erro.status_http,
            )
        except ErroDeNegocio as erro:
            return _resposta_de_erro(erro)

        resposta = HttpResponse(gerar_pdf_proposta(proposta, loja=loja), content_type="application/pdf")
        resposta["Content-Disposition"] = f'inline; filename="proposta-{produto.pk}.pdf"'
        return resposta

    def _loja_da_proposta(self, request, dados):
        """Loja do corpo/query, da sessão, a principal do usuário ou a única a que ele pertence.

        A loja escolhida não concede acesso por si só: o usuário precisa estar vinculado a ela
        (ou ter acesso global).
        """
        user = request.user
        loja_id = dados.get("loja") or request.query_params.get("loja") or request.session.get("loja_id")
        if not loja_id:
            loja_id = getattr(user, "loja_id", None)
        if not loja_id:
            lojas = ids_lojas_do_usuario(user)
            loja_id = next(iter(lojas)) if len(lojas) == 1 else None
        if not loja_id:
            raise ErroDeNegocio("Informe a loja da proposta.")
        try:
            loja_id = int(loja_id)
        except (TypeError, ValueError):
            raise ErroDeNegocio("Parametro loja invalido.")
        if not loja_no_escopo(user, loja_id):
            raise ErroDeNegocio("Sem acesso a loja informada.", codigo=PROIBIDO)
        loja = Loja.objects.filter(pk=loja_id).first()
        if loja is None:
            raise ErroDeNegocio("Loja informada nao encontrada.", codigo=NAO_ENCONTRADO)
        return loja

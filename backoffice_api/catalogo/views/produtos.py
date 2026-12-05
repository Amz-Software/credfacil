"""Produtos: lista, detalhe, criação, edição, ativar/desativar, simulação (tabela e livre) e PDFs."""
import json
import re

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.response import Response

from backoffice_api.nucleo.erros import ErroBackoffice
from backoffice_api.nucleo.papel import tamanho_pagina
from backoffice_api.vendas.entradas import achatar_erros, validar_entrada
from produtos.models import Produto
from produtos.serializers import PREFETCH_OPCOES_ATIVAS

from ..base import CatalogoAPIView, CatalogoViewSet, loja_escolhida, lojas_para_filtro
from ..filtros import ORDENACAO_PRODUTOS, filtrar_produtos, ler_busca, ler_id, ordenar
from ..pdf import gerar_pdf_produtos, gerar_pdf_simulacao
from ..serializers import (
    CatalogoMotivoOpcionalSerializer,
    CatalogoProdutoDetalheSerializer,
    CatalogoProdutoEntradaSerializer,
    CatalogoProdutoListaSerializer,
    CatalogoSimulacaoEntradaSerializer,
    CatalogoSimulacaoLivreEntradaSerializer,
    CatalogoSimulacaoLivreSerializer,
    CatalogoSimulacaoSerializer,
    opcao_do_produto,
)
from ..servicos import (
    PERMISSAO_VER_TODOS_PRODUTOS,
    marcas_visiveis,
    produtos_visiveis,
    simular_livre,
    simular_parcelas,
)

VER = 'produtos.view_produto'
CRIAR = 'produtos.add_produto'
ALTERAR = 'produtos.change_produto'
ATIVAR_DESATIVAR = 'produtos.delete_produto'
TAG = ['bo-catalogo']

PARAMETROS_LISTA = [
    OpenApiParameter('busca', OpenApiTypes.STR, description='Nome (contém) ou código exato.'),
    OpenApiParameter('marca', OpenApiTypes.INT),
    OpenApiParameter('ativo', OpenApiTypes.STR, enum=['sim', 'nao', 'todos'],
                     description='Só com produtos.view_all_produtos (padrão: todos); sem ela, só ativos.'),
    OpenApiParameter('ordenar', OpenApiTypes.STR, description='nome, codigo, valor, entrada_cliente, criado_em (- para decrescente).'),
]

PARAMETROS_PAPEL = [
    OpenApiParameter('papel', OpenApiTypes.STR, description='A4 (padrão), A3, A2, A1, carta, oficio.'),
    OpenApiParameter('orientacao', OpenApiTypes.STR, enum=['retrato', 'paisagem'], description='Padrão: retrato.'),
]


class PDFRenderer(BaseRenderer):
    """Permite `Accept: application/pdf`; erros continuam saindo em JSON."""

    media_type = 'application/pdf'
    format = 'pdf'
    charset = None
    render_style = 'binary'

    def render(self, data, accepted_media_type=None, renderer_context=None) -> bytes:
        if isinstance(data, bytes):
            return data
        return json.dumps(data, ensure_ascii=False).encode('utf-8')


def _validar(entrada) -> None:
    """Erros aninhados (linhas de `opcoes_preco`) saem como `opcoes_preco.<i>.<campo>`."""
    if not entrada.is_valid():
        raise ValidationError(achatar_erros(entrada.errors))


def _produtos_da_requisicao(view):
    return produtos_visiveis(view.request.user, lojas_para_filtro(view), loja_escolhida(view)).select_related(
        'marca', 'tipo', 'criado_por', 'modificado_por'
    )


def _lista_filtrada(view):
    params = view.request.query_params
    pode_ver_inativos = view.request.user.has_perm(PERMISSAO_VER_TODOS_PRODUTOS)
    produtos = filtrar_produtos(_produtos_da_requisicao(view), params, pode_ver_inativos=pode_ver_inativos)
    return ordenar(produtos, params, ORDENACAO_PRODUTOS, padrao=('nome', 'pk'))


@extend_schema(tags=TAG)
class ProdutoViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    CatalogoViewSet,
):
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    permissoes = {
        'list': [VER],
        'retrieve': [VER],
        'simulacao': [VER],
        'simulacao_livre': [VER],
        'simulacao_livre_pdf': [VER],
        'create': [CRIAR],
        'partial_update': [ALTERAR],
        'ativar': [ATIVAR_DESATIVAR],
        'desativar': [ATIVAR_DESATIVAR],
    }

    def get_queryset(self):
        if self.action == 'list':
            return _lista_filtrada(self).prefetch_related(PREFETCH_OPCOES_ATIVAS)
        return _produtos_da_requisicao(self)

    def get_serializer_class(self):
        if self.action == 'list':
            return CatalogoProdutoListaSerializer
        if self.action in ('create', 'partial_update'):
            return CatalogoProdutoEntradaSerializer
        return CatalogoProdutoDetalheSerializer

    def _contexto_entrada(self) -> dict:
        return {'request': self.request, 'marcas': marcas_visiveis(lojas_para_filtro(self))}

    def _detalhe(self, produto: Produto) -> dict:
        recarregado = Produto.objects.select_related('marca', 'tipo', 'criado_por', 'modificado_por').get(pk=produto.pk)
        return CatalogoProdutoDetalheSerializer(recarregado, context={'request': self.request}).data

    @extend_schema(parameters=PARAMETROS_LISTA)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(request=CatalogoProdutoEntradaSerializer, responses={201: CatalogoProdutoDetalheSerializer})
    def create(self, request):
        entrada = CatalogoProdutoEntradaSerializer(data=request.data, context=self._contexto_entrada())
        _validar(entrada)
        produto = entrada.save(loja=loja_escolhida(self), criado_por=request.user, modificado_por=request.user)
        return Response(self._detalhe(produto), status=status.HTTP_201_CREATED)

    @extend_schema(request=CatalogoProdutoEntradaSerializer, responses=CatalogoProdutoDetalheSerializer)
    def partial_update(self, request, pk=None):
        produto = self.get_object()
        entrada = CatalogoProdutoEntradaSerializer(produto, data=request.data, partial=True, context=self._contexto_entrada())
        _validar(entrada)
        produto = entrada.save(modificado_por=request.user)
        return Response(self._detalhe(produto))

    def _alterar_situacao(self, ativo: bool) -> Response:
        produto = self.get_object()
        entrada = CatalogoMotivoOpcionalSerializer(data=self.request.data)
        entrada.is_valid(raise_exception=True)
        if produto.ativo != ativo:
            produto.ativo = ativo
            produto.save(user=self.request.user)
            self.auditar(
                'produto_ativado' if ativo else 'produto_desativado',
                objeto=produto,
                descricao=f'Produto {produto.nome}',
                motivo=entrada.validated_data.get('motivo', ''),
            )
        return Response(self._detalhe(produto))

    @extend_schema(request=CatalogoMotivoOpcionalSerializer, responses=CatalogoProdutoDetalheSerializer)
    @action(detail=True, methods=['post'])
    def ativar(self, request, pk=None):
        return self._alterar_situacao(True)

    @extend_schema(request=CatalogoMotivoOpcionalSerializer, responses=CatalogoProdutoDetalheSerializer)
    @action(detail=True, methods=['post'])
    def desativar(self, request, pk=None):
        return self._alterar_situacao(False)

    @extend_schema(
        parameters=[
            OpenApiParameter('entrada', OpenApiTypes.DECIMAL, description='Padrão: entrada mínima da opção de preço.'),
            OpenApiParameter('opcao', OpenApiTypes.INT, description='Opção de preço ativa do produto. Padrão: a principal.'),
        ],
        responses=CatalogoSimulacaoSerializer,
    )
    @action(detail=True, methods=['get'])
    def simulacao(self, request, pk=None):
        produto = self.get_object()
        entrada = CatalogoSimulacaoEntradaSerializer(data=request.query_params)
        entrada.is_valid(raise_exception=True)
        valor_entrada = entrada.validated_data.get('entrada')
        opcao = opcao_do_produto(produto, entrada.validated_data.get('opcao'))
        valor = opcao.valor if opcao else produto.valor
        if valor_entrada is not None and valor is not None and valor_entrada > valor:
            mensagem = 'A entrada não pode ser maior que o valor do produto.'
            raise ErroBackoffice(mensagem, campos={'entrada': [mensagem]})
        return Response(CatalogoSimulacaoSerializer(simular_parcelas(produto, valor_entrada, opcao=opcao)).data)

    def _simular_livre(self) -> dict:
        """Só cálculo: valida o corpo e simula sobre o produto visível; nada é gravado."""
        produto = self.get_object()
        dados = validar_entrada(CatalogoSimulacaoLivreEntradaSerializer, self.request.data, {'produto': produto})
        return simular_livre(
            produto,
            valor=dados.get('valor'),
            entrada=dados.get('entrada'),
            porcentagem_desconto=dados.get('porcentagem_desconto'),
            parcelamentos=dados['parcelamentos'],
            opcao=dados.get('opcao'),
        )

    @extend_schema(request=CatalogoSimulacaoLivreEntradaSerializer, responses=CatalogoSimulacaoLivreSerializer)
    @action(detail=True, methods=['post'], url_path='simulacao-livre')
    def simulacao_livre(self, request, pk=None):
        return Response(CatalogoSimulacaoLivreSerializer(self._simular_livre()).data)

    @extend_schema(
        request=CatalogoSimulacaoLivreEntradaSerializer,
        parameters=PARAMETROS_PAPEL,
        responses={(200, 'application/pdf'): OpenApiTypes.BINARY},
    )
    @action(
        detail=True, methods=['post'], url_path='simulacao-livre/pdf', renderer_classes=[JSONRenderer, PDFRenderer],
    )
    def simulacao_livre_pdf(self, request, pk=None):
        pagina = tamanho_pagina({'orientacao': 'retrato', **request.query_params.dict()})
        simulacao = self._simular_livre()
        pdf = gerar_pdf_simulacao(simulacao, loja=loja_escolhida(self), tamanho_pagina=pagina)
        produto = simulacao['produto']
        sufixo = re.sub(r'[^0-9A-Za-z_-]', '', str(produto.codigo or '')) or str(produto.pk)
        resposta = HttpResponse(pdf, content_type='application/pdf')
        resposta['Content-Disposition'] = f'inline; filename="simulacao-{sufixo}.pdf"'
        return resposta


@extend_schema(
    tags=TAG,
    parameters=PARAMETROS_LISTA,
    responses={(200, 'application/pdf'): OpenApiTypes.BINARY},
)
class ProdutoRelatorioPDFView(CatalogoAPIView):
    """Mesmo conteúdo e filtros da lista, no PDF da tela Django."""

    permissoes = {'GET': [VER]}
    renderer_classes = [JSONRenderer, PDFRenderer]

    def get(self, request):
        pagina = tamanho_pagina(request.query_params)
        produtos = _lista_filtrada(self)
        marca_id = ler_id(request.query_params, 'marca')
        marca = marcas_visiveis(lojas_para_filtro(self)).filter(pk=marca_id).first() if marca_id else None
        pdf = gerar_pdf_produtos(
            produtos.prefetch_related(PREFETCH_OPCOES_ATIVAS), busca=ler_busca(request.query_params), marca=marca, tamanho_pagina=pagina,
        )
        resposta = HttpResponse(pdf, content_type='application/pdf')
        resposta['Content-Disposition'] = 'inline; filename="produtos.pdf"'
        return resposta

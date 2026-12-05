"""Peças de DRF compartilhadas pelos serializers de produto da API do vendedor e do backoffice."""
from decimal import Decimal

from django.db import transaction
from django.db.models import Prefetch
from rest_framework import serializers

from produtos.models import OpcaoPreco
from produtos.services.opcoes_preco import ErroOpcoesPreco, atualizar_principal, conferir_principal

ZERO = Decimal('0')
CAMPOS_PRECO = ('valor', 'entrada_cliente')

# Opções de preço ativas, em ordem, num atributo próprio (`opcoes_preco_ativas`), sem mexer no
# cache de `opcoes_preco` (usado por `Produto.opcao_principal` e pelo serviço de gravação).
PREFETCH_OPCOES_ATIVAS = Prefetch(
    'opcoes_preco',
    queryset=OpcaoPreco.objects.filter(ativo=True).order_by('ordem', 'pk'),
    to_attr='opcoes_preco_ativas',
)


class PrecoPelaPrincipalMixin:
    """`ModelSerializer` de `Produto` que recebe `valor`/`entrada_cliente` (corpo antigo).

    Esses números passam a ser gravados na opção de preço principal por `atualizar_principal`
    (que mantém o espelho no produto), na mesma transação da gravação do produto. A edição que não
    traz nenhum dos dois não mexe nas opções.
    """

    def validate(self, attrs: dict) -> dict:
        attrs = super().validate(attrs)
        if self.instance is None or any(campo in attrs for campo in CAMPOS_PRECO):
            valor = attrs['valor'] if 'valor' in attrs else getattr(self.instance, 'valor', None)
            entrada = attrs['entrada_cliente'] if 'entrada_cliente' in attrs else getattr(self.instance, 'entrada_cliente', ZERO)
            erros = conferir_principal(self.instance, valor, entrada)
            if erros:
                raise serializers.ValidationError(erros)
        return attrs

    def create(self, validated_data: dict):
        with transaction.atomic():
            produto = super().create(validated_data)
            self._gravar_principal(produto)
        return produto

    def update(self, instance, validated_data: dict):
        mexe_no_preco = any(campo in validated_data for campo in CAMPOS_PRECO)
        with transaction.atomic():
            produto = super().update(instance, validated_data)
            if mexe_no_preco:
                self._gravar_principal(produto)
        return produto

    def _gravar_principal(self, produto) -> None:
        user = getattr(self.context.get('request'), 'user', None)
        if not getattr(user, 'is_authenticated', False):
            user = produto.modificado_por
        try:
            atualizar_principal(produto, produto.valor, produto.entrada_cliente, user=user)
        except ErroOpcoesPreco as erro:
            raise serializers.ValidationError(erro.campos) from erro

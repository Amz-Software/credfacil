"""Serializers do catálogo (campos explícitos; nada dos campos legados de produto)."""
import re
from decimal import Decimal

from django.db import transaction
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from produtos.models import Marca, OpcaoPreco, Parcelamento, Produto, TipoProduto
from produtos.serializers import CAMPOS_PRECO, PrecoPelaPrincipalMixin
from produtos.services.opcoes_preco import ErroOpcoesPreco, salvar_opcoes
from vendas.models import Loja
from vendas.services.opcao_preco import ErroDeCampo, opcao_para_simular

from .servicos import simulacao_do_detalhe

PERMISSAO_ALTERAR_ASSISTENCIA = 'assistencia.view_assistencia'
MAXIMO_PARCELAS = 120
TAMANHO_MAXIMO_MOTIVO = 1000
PADRAO_COR = re.compile(r'^(#[0-9A-Fa-f]{3,8}|[a-z][a-z0-9-]{0,19})$')
ZERO = Decimal('0')
CEM = Decimal('100')
UM_CENTAVO = Decimal('0.01')
MAXIMO_OPCOES_SIMULACAO = 12
MAXIMO_OPCOES_PRECO = 20
MSG_CORPO_AMBIGUO = 'Envie as opções de preço ou valor/entrada mínima, não os dois.'


def _nome_usuario(user) -> str | None:
    if user is None:
        return None
    return user.get_full_name() or user.username


class CatalogoLojaResumoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Loja
        fields = ['id', 'nome']


class CatalogoMarcaResumoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Marca
        fields = ['id', 'nome', 'cor', 'icone']


class CatalogoTipoResumoSerializer(serializers.ModelSerializer):
    class Meta:
        model = TipoProduto
        fields = ['id', 'nome']


class CatalogoMotivoOpcionalSerializer(serializers.Serializer):
    motivo = serializers.CharField(required=False, allow_blank=True, max_length=TAMANHO_MAXIMO_MOTIVO)


# --- simulação --------------------------------------------------------------------------------

class CatalogoOpcaoSimulacaoSerializer(serializers.Serializer):
    qtd_vezes = serializers.IntegerField()
    porcentagem_juros = serializers.DecimalField(max_digits=5, decimal_places=2)
    porcentagem_desconto = serializers.DecimalField(max_digits=5, decimal_places=2)
    valor_financiado = serializers.DecimalField(max_digits=14, decimal_places=2)
    valor_total = serializers.DecimalField(max_digits=14, decimal_places=2)
    valor_parcela = serializers.DecimalField(max_digits=14, decimal_places=2)


class CatalogoSimulacaoSerializer(serializers.Serializer):
    opcao = serializers.IntegerField(allow_null=True, help_text='Opção de preço simulada (id).')
    valor = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)
    entrada = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)
    opcoes = CatalogoOpcaoSimulacaoSerializer(many=True)
    aviso = serializers.CharField(allow_null=True)


class CatalogoSimulacaoEntradaSerializer(serializers.Serializer):
    entrada = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=ZERO, required=False)
    opcao = serializers.IntegerField(required=False, help_text='Opção de preço ativa do produto. Padrão: a principal.')


class CatalogoParcelamentoSimuladoSerializer(serializers.Serializer):
    qtd_vezes = serializers.IntegerField(min_value=1, max_value=MAXIMO_PARCELAS)
    porcentagem_juros = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=ZERO)
    porcentagem_desconto = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=ZERO, max_value=CEM, required=False,
        help_text='Padrão: porcentagem_desconto do topo do corpo (ou 0).',
    )


class CatalogoSimulacaoLivreEntradaSerializer(serializers.Serializer):
    """Corpo da simulação livre (só cálculo, nada é gravado)."""

    # Contexto `produto`: valor e entrada ausentes usam a opção de preço (padrão: a principal).
    opcao = serializers.IntegerField(
        required=False, allow_null=True,
        help_text='Opção de preço ativa do produto; define os padrões de valor e entrada. Padrão: a principal.',
    )
    valor = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=UM_CENTAVO, required=False,
        help_text='Padrão: valor da opção de preço.',
    )
    entrada = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=ZERO, required=False,
        help_text='Padrão: entrada mínima da opção de preço. Abaixo da mínima é aceita, com aviso.',
    )
    porcentagem_desconto = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=ZERO, max_value=CEM, required=False,
        help_text='Desconto padrão das opções sem desconto próprio.',
    )
    parcelamentos = CatalogoParcelamentoSimuladoSerializer(
        many=True, min_length=1, max_length=MAXIMO_OPCOES_SIMULACAO,
    )

    def validate(self, attrs):
        produto = self.context['produto']
        opcao = opcao_do_produto(produto, attrs.get('opcao'))
        attrs['opcao'] = opcao
        valor_padrao, entrada_padrao = (opcao.valor, opcao.entrada_minima) if opcao else (produto.valor, produto.entrada_cliente)
        valor = attrs.get('valor', valor_padrao)
        if not valor:
            raise serializers.ValidationError({'valor': ['Produto sem valor cadastrado: informe o valor.']})
        if attrs.get('entrada', entrada_padrao) > valor:
            raise serializers.ValidationError({'entrada': ['A entrada não pode ser maior que o valor do produto.']})
        return attrs


class CatalogoProdutoSimuladoSerializer(serializers.ModelSerializer):
    marca = CatalogoMarcaResumoSerializer(read_only=True)

    class Meta:
        model = Produto
        fields = ['id', 'codigo', 'nome', 'valor', 'entrada_cliente', 'marca']


class CatalogoSimulacaoLivreSerializer(serializers.Serializer):
    produto = CatalogoProdutoSimuladoSerializer()
    opcao = serializers.IntegerField(allow_null=True, help_text='Opção de preço usada nos padrões (id).')
    valor = serializers.DecimalField(max_digits=12, decimal_places=2)
    entrada = serializers.DecimalField(max_digits=12, decimal_places=2)
    entrada_minima = serializers.DecimalField(max_digits=12, decimal_places=2)
    entrada_abaixo_da_minima = serializers.BooleanField()
    avisos = serializers.ListField(child=serializers.CharField())
    opcoes = CatalogoOpcaoSimulacaoSerializer(many=True)


# --- produtos ---------------------------------------------------------------------------------

def opcao_do_produto(produto: Produto, opcao_id):
    """Opção ativa do produto para simular (ausente: a principal); 400 em `opcao` se não for dele."""
    try:
        return opcao_para_simular(produto, opcao_id)
    except ErroDeCampo as erro:
        raise serializers.ValidationError({'opcao': [erro.mensagem]}) from erro


class CatalogoOpcaoPrecoSerializer(serializers.ModelSerializer):
    """Leitura; `repasse` = valor − entrada mínima (calculado, nunca gravado)."""

    repasse = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = OpcaoPreco
        fields = ['id', 'valor', 'entrada_minima', 'repasse', 'ordem', 'ativo']
        read_only_fields = fields


class CatalogoOpcaoPrecoEntradaSerializer(serializers.Serializer):
    """Linha da lista de opções. Com `id` edita a opção; sem, cria. `repasse` enviado é ignorado.

    As regras (valor > 0, 0 ≤ entrada ≤ valor, sem par repetido, opção do produto) ficam em
    `produtos/services/opcoes_preco.py:salvar_opcoes`.
    """

    id = serializers.IntegerField(required=False, allow_null=True)
    valor = serializers.DecimalField(max_digits=10, decimal_places=2)
    entrada_minima = serializers.DecimalField(max_digits=10, decimal_places=2)


class CatalogoProdutoListaSerializer(serializers.ModelSerializer):
    """`opcoes_preco`: só as ativas, em ordem (a primeira é a principal, espelhada em `valor`)."""

    marca = CatalogoMarcaResumoSerializer(read_only=True)
    tipo = CatalogoTipoResumoSerializer(read_only=True)
    opcoes_preco = serializers.SerializerMethodField()

    class Meta:
        model = Produto
        fields = ['id', 'codigo', 'nome', 'valor', 'entrada_cliente', 'marca', 'tipo', 'is_iphone', 'ativo', 'opcoes_preco']

    def _opcoes(self, obj):
        opcoes = getattr(obj, 'opcoes_preco_ativas', None)
        if opcoes is None:
            opcoes = obj.opcoes_preco.filter(ativo=True).order_by('ordem', 'pk')
        return opcoes

    @extend_schema_field(CatalogoOpcaoPrecoSerializer(many=True))
    def get_opcoes_preco(self, obj) -> list:
        return CatalogoOpcaoPrecoSerializer(self._opcoes(obj), many=True).data


class CatalogoProdutoDetalheSerializer(CatalogoProdutoListaSerializer):
    criado_por = serializers.SerializerMethodField()
    modificado_por = serializers.SerializerMethodField()
    simulacao = serializers.SerializerMethodField()

    class Meta(CatalogoProdutoListaSerializer.Meta):
        fields = CatalogoProdutoListaSerializer.Meta.fields + [
            'criado_em', 'modificado_em', 'criado_por', 'modificado_por', 'simulacao',
        ]

    def get_criado_por(self, obj) -> str | None:
        return _nome_usuario(obj.criado_por)

    def get_modificado_por(self, obj) -> str | None:
        return _nome_usuario(obj.modificado_por)

    def _opcoes(self, obj):
        # Detalhe: as ativas em ordem e depois as inativas (que só existem se alguma análise as usa).
        return obj.opcoes_preco.order_by('-ativo', 'ordem', 'pk')

    @extend_schema_field(CatalogoSimulacaoSerializer)
    def get_simulacao(self, obj) -> dict:
        return CatalogoSimulacaoSerializer(simulacao_do_detalhe(obj)).data


class CatalogoProdutoEntradaSerializer(PrecoPelaPrincipalMixin, serializers.ModelSerializer):
    """Criação/edição. `marca` só entre as marcas visíveis (contexto `marcas`).

    `opcoes_preco`: a lista completa das opções (ver `salvar_opcoes`); erros por linha em
    `opcoes_preco.<i>.<campo>`. Corpo antigo: `valor`/`entrada_cliente` gravam a opção de preço
    principal (ver `PrecoPelaPrincipalMixin`). Os dois juntos são ambíguos (400).
    """

    opcoes_preco = CatalogoOpcaoPrecoEntradaSerializer(many=True, required=False, max_length=MAXIMO_OPCOES_PRECO)

    valor = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=ZERO, allow_null=True, required=False
    )
    entrada_cliente = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=ZERO, required=False)
    tipo = serializers.PrimaryKeyRelatedField(queryset=TipoProduto.objects.all(), allow_null=True, required=False)
    marca = serializers.PrimaryKeyRelatedField(
        queryset=Marca.objects.none(), allow_null=True, required=False,
        error_messages={'does_not_exist': 'Marca não encontrada ou indisponível para a sua loja.'},
    )

    class Meta:
        model = Produto
        fields = ['nome', 'valor', 'entrada_cliente', 'tipo', 'marca', 'is_iphone', 'opcoes_preco']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        marcas = self.context.get('marcas')
        if marcas is not None:
            self.fields['marca'].queryset = marcas

    def validate(self, attrs: dict) -> dict:
        if 'opcoes_preco' in attrs and any(campo in attrs for campo in CAMPOS_PRECO):
            raise serializers.ValidationError({'opcoes_preco': [MSG_CORPO_AMBIGUO]})
        instancia = self.instance
        valor = attrs['valor'] if 'valor' in attrs else getattr(instancia, 'valor', None)
        entrada = attrs.get('entrada_cliente', getattr(instancia, 'entrada_cliente', ZERO))
        if valor is not None and entrada is not None and entrada > valor:
            raise serializers.ValidationError(
                {'entrada_cliente': ['A entrada mínima não pode ser maior que o valor base.']}
            )
        return super().validate(attrs)

    def create(self, validated_data: dict):
        linhas = validated_data.pop('opcoes_preco', None)
        with transaction.atomic():
            produto = super().create(validated_data)
            if linhas is not None:
                self._salvar_opcoes(produto, linhas)
        return produto

    def update(self, instance, validated_data: dict):
        linhas = validated_data.pop('opcoes_preco', None)
        with transaction.atomic():
            produto = super().update(instance, validated_data)
            if linhas is not None:
                self._salvar_opcoes(produto, linhas)
        return produto

    def _salvar_opcoes(self, produto, linhas: list[dict]) -> None:
        user = getattr(self.context.get('request'), 'user', None)
        try:
            salvar_opcoes(produto, [dict(linha) for linha in linhas], user=user)
        except ErroOpcoesPreco as erro:
            raise serializers.ValidationError(erro.campos) from erro


# --- tipos de produto -------------------------------------------------------------------------

class CatalogoTipoProdutoSerializer(serializers.ModelSerializer):
    """Leitura e escrita; `assistencia` só muda com `assistencia.view_assistencia` (como a tela)."""

    class Meta:
        model = TipoProduto
        fields = ['id', 'nome', 'numero_serial', 'assistencia']
        read_only_fields = ['id']

    def validate_assistencia(self, valor: bool) -> bool:
        user = self.context['request'].user
        atual = self.instance.assistencia if self.instance else False
        if valor != atual and not user.has_perm(PERMISSAO_ALTERAR_ASSISTENCIA):
            raise serializers.ValidationError('Você não tem permissão para alterar este campo.')
        return valor


# --- marcas -----------------------------------------------------------------------------------

class CatalogoMarcaSerializer(serializers.ModelSerializer):
    """Leitura. `lojas_permitidas` mostra só as lojas do escopo de quem consulta (prefetch)."""

    icone_nome = serializers.CharField(source='get_icone_display', read_only=True)
    lojas_permitidas = CatalogoLojaResumoSerializer(many=True, read_only=True)
    total_produtos = serializers.IntegerField(read_only=True)
    total_parcelamentos = serializers.IntegerField(read_only=True)

    class Meta:
        model = Marca
        fields = [
            'id', 'nome', 'cor', 'icone', 'icone_nome', 'ativo', 'lojas_permitidas',
            'total_produtos', 'total_parcelamentos',
        ]


class CatalogoMarcaEntradaSerializer(serializers.ModelSerializer):
    """Criação/edição. Situação muda só por ativar/desativar."""

    cor = serializers.CharField(max_length=20, required=False)
    lojas_permitidas = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Loja.objects.all(), required=False,
        error_messages={'does_not_exist': 'Loja não encontrada.'},
    )

    class Meta:
        model = Marca
        fields = ['nome', 'cor', 'icone', 'lojas_permitidas']

    def validate_cor(self, valor: str) -> str:
        valor = valor.strip()
        if not PADRAO_COR.match(valor):
            raise serializers.ValidationError('Use uma cor hexadecimal (ex.: #ff0000) ou um nome de cor.')
        return valor

    def validate_lojas_permitidas(self, lojas: list) -> list:
        escopo = self.context.get('escopo_escrita')
        if escopo is None:
            return lojas
        atuais = set(self.instance.lojas_permitidas.values_list('pk', flat=True)) if self.instance else set()
        fora = sorted(loja.nome for loja in lojas if loja.pk not in escopo and loja.pk not in atuais)
        if fora:
            raise serializers.ValidationError(f'Lojas fora do seu escopo: {", ".join(fora)}.')
        return lojas


class CatalogoIconeMarcaSerializer(serializers.Serializer):
    valor = serializers.CharField()
    rotulo = serializers.CharField()


# --- parcelamentos ----------------------------------------------------------------------------

class CatalogoParcelamentoSerializer(serializers.ModelSerializer):
    marca = CatalogoMarcaResumoSerializer(read_only=True)

    class Meta:
        model = Parcelamento
        fields = ['id', 'marca', 'qtd_vezes', 'porcentagem_juros', 'porcentagem_desconto']


class CatalogoParcelamentoEntradaSerializer(serializers.ModelSerializer):
    """Criação/edição; (marca, qtd_vezes) única, conferida aqui com mensagem clara."""

    marca = serializers.PrimaryKeyRelatedField(
        queryset=Marca.objects.none(), allow_null=True, required=False,
        error_messages={'does_not_exist': 'Marca não encontrada ou indisponível para a sua loja.'},
    )
    qtd_vezes = serializers.IntegerField(min_value=1, max_value=MAXIMO_PARCELAS)
    porcentagem_juros = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=ZERO)
    porcentagem_desconto = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=ZERO, max_value=Decimal('100'), required=False
    )

    class Meta:
        model = Parcelamento
        fields = ['marca', 'qtd_vezes', 'porcentagem_juros', 'porcentagem_desconto']
        validators: list = []  # a unicidade é conferida em `validate`, com mensagem própria

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        marcas = self.context.get('marcas')
        if marcas is not None:
            self.fields['marca'].queryset = marcas

    def validate(self, attrs: dict) -> dict:
        instancia = self.instance
        marca = attrs['marca'] if 'marca' in attrs else getattr(instancia, 'marca', None)
        qtd_vezes = attrs.get('qtd_vezes', getattr(instancia, 'qtd_vezes', None))
        repetidos = Parcelamento.objects.filter(marca=marca, qtd_vezes=qtd_vezes)
        if instancia is not None:
            repetidos = repetidos.exclude(pk=instancia.pk)
        if repetidos.exists():
            nome_marca = marca.nome if marca else 'sem marca'
            mensagem = f'Já existe um parcelamento de {qtd_vezes}x cadastrado para a marca {nome_marca}.'
            raise serializers.ValidationError({'qtd_vezes': [mensagem], 'non_field_errors': [mensagem]})
        return attrs

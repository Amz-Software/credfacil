"""Regras do catálogo usadas pela API: visibilidade por loja e simulação de parcelas.

A visibilidade reaproveita `Loja.produtos_permitidos_qs` (a mesma da tela Django e da
API atual). A simulação pela tabela reaproveita `vendas.services.venda.calcular_valores_venda`
(com o preço e a entrada mínima da opção de preço escolhida; padrão: a principal) e a simulação livre reaproveita `calcular_financiamento` (a mesma conta da geração da
venda), sem duplicar regra.
"""
from decimal import Decimal

from django.db.models import Exists, OuterRef, Q, QuerySet

from produtos.models import Marca, OpcaoPreco, Parcelamento, Produto
from vendas.models import Loja
from vendas.services.erros import ErroDeNegocio
from vendas.services.opcao_preco import analise_simulada
from vendas.services.preco import preco_da_analise
from vendas.services.venda import calcular_financiamento, calcular_valores_venda

PERMISSAO_VER_TODOS_PRODUTOS = 'produtos.view_all_produtos'
CENTAVOS = Decimal('0.01')
ZERO = Decimal('0')


def marcas_visiveis(lojas: QuerySet | None) -> QuerySet:
    """Marcas sem lojas permitidas (visíveis para todas) ou liberadas para alguma das `lojas`.

    `lojas=None`: sem restrição (acesso global sem loja escolhida).
    """
    marcas = Marca.objects.all()
    if lojas is None:
        return marcas
    vinculos = Marca.lojas_permitidas.through.objects.filter(marca_id=OuterRef('pk'))
    liberada = vinculos.filter(loja_id__in=lojas.values('pk'))
    return marcas.filter(~Exists(vinculos) | Exists(liberada))


def produtos_visiveis(user, lojas: QuerySet | None, loja_escolhida: Loja | None = None) -> QuerySet:
    """Produtos que o usuário pode ver (regra da tela de produtos).

    - `view_all_produtos`: todos, ativos e inativos; com uma loja escolhida no seletor (`loja_escolhida`),
      só os que essa loja pode vender (mesma regra da loja, mantendo os inativos);
    - demais: só os ativos permitidos para alguma das lojas (`Loja.produtos_permitidos_qs`:
      iPhone, produtos bloqueados e lojas permitidas da marca);
    - sem loja nenhuma: ativos cuja marca não restringe lojas (como a API atual).
    """
    if user.has_perm(PERMISSAO_VER_TODOS_PRODUTOS):
        if loja_escolhida is None:
            return Produto.objects.all()
        return Produto.objects.filter(pk__in=loja_escolhida.produtos_permitidos_qs(somente_ativos=False).values('pk'))
    lojas_consulta = list(Loja.objects.all() if lojas is None else lojas)
    if not lojas_consulta:
        return Produto.objects.filter(ativo=True).filter(
            Q(marca__isnull=True) | Q(marca__lojas_permitidas__isnull=True)
        ).distinct()
    ids: set[int] = set()
    for loja in lojas_consulta:
        ids.update(loja.produtos_permitidos_qs().values_list('pk', flat=True))
    return Produto.objects.filter(pk__in=ids)


def _opcao(parcelamento: Parcelamento, produto: Produto, opcao: OpcaoPreco | None, entrada: Decimal | None) -> dict:
    analise = analise_simulada(produto, opcao, numero_parcelas=parcelamento.qtd_vezes, entrada=entrada)
    valores = calcular_valores_venda(analise)
    valor, _ = preco_da_analise(analise)
    return {
        'qtd_vezes': valores.parcelas,
        'porcentagem_juros': parcelamento.porcentagem_juros,
        'porcentagem_desconto': valores.porcentagem_desconto,
        'valor_financiado': (valor - valores.entrada).quantize(CENTAVOS),
        'valor_total': valores.valor_credfacil.quantize(CENTAVOS),
        'valor_parcela': (valores.valor_credfacil / valores.parcelas).quantize(CENTAVOS),
    }


def _preco_da_opcao(produto: Produto, opcao: OpcaoPreco | None) -> tuple[Decimal | None, Decimal]:
    """(valor, entrada mínima) da opção; sem opção, o cadastro do produto."""
    if opcao is not None:
        return opcao.valor, opcao.entrada_minima
    return produto.valor, produto.entrada_cliente or ZERO


def simular_parcelas(produto: Produto, entrada: Decimal | None = None, opcao: OpcaoPreco | None = None) -> dict:
    """Opções de parcelamento do produto (tabela `Parcelamento` da marca) para uma opção de preço.

    `opcao=None` usa a principal; `entrada=None` usa a entrada mínima da opção. Levanta
    `ErroDeNegocio` se não houver preço ou se a entrada estiver fora de [mínima, preço].
    `opcao` deve ser do produto (ver `vendas.services.opcao_preco.opcao_para_simular`).
    """
    if opcao is None:
        opcao = produto.opcao_principal
    valor, entrada_minima = _preco_da_opcao(produto, opcao)
    if not valor:
        raise ErroDeNegocio('Produto sem valor base cadastrado.')
    parcelamentos = Parcelamento.objects.filter(marca=produto.marca, qtd_vezes__gt=0).order_by('qtd_vezes')
    opcoes = [_opcao(parcelamento, produto, opcao, entrada) for parcelamento in parcelamentos]
    aviso = None
    if not opcoes:
        marca = produto.marca.nome if produto.marca else 'sem marca'
        aviso = f"Nenhum parcelamento cadastrado para a marca '{marca}': o produto não pode ser financiado."
    return {
        'opcao': opcao.pk if opcao else None,
        'valor': valor,
        'entrada': entrada_minima if entrada is None else entrada,
        'opcoes': opcoes,
        'aviso': aviso,
    }


def simulacao_do_detalhe(produto: Produto, opcao: OpcaoPreco | None = None) -> dict:
    """Simulação com a entrada mínima da opção (padrão: a principal); problemas de cadastro
    viram `aviso` (não erro)."""
    try:
        return simular_parcelas(produto, opcao=opcao)
    except ErroDeNegocio as erro:
        opcao = opcao or produto.opcao_principal
        valor, entrada_minima = _preco_da_opcao(produto, opcao)
        return {
            'opcao': opcao.pk if opcao else None,
            'valor': valor, 'entrada': entrada_minima, 'opcoes': [], 'aviso': erro.mensagem,
        }


def _reais(valor: Decimal) -> str:
    """R$ no formato brasileiro (1.234,56), para os textos de aviso."""
    texto = f'{valor.quantize(CENTAVOS):,.2f}'
    return 'R$ ' + texto.replace(',', '_').replace('.', ',').replace('_', '.')


def _avisos_da_simulacao_livre(valor: Decimal, entrada: Decimal, entrada_minima: Decimal) -> list[str]:
    avisos = []
    if entrada < entrada_minima:
        avisos.append(
            f'Entrada de {_reais(entrada)} abaixo da mínima do produto ({_reais(entrada_minima)}): '
            'a venda não aceita esse valor.'
        )
    if entrada == valor:
        avisos.append('A entrada cobre o valor todo: não há valor a financiar.')
    return avisos


def simular_livre(
    produto: Produto,
    *,
    valor: Decimal | None,
    entrada: Decimal | None,
    porcentagem_desconto: Decimal | None,
    parcelamentos: list[dict],
    opcao: OpcaoPreco | None = None,
) -> dict:
    """Simulação com valor, entrada, juros, parcelas e desconto informados; nada é gravado.

    Não consulta a tabela `Parcelamento` nem recusa entrada abaixo da mínima (vira aviso).
    `valor`/`entrada` ausentes usam o cadastro; `porcentagem_desconto` é o padrão das opções
    sem desconto próprio. As opções saem na ordem recebida. A entrada da API é validada no
    serializer; aqui só se garante que a conta é possível. `opcao` (padrão: a principal) dá os
    padrões de valor e entrada e a entrada mínima do aviso.
    """
    if opcao is None:
        opcao = produto.opcao_principal
    valor_opcao, entrada_minima = _preco_da_opcao(produto, opcao)
    valor = valor_opcao if valor is None else valor
    entrada = entrada_minima if entrada is None else entrada
    if not valor or valor <= ZERO:
        raise ErroDeNegocio('Informe o valor do produto para simular.')
    if entrada < ZERO or entrada > valor:
        raise ErroDeNegocio('A entrada precisa estar entre zero e o valor do produto.')
    desconto_padrao = porcentagem_desconto if porcentagem_desconto is not None else ZERO
    opcoes = []
    for item in parcelamentos:
        qtd_vezes = int(item['qtd_vezes'])
        if qtd_vezes < 1:
            raise ErroDeNegocio('A quantidade de parcelas precisa ser maior que zero.')
        juros = item['porcentagem_juros']
        desconto = item.get('porcentagem_desconto')
        financiado, total = calcular_financiamento(valor, entrada, juros)
        opcoes.append({
            'qtd_vezes': qtd_vezes,
            'porcentagem_juros': juros,
            'porcentagem_desconto': desconto_padrao if desconto is None else desconto,
            'valor_financiado': financiado.quantize(CENTAVOS),
            'valor_total': total.quantize(CENTAVOS),
            'valor_parcela': (total / qtd_vezes).quantize(CENTAVOS),
        })
    return {
        'produto': produto,
        'opcao': opcao.pk if opcao else None,
        'valor_opcao': valor_opcao,
        'valor': valor,
        'entrada': entrada,
        'entrada_minima': entrada_minima,
        'entrada_abaixo_da_minima': entrada < entrada_minima,
        'avisos': _avisos_da_simulacao_livre(valor, entrada, entrada_minima),
        'opcoes': opcoes,
    }


def mesclar_lojas(atuais: set[int], enviadas: set[int], escopo: set[int] | None) -> set[int]:
    """Lojas finais de um vínculo M2M editado por quem só enxerga `escopo`.

    As enviadas precisam estar no escopo (`escopo=None` = todas); as atuais fora do
    escopo são preservadas, pois quem edita não as vê nem pode removê-las.
    """
    if escopo is None:
        return set(enviadas)
    return set(enviadas) | (set(atuais) - escopo)

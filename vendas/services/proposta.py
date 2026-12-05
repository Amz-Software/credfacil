"""Proposta comercial: valores de um produto para uma entrada e um número de parcelas.

Só cálculo, nada é gravado. A conta e as regras são as da geração da venda
(`calcular_valores_venda`): tabela `Parcelamento` da marca, preço e entrada mínima da opção
de preço escolhida (padrão: a principal).
"""
from dataclasses import dataclass
from decimal import Decimal

from produtos.models import OpcaoPreco, Produto

from .erros import ErroDeNegocio
from .opcao_preco import analise_simulada, validar_entrada_da_opcao
from .preco import preco_da_analise
from .venda import calcular_valores_venda

CENTAVOS = Decimal('0.01')
ZERO = Decimal('0')


@dataclass(frozen=True)
class PropostaComercial:
    produto: Produto
    preco: Decimal
    entrada: Decimal
    total_financiado: Decimal
    numero_parcelas: int
    valor_parcela: Decimal


def calcular_proposta(
    produto: Produto, *, opcao: OpcaoPreco | None = None, entrada: Decimal | None, numero_parcelas: int,
) -> PropostaComercial:
    """Valores da proposta com a opção de preço (`opcao=None`: a principal; produto sem opção usa o
    cadastro, como antes); `entrada=None` usa a entrada mínima da opção.

    Levanta `ErroDeNegocio` se o produto não tiver valor ou marca, se a entrada estiver
    fora de [entrada mínima, preço] ou se não houver `Parcelamento` para a marca e as parcelas.
    `opcao` deve ser do produto (ver `opcao_para_simular`).
    """
    if opcao is None:
        opcao = produto.opcao_principal
    analise = analise_simulada(produto, opcao, numero_parcelas=numero_parcelas, entrada=entrada)
    preco, entrada_minima = preco_da_analise(analise)
    if not preco or preco <= ZERO:
        raise ErroDeNegocio('Produto sem valor base cadastrado.')
    if not produto.marca_id:
        raise ErroDeNegocio('Produto sem marca vinculada: não há parcelamento para ele.')
    if entrada is not None and (entrada < ZERO or entrada > preco):
        raise ErroDeNegocio('A entrada precisa estar entre zero e o preço de venda do produto.')
    validar_entrada_da_opcao(entrada, preco, entrada_minima)

    valores = calcular_valores_venda(analise)
    return PropostaComercial(
        produto=produto,
        preco=preco.quantize(CENTAVOS),
        entrada=valores.entrada.quantize(CENTAVOS),
        total_financiado=valores.valor_credfacil.quantize(CENTAVOS),
        numero_parcelas=valores.parcelas,
        valor_parcela=(valores.valor_credfacil / valores.parcelas).quantize(CENTAVOS),
    )

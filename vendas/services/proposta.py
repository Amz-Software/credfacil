"""Proposta comercial: valores de um produto para uma entrada e um número de parcelas.

Só cálculo, nada é gravado. A conta e as regras são as da geração da venda
(`calcular_valores_venda`): tabela `Parcelamento` da marca e entrada mínima do produto.
"""
from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace

from produtos.models import Produto

from .erros import ErroDeNegocio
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


def calcular_proposta(produto: Produto, *, entrada: Decimal | None, numero_parcelas: int) -> PropostaComercial:
    """Valores da proposta; `entrada=None` usa a entrada mínima do produto.

    Levanta `ErroDeNegocio` se o produto não tiver valor ou marca, se a entrada estiver
    fora de [entrada mínima, preço] ou se não houver `Parcelamento` para a marca e as parcelas.
    """
    if not produto.valor or produto.valor <= ZERO:
        raise ErroDeNegocio('Produto sem valor base cadastrado.')
    if not produto.marca_id:
        raise ErroDeNegocio('Produto sem marca vinculada: não há parcelamento para ele.')
    if entrada is not None and (entrada < ZERO or entrada > produto.valor):
        raise ErroDeNegocio('A entrada precisa estar entre zero e o preço de venda do produto.')

    analise = SimpleNamespace(produto=produto, numero_parcelas=numero_parcelas, entrada_informada=entrada)
    valores = calcular_valores_venda(analise)
    return PropostaComercial(
        produto=produto,
        preco=produto.valor.quantize(CENTAVOS),
        entrada=valores.entrada.quantize(CENTAVOS),
        total_financiado=valores.valor_credfacil.quantize(CENTAVOS),
        numero_parcelas=valores.parcelas,
        valor_parcela=(valores.valor_credfacil / valores.parcelas).quantize(CENTAVOS),
    )

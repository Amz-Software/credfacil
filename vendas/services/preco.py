"""Preço e entrada mínima de uma análise de crédito: leitura única.

A análise guarda a opção escolhida e os valores dela congelados (`valor_produto`,
`entrada_minima`); editar o catálogo depois não muda o que foi combinado com o cliente.
Análise anterior às opções de preço (sem congelados) usa o produto, como antes.
"""
from decimal import Decimal

ZERO = Decimal('0')


def preco_da_analise(analise) -> tuple[Decimal | None, Decimal]:
    """(preço do produto, entrada mínima) da análise. O preço pode ser None (produto sem valor)."""
    if analise.valor_produto is not None:
        entrada = analise.entrada_minima
        return analise.valor_produto, ZERO if entrada is None else entrada
    produto = analise.produto
    entrada = produto.entrada_cliente
    return produto.valor, ZERO if entrada is None else entrada

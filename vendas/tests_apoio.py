"""Apoio comum aos testes de vendas (sem testes próprios)."""
from vendas.services.parcelas import calcular_data_primeira_parcela

DIAS_DE_PAGAMENTO = ('10', '20', '1')


def dia_de_pagamento_valido() -> str:
    """Dia de pagamento (1, 10 ou 20) com vencimento em até 30 dias a partir de hoje.

    Um dia fixo quebra os testes justamente no próprio dia em meses de 31 dias
    (ex.: dia 10 em 10/12 só vence em 10/01, a 31 dias) e a geração da venda é recusada.
    """
    return next(dia for dia in DIAS_DE_PAGAMENTO if calcular_data_primeira_parcela(dia) is not None)

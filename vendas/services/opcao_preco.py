"""Opção de preço escolhida na solicitação de crédito: regra única da API do vendedor e do backoffice.

- `resolver_opcao_da_analise`: qual opção vale para a análise (enviada, mantida ou a principal).
- `congelar_opcao`: copia na análise a opção e os valores dela (preço e entrada mínima).
- `validar_entrada_da_opcao`: trava da entrada em [entrada mínima, preço].
- `analise_simulada`: análise "de mentira" para simular a venda de uma opção sem gravar nada
  (proposta PDF e simulações do catálogo), lida por `preco_da_analise` como uma análise real.

Leitura do preço de uma análise: `vendas/services/preco.py:preco_da_analise`.
"""
from decimal import Decimal
from types import SimpleNamespace

from produtos.models import OpcaoPreco, Produto

from .erros import ErroDeNegocio

CENTAVOS = Decimal('0.01')

MSG_OPCAO_INVALIDA = 'Opção de preço inválida para este produto.'
MSG_PRODUTO_SEM_OPCAO = 'Produto sem preço cadastrado: não pode ser vendido.'


class ErroDeCampo(ErroDeNegocio):
    """`ErroDeNegocio` ligado a um campo do corpo (`opcao_preco`, `produto`, `entrada_informada`)."""

    def __init__(self, campo: str, mensagem: str):
        super().__init__(mensagem)
        self.campo = campo


def formatar_reais(valor: Decimal) -> str:
    """R$ no formato brasileiro (1.234,56)."""
    texto = f'{Decimal(valor).quantize(CENTAVOS):,.2f}'
    return 'R$ ' + texto.replace(',', '_').replace('.', ',').replace('_', '.')


def _id(valor) -> int | None:
    if valor in (None, ''):
        return None
    if isinstance(valor, OpcaoPreco):
        return valor.pk
    try:
        return int(valor)
    except (TypeError, ValueError):
        raise ErroDeCampo('opcao_preco', MSG_OPCAO_INVALIDA) from None


def resolver_opcao_da_analise(produto: Produto, opcao_id, analise_atual=None) -> OpcaoPreco | None:
    """Opção que vale para a análise com `produto`.

    - `opcao_id` informado: precisa ser opção ativa do produto; a opção já gravada na análise é
      aceita mesmo inativa se não mudou (mesmo produto, mesma opção).
    - ausente, com o produto da análise inalterado: mantém a opção gravada (None numa análise
      anterior às opções, que continua lendo o produto).
    - ausente, com produto novo ou alterado: a opção principal.

    Levanta `ErroDeCampo` em `opcao_preco` (opção inválida) ou `produto` (sem opção ativa).
    """
    opcao_id = _id(opcao_id)
    mesmo_produto = analise_atual is not None and analise_atual.produto_id == produto.pk
    if opcao_id is None:
        if mesmo_produto:
            return analise_atual.opcao_preco
        principal = produto.opcao_principal
        if principal is None:
            raise ErroDeCampo('produto', MSG_PRODUTO_SEM_OPCAO)
        return principal

    if mesmo_produto and analise_atual.opcao_preco_id == opcao_id:
        return analise_atual.opcao_preco
    opcao = OpcaoPreco.objects.filter(pk=opcao_id, produto=produto, ativo=True).first()
    if opcao is None:
        raise ErroDeCampo('opcao_preco', MSG_OPCAO_INVALIDA)
    return opcao


def congelar_opcao(analise, opcao: OpcaoPreco | None) -> None:
    """Grava na análise (sem salvar) a opção e o preço/entrada mínima dela.

    A opção gravada igual à atual não recongela: os valores combinados não mudam se o catálogo
    tiver editado a opção depois.
    """
    if opcao is None:
        return
    if analise.opcao_preco_id == opcao.pk and analise.valor_produto is not None:
        return
    analise.opcao_preco = opcao
    analise.valor_produto = opcao.valor
    analise.entrada_minima = opcao.entrada_minima


def validar_entrada_da_opcao(entrada: Decimal | None, valor: Decimal | None, entrada_minima: Decimal) -> None:
    """Entrada informada entre a mínima e o preço da opção (None = usa a mínima, sempre válida)."""
    if entrada is None:
        return
    if entrada < entrada_minima:
        raise ErroDeCampo(
            'entrada_informada',
            f'A entrada não pode ser menor que a entrada mínima de {formatar_reais(entrada_minima)}.',
        )
    if valor is not None and entrada > valor:
        raise ErroDeCampo(
            'entrada_informada',
            f'A entrada não pode ser maior que o preço do produto ({formatar_reais(valor)}).',
        )


def opcao_para_simular(produto: Produto, opcao_id) -> OpcaoPreco | None:
    """Opção ativa do produto para simulação/proposta (ausente: a principal, ou None sem opção).

    Levanta `ErroDeCampo('opcao_preco')` se a opção não for ativa e do produto.
    """
    opcao_id = _id(opcao_id)
    if opcao_id is None:
        return produto.opcao_principal
    opcao = OpcaoPreco.objects.filter(pk=opcao_id, produto=produto, ativo=True).first()
    if opcao is None:
        raise ErroDeCampo('opcao_preco', MSG_OPCAO_INVALIDA)
    return opcao


def analise_simulada(produto: Produto, opcao: OpcaoPreco | None, *, numero_parcelas, entrada=None, comodato=False):
    """Análise sem gravar, para `calcular_valores_venda` (preço e mínima da opção).

    Sem opção, os congelados ficam None e `preco_da_analise` lê o produto (como antes).
    """
    return SimpleNamespace(
        produto=produto,
        numero_parcelas=numero_parcelas,
        entrada_informada=entrada,
        comodato=comodato,
        opcao_preco=opcao,
        valor_produto=opcao.valor if opcao else None,
        entrada_minima=opcao.entrada_minima if opcao else None,
    )

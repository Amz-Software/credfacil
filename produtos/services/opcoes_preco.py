"""Opções de preço do produto: única porta de gravação das opções e do espelho legado.

`Produto.valor` e `Produto.entrada_cliente` refletem a opção principal (primeira ativa por
`ordem`, `pk`) depois de qualquer gravação feita aqui. Nenhum outro código grava `OpcaoPreco`.

- `salvar_opcoes`: grava a lista completa vinda do cadastro (backoffice).
- `atualizar_principal`: para os escritores antigos, que só conhecem `valor`/`entrada_cliente`.
- `conferir_principal`: a validação de `atualizar_principal`, para os escritores mostrarem o erro
  no formulário/serializer antes de gravar.
"""
from decimal import Decimal

from django.db import transaction

from produtos.models import OpcaoPreco, Produto
from vendas.services import ErroDeNegocio

ZERO = Decimal('0')

MSG_VALOR = 'O valor de venda deve ser maior que zero.'
MSG_ENTRADA_NEGATIVA = 'A entrada mínima não pode ser negativa.'
MSG_ENTRADA_MAIOR = 'A entrada mínima não pode ser maior que o valor de venda.'
MSG_REPETIDA = 'Já existe outra opção de preço ativa com esse valor e essa entrada mínima.'
MSG_ID = 'Opção de preço não encontrada neste produto.'


class ErroOpcoesPreco(ErroDeNegocio):
    """Dados inválidos; `campos` = {nome do campo: [mensagens]}.

    Em `salvar_opcoes` os nomes são `opcoes_preco.<i>.<campo>` (i a partir de 0, posição na lista);
    em `atualizar_principal`, `valor` e `entrada_cliente` (os campos do produto).
    """

    def __init__(self, campos: dict[str, list[str]]):
        super().__init__('Confira as opções de preço do produto.')
        self.campos = campos


def _erros_da_linha(valor, entrada) -> dict[str, str]:
    erros = {}
    if valor is None or valor <= ZERO:
        erros['valor'] = MSG_VALOR
    if entrada is None or entrada < ZERO:
        erros['entrada_minima'] = MSG_ENTRADA_NEGATIVA
    elif 'valor' not in erros and entrada > valor:
        erros['entrada_minima'] = MSG_ENTRADA_MAIOR
    return erros


def _travar(produto: Produto) -> None:
    """Serializa gravações concorrentes de opções do mesmo produto (lock na linha do produto)."""
    Produto.objects.select_for_update().filter(pk=produto.pk).values_list('pk', flat=True).first()


def _ativas(produto: Produto):
    return OpcaoPreco.objects.filter(produto=produto, ativo=True).order_by('ordem', 'pk')


def _gravar(opcao: OpcaoPreco, user, **campos) -> None:
    alterados = {nome: valor for nome, valor in campos.items() if getattr(opcao, nome) != valor}
    if opcao.pk and not alterados:
        return
    for nome, valor in alterados.items():
        setattr(opcao, nome, valor)
    opcao.save(user=user)


def _remover(opcao: OpcaoPreco, user) -> None:
    """Opção usada por alguma análise fica inativa (o FK é PROTECT); nunca usada é apagada."""
    if opcao.analises_credito.exists():
        _gravar(opcao, user, ativo=False)
    else:
        opcao.delete()


def _espelhar(produto: Produto, user) -> None:
    """Copia a opção principal para `Produto.valor`/`entrada_cliente` (sem opção: sem valor)."""
    getattr(produto, '_prefetched_objects_cache', {}).pop('opcoes_preco', None)
    principal = _ativas(produto).first()
    valor = principal.valor if principal else None
    entrada = principal.entrada_minima if principal else ZERO
    if produto.valor == valor and produto.entrada_cliente == entrada:
        return
    produto.valor = valor
    produto.entrada_cliente = entrada
    produto.save(user=user, update_fields=['valor', 'entrada_cliente', 'modificado_em', 'modificado_por'])


@transaction.atomic
def salvar_opcoes(produto: Produto, linhas: list[dict], user=None) -> list[OpcaoPreco]:
    """Grava a lista completa de opções do produto, na ordem recebida (posição = ordem).

    Cada linha: `{'id'?: int, 'valor': Decimal, 'entrada_minima': Decimal}`. Com `id` edita (e
    reativa) a opção; sem `id` cria. Opção do produto ausente da lista é desativada se alguma análise
    a referencia, apagada se não. Lista vazia deixa o produto sem opção (fora da venda).
    Levanta `ErroOpcoesPreco` (nada é gravado) com os erros por linha.
    """
    _travar(produto)
    existentes = {opcao.pk: opcao for opcao in OpcaoPreco.objects.filter(produto=produto)}

    campos: dict[str, list[str]] = {}
    pares_vistos: dict[tuple, int] = {}
    ids_vistos: set[int] = set()
    for i, linha in enumerate(linhas):
        valor, entrada, opcao_id = linha.get('valor'), linha.get('entrada_minima'), linha.get('id')
        erros = _erros_da_linha(valor, entrada)
        if opcao_id is not None and (opcao_id not in existentes or opcao_id in ids_vistos):
            erros['id'] = MSG_ID
        if opcao_id is not None:
            ids_vistos.add(opcao_id)
        if not erros:
            if (valor, entrada) in pares_vistos:
                erros['valor'] = f'{MSG_REPETIDA} (igual à linha {pares_vistos[(valor, entrada)] + 1})'
            else:
                pares_vistos[(valor, entrada)] = i
        for campo, mensagem in erros.items():
            campos[f'opcoes_preco.{i}.{campo}'] = [mensagem]
    if campos:
        raise ErroOpcoesPreco(campos)

    gravadas = []
    for ordem, linha in enumerate(linhas, start=1):
        opcao = existentes.pop(linha['id'], None) if linha.get('id') is not None else None
        if opcao is None:
            opcao = OpcaoPreco(produto=produto, loja_id=produto.loja_id)
        _gravar(opcao, user, valor=linha['valor'], entrada_minima=linha['entrada_minima'], ordem=ordem, ativo=True)
        gravadas.append(opcao)
    for opcao in existentes.values():
        _remover(opcao, user)

    _espelhar(produto, user)
    return gravadas


def conferir_principal(produto: Produto | None, valor, entrada) -> dict[str, list[str]]:
    """Erros de `atualizar_principal` para os campos do produto (`valor`, `entrada_cliente`).

    `valor` vazio ou zero não é erro: significa tirar a opção principal (produto "sem valor").
    """
    if valor is None or valor <= ZERO:
        return {}
    entrada = ZERO if entrada is None else entrada
    if entrada < ZERO:
        return {'entrada_cliente': [MSG_ENTRADA_NEGATIVA]}
    if entrada > valor:
        return {'entrada_cliente': [MSG_ENTRADA_MAIOR]}
    if produto is not None and produto.pk:
        outras = _ativas(produto)
        principal = outras.first()
        if principal:
            outras = outras.exclude(pk=principal.pk)
        if outras.filter(valor=valor, entrada_minima=entrada).exists():
            return {'valor': [MSG_REPETIDA]}
    return {}


@transaction.atomic
def atualizar_principal(produto: Produto, valor, entrada, user=None) -> OpcaoPreco | None:
    """Escritor antigo (`valor`/`entrada_cliente`): grava esses números na opção principal.

    Cria a principal se o produto não tiver opção ativa. `valor` vazio ou zero tira a principal
    (desativa se usada, apaga se não); a próxima ativa, se houver, vira a principal. As outras
    opções não mudam. Devolve a principal depois da gravação. Levanta `ErroOpcoesPreco`.
    """
    _travar(produto)
    erros = conferir_principal(produto, valor, entrada)
    if erros:
        raise ErroOpcoesPreco(erros)
    principal = _ativas(produto).first()
    if valor is None or valor <= ZERO:
        if principal:
            _remover(principal, user)
    else:
        entrada = ZERO if entrada is None else entrada
        if principal is None:
            principal = OpcaoPreco(produto=produto, loja_id=produto.loja_id, ordem=1)
        _gravar(principal, user, valor=valor, entrada_minima=entrada)
    _espelhar(produto, user)
    return _ativas(produto).first()

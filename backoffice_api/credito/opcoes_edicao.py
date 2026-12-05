"""Opções dos selects do formulário de edição da solicitação (produto, parcelas, vencimento, autenticador).

Lidas dos próprios forms de `vendas/forms.py` (os mesmos usados no PATCH), então a
SPA mostra exatamente o que o servidor aceita: produtos permitidos para a loja da
solicitação (mais o atual) com as opções de preço de cada um (ativas e a gravada na
análise), parcelamentos cadastrados por marca e os números
autenticadores ativos da loja (só para ANALISTA/ADMINISTRADOR).
"""
from decimal import Decimal

from produtos.models import Parcelamento
from vendas.models import Cliente

from .edicao import _montar

CENTAVOS = Decimal('0.01')


def _dinheiro(valor) -> str | None:
    if valor is None:
        return None
    return str(Decimal(valor).quantize(CENTAVOS))


def _opcoes_preco(produto, opcao_gravada_id: int | None) -> list[dict]:
    """Opções ativas em ordem, mais a gravada na análise (mesmo inativa, que continua aceita)."""
    opcoes = [opcao for opcao in produto.opcoes_preco.all() if opcao.ativo or opcao.pk == opcao_gravada_id]
    opcoes.sort(key=lambda opcao: (not opcao.ativo, opcao.ordem, opcao.pk))
    return [
        {
            'id': opcao.pk,
            'valor': _dinheiro(opcao.valor),
            'entrada_minima': _dinheiro(opcao.entrada_minima),
            'ordem': opcao.ordem,
            'ativo': opcao.ativo,
        }
        for opcao in opcoes
    ]


def _produtos(campo, opcao_gravada_id: int | None = None) -> list[dict]:
    produtos = campo.queryset.select_related('marca').prefetch_related('opcoes_preco').order_by('nome')
    return [
        {
            'id': produto.pk,
            'nome': campo.label_from_instance(produto),
            'marca_id': produto.marca_id,
            'is_iphone': produto.is_iphone,
            'valor': _dinheiro(produto.valor),
            'entrada_cliente': _dinheiro(produto.entrada_cliente),
            'opcoes_preco': _opcoes_preco(produto, opcao_gravada_id),
        }
        for produto in produtos
    ]


def _parcelas_por_marca(marcas: set[int]) -> dict[str, list[int]]:
    por_marca: dict[str, list[int]] = {str(marca): [] for marca in marcas}
    linhas = Parcelamento.objects.filter(marca_id__in=marcas).order_by('qtd_vezes').values_list('marca_id', 'qtd_vezes')
    for marca, qtd in linhas:
        por_marca[str(marca)].append(qtd)
    return por_marca


def _autenticadores(form) -> list[dict] | None:
    campo = form.fields.get('numero_autenticador')
    if campo is None:
        return None
    return [
        {'id': numero.pk, 'numero': numero.numero, 'descricao': numero.descricao}
        for numero in campo.queryset.order_by('numero')
    ]


def opcoes_de_edicao(cliente: Cliente, user) -> dict:
    return opcoes_do_formulario(_montar(cliente, user).analise)


def opcoes_de_criacao(user) -> dict:
    """Opções da nova solicitação: produtos da loja da CredFácil (IPIXX), que vê todos os ativos."""
    from .criacao import formulario_de_analise, loja_da_credfacil

    return opcoes_do_formulario(formulario_de_analise(user, loja_da_credfacil()))


def opcoes_do_formulario(form) -> dict:
    produtos = _produtos(form.fields['produto'], getattr(form.instance, 'opcao_preco_id', None))
    marcas = {produto['marca_id'] for produto in produtos if produto['marca_id']}
    return {
        'produtos': produtos,
        'parcelas_por_marca': _parcelas_por_marca(marcas),
        'data_pagamento': [
            {'codigo': codigo, 'rotulo': rotulo}
            for codigo, rotulo in form.fields['data_pagamento'].choices
            if codigo
        ],
        'numeros_autenticadores': _autenticadores(form),
    }

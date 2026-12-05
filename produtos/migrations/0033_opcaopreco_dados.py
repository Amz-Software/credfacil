"""Cada produto com `valor` > 0 ganha uma opção de preço (valor, entrada_cliente), ordem 1, ativa.

Produto sem valor fica sem opção (já não gerava venda). Produto com `entrada_cliente` maior que o
`valor` ganha a opção com a entrada limitada ao valor (a constraint não aceita mais) e é listado na
saída da migração para conferência. Produtos duplicados não são mesclados. A volta apaga as opções.
"""
from decimal import Decimal

from django.db import migrations

LOTE = 500
ZERO = Decimal('0')


def opcoes_para_produtos(Produto, OpcaoPreco) -> tuple[list, list]:
    """Monta as opções (sem gravar) e a lista de produtos com entrada acima do valor."""
    opcoes, inconsistentes = [], []
    produtos = (
        Produto.objects.filter(valor__gt=0)
        .exclude(opcoes_preco__isnull=False)
        .order_by('pk')
        .values_list('pk', 'codigo', 'valor', 'entrada_cliente', 'loja_id')
    )
    for pk, codigo, valor, entrada, loja_id in produtos.iterator(chunk_size=LOTE):
        entrada = max(entrada or ZERO, ZERO)
        if entrada > valor:
            inconsistentes.append((pk, codigo, valor, entrada))
            entrada = valor
        opcoes.append(
            OpcaoPreco(produto_id=pk, valor=valor, entrada_minima=entrada, ordem=1, ativo=True, loja_id=loja_id)
        )
    return opcoes, inconsistentes


def criar_opcoes(apps, schema_editor):
    Produto = apps.get_model('produtos', 'Produto')
    OpcaoPreco = apps.get_model('produtos', 'OpcaoPreco')
    opcoes, inconsistentes = opcoes_para_produtos(Produto, OpcaoPreco)
    OpcaoPreco.objects.bulk_create(opcoes, batch_size=LOTE)
    for pk, codigo, valor, entrada in inconsistentes:
        print(
            f'\n  [opcoes_preco] produto {pk} (código {codigo}): entrada_cliente {entrada} > valor {valor}; '
            f'opção criada com entrada mínima {valor}.'
        )


def apagar_opcoes(apps, schema_editor):
    apps.get_model('produtos', 'OpcaoPreco').objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('produtos', '0032_opcaopreco'),
    ]

    operations = [
        migrations.RunPython(criar_opcoes, apagar_opcoes),
    ]

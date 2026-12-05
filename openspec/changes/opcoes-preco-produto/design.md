# Desenho técnico: opções de preço por produto

## 1. Contexto (o que existe hoje, lido no código)

**Modelo**
- `produtos/models.py:Produto`: `valor` (Decimal 10,2, nulo, "Valor Base") e `entrada_cliente`
  (Decimal 10,2, default 0, "Entrada Mínima"). Sem histórico (`simple_history`) no app `produtos`.
- `vendas/models.py:AnaliseCreditoCliente`: `produto` (FK), `numero_parcelas` (texto), `entrada_informada`
  (nula), `comodato`, `HistoricalRecords`. **Nenhum preço é gravado na análise**: o preço vem de
  `produto.valor` na hora de cada leitura.
- `ProdutoVenda.valor_unitario` recebe o valor CredFacil (financiado com juros), não o preço do produto.
  A venda não guarda o preço de venda.

**Quem lê `produto.valor` / `produto.entrada_cliente`**
| Onde | Uso |
|---|---|
| `vendas/services/venda.py:calcular_valores_venda` | preço, piso da entrada (só aqui o servidor trava a mínima), repasse |
| `vendas/services/venda.py:resumo_da_venda` | `valor_produto` da prévia |
| `vendas/services/venda.py:_valor_financiado` / `sincronizar_comodato_da_venda` | relê `produto.valor` para refazer o repasse |
| `vendas/models.py:Venda.valor_financiado` (comodato) | relê `produto.valor` |
| `vendas/views/vendas.py:_processar_pagamentos` | recalcula entrada/financiado na edição da venda (Django) |
| `vendas/services/proposta.py:calcular_proposta` | PDF da proposta do vendedor |
| `backoffice_api/catalogo/servicos.py` (`simular_parcelas`, `simular_livre`) + serializers | lista, detalhe, simulações, PDF |
| `backoffice_api/credito/simulacao.py`, `serializers/solicitacao_lista.py` (`entrada_da_analise`, `valor`), `opcoes_edicao.py`, `edicao.py` | tela do analista no backoffice React |
| `vendas/views/clientes.py:_produtos_json_list` + `static/js/form-cliente.js` | formulário Django de solicitação |
| `vendas/forms.py:ProdutoChoiceField` | rótulo "Entrada: R$ X" |
| `produtos/templates/produtos/{produto_pdf,produto_list,simulacao_pdf}.html` | PDFs e lista Django |

**Validação da entrada hoje**: a API de criação (`api/views/solicitacoes_cadastro.py`) valida marca e
`Parcelamento` (`_validar_parcelamento`), mas **não** a entrada mínima; o front do vendedor trava em
`nova/validacao.ts`. Um cliente que mande entrada menor só descobre o erro ao gerar a venda.

**Fronts**
- Vendedor (`front-connect-magic`): `EtapaProduto.tsx` lista produtos por marca
  (`GET /produtos/?marca=&loja=`), rótulo `nome - entrada_cliente` (`ProdutoSearchSelect.tsx`), simula em
  `simulacao.ts:calcularSimulacao({valor, entradaMinima, entrada, porcentagemJuros, parcelas})`, mostra
  `SimulacaoCards`. Corpo em `nova/payload.ts:montarCorpo` (`produto`, `numero_parcelas`,
  `entrada_informada`). Estado em `useFormNovaSolicitacao` com rascunho no IndexedDB. O botão do PDF da
  proposta (`BotaoPropostaPdf`, `montarPedidoPropostaPdf`) está só na branch `max/proposta-comercial-pdf`.
- Backoffice (`credfacil-backoffice`): `ProdutoFormDrawer.tsx` com dois `MoneyInput` (`valor`,
  `entrada_cliente`) e `produtoFormSchema` (`schemas.ts`); colunas "Valor base"/"Entrada mínima" em
  `colunasProdutos.tsx`; `ProdutoDetalhePage` + `SimulacaoProduto`. Já existe padrão de linhas dinâmicas
  com `useFieldArray` em `features/vendas/components/ItensEdicao.tsx` e `PagamentosEdicao.tsx`.

## 2. Modelo de dados

```python
class OpcaoPreco(Base):                       # produtos/models.py
    produto = FK(Produto, on_delete=CASCADE, related_name='opcoes_preco')
    valor = Decimal(10, 2)                   # preço de venda da opção
    entrada_minima = Decimal(10, 2)          # piso da entrada
    ordem = PositiveSmallIntegerField()      # posição na lista; menor = principal
    ativo = BooleanField(default=True)
    history = HistoricalRecords()

    class Meta:
        ordering = ['produto', 'ordem', 'pk']
        constraints = [
            CheckConstraint(valor > 0),
            CheckConstraint(entrada_minima >= 0),
            CheckConstraint(entrada_minima <= valor),
            # duplicata ativa: validada no serviço (MySQL não tem índice parcial)
        ]
        indexes = [Index(produto, ativo, ordem)]
```

- **Repasse não é coluna.** `repasse = valor − entrada_minima` é uma propriedade/serializer. Persistir
  criaria um terceiro número que pode divergir dos outros dois e não é editado por ninguém.
- **Duplicata ativa**: o MySQL não tem índice único parcial (o Django ignora `UniqueConstraint` com
  `condition` nele, com aviso). A regra "sem par `(valor, entrada_minima)` repetido entre as ativas do
  produto" fica no serviço/serializer (com teste); a constraint condicional vale só no SQLite de dev.
- **Opção principal**: a primeira ativa por `(ordem, pk)`. `Produto.opcao_principal` (propriedade).
- **Ativo/inativo**: remover uma linha no cadastro **desativa** a opção se alguma análise a referencia;
  apaga de verdade só se nenhuma referencia. O vendedor só vê opções ativas; análises antigas continuam
  lendo a sua (inativa) pelo FK e pelos valores congelados.
- **Exclusão do produto**: já é soft delete (`ativo=False`); o `CASCADE` só vale para exclusão física
  (admin), que hoje também apagaria as análises (`AnaliseCreditoCliente.produto` é `CASCADE`).

### Espelho em `Produto.valor` / `Produto.entrada_cliente`

| Opção | Prós | Contras |
|---|---|---|
| Remover as colunas já | Uma fonte só | Quebra telas Django, SPA admin do vendedor, ordenação do catálogo, `Venda.valor_financiado` e clientes antigos no mesmo deploy |
| **Manter como espelho da principal, gravado pelo serviço** | Clientes antigos e telas legadas continuam certos para produto de uma opção; ordenação por `valor` segue funcionando | Dois lugares com o mesmo número durante a transição |

**Decisão: espelho.** Toda gravação de opções passa por `produtos/services/opcoes_preco.py:salvar_opcoes`
(transação), que ao final copia `valor`/`entrada_minima` da principal para o produto. Gravação antiga de
`valor`/`entrada_cliente` (API do vendedor, Django, payload antigo do backoffice) passa por
`atualizar_principal` (cria a principal se não existir). Nenhum código novo lê o espelho para regra de
venda: só `preco_da_analise` e as opções. Remoção das colunas: mudança futura própria, em dois deploys
(parar de ler → remover).

### Migração

1. `produtos/00xx_opcaopreco`: cria tabela, histórico, constraints.
2. `produtos/00xx_opcaopreco_dados` (`RunPython`, reversível: a volta apaga as opções): para cada produto
   com `valor > 0`, cria `OpcaoPreco(valor, entrada_minima=min(entrada_cliente, valor), ordem=1, ativo=True)`
   em `bulk_create` por lotes. Produtos com `entrada_cliente > valor` (se houver) são listados no log da
   migração em vez de quebrar a constraint. Produto sem `valor` fica sem opção.
3. `vendas/00xx_analise_opcao_preco`: `opcao_preco` (FK nula, `PROTECT`), `valor_produto` e
   `entrada_minima` (Decimal nulos) na análise e no histórico. **Sem backfill**: análises antigas
   (sem opção) leem do produto, exatamente como hoje.

## 3. Como a solicitação guarda a opção

| Opção | Prós | Contras |
|---|---|---|
| A. Só os valores resultantes (preço/entrada mínima) | Imune a edição do catálogo | Perde qual cartão foi escolhido (rel. e auditoria) |
| B. Só o FK da opção | Simples | Editar a opção no catálogo muda o preço de solicitações abertas e, se gerar venda depois, a venda |
| **C. FK + valores congelados** | Rastreia a escolha e protege o combinado com o cliente | Duas colunas a mais |

**Decisão: C.** Ao criar/editar a solicitação com produto/opção alterados, o servidor grava
`opcao_preco`, `valor_produto = opcao.valor` e `entrada_minima = opcao.entrada_minima`. Leitura única:

```python
# vendas/services/preco.py
def preco_da_analise(analise) -> tuple[Decimal | None, Decimal]:
    """(preço, entrada mínima): os congelados na análise; análise antiga cai no produto."""
    if analise.valor_produto is not None:
        return analise.valor_produto, analise.entrada_minima
    return analise.produto.valor, analise.produto.entrada_cliente
```

Usam `preco_da_analise`: `calcular_valores_venda`, `resumo_da_venda`, `backoffice_api/credito/simulacao.py`,
`serializers/solicitacao_lista.py` (`valor`, `entrada_da_analise`) e o detalhe do crédito. A venda não
ganha coluna: `_valor_financiado`/`Venda.valor_financiado` e `_processar_pagamentos` buscam a análise da
venda (`venda.analises_credito_venda`) e usam `preco_da_analise`; venda sem análise (manual) segue como hoje.

Mudança de comportamento consciente: hoje uma alteração de `produto.valor` muda o preço de solicitações
ainda sem venda; com o congelamento, só solicitações **novas ou reeditadas** usam o preço novo. É o que o
cliente viu na proposta. (Pergunta 1 da proposta.)

## 4. Contratos

### API do vendedor (`/api/`)

`GET /api/produtos/` e `{id}/` (aditivo):
```json
{"id": 7, "nome": "Realme C71", "valor": "1200.00", "entrada_cliente": "350.00",
 "opcoes_preco": [
   {"id": 31, "valor": "1200.00", "entrada_minima": "350.00", "ordem": 1},
   {"id": 32, "valor": "1300.00", "entrada_minima": "550.00", "ordem": 2},
   {"id": 33, "valor": "1400.00", "entrada_minima": "750.00", "ordem": 3}]}
```
Só ativas, em ordem; `prefetch_related` filtrado (sem N+1). Produto sem opção ativa sai da lista
da SPA do vendedor (filtro `Exists(opção ativa)` no `ProdutoViewSet` quando chamado por loja) e a
criação com ele dá 400; `produtos_permitidos_qs` não muda (outros usos dele seguem iguais). Ver pergunta 2.
O repasse **não** é exposto ao vendedor (é dado do lojista/backoffice).

`POST /api/solicitacoes/` e `PATCH /api/solicitacoes/{id}/` — novo campo opcional `opcao_preco`:
- Presente: precisa ser opção **ativa** do `produto` enviado (ou do atual, se o produto não veio). Na
  edição, a opção já gravada é aceita mesmo inativa se não mudou. Erro:
  `errors.analise_credito.opcao_preco`.
- Ausente com produto novo/alterado: usa a **principal** (o que o front antigo exibe pelo espelho).
- Ausente e produto inalterado na edição: mantém a opção e os congelados.
- Trava: `entrada_informada` (quando informada) deve estar em `[entrada_minima, valor]` da opção;
  `errors.analise_credito.entrada_informada`. Na edição a checagem roda quando produto, opção ou entrada
  mudam (mesmo critério de `_validar_parcelamento(somente_se_alterado=True)`), para não travar edições de
  solicitações antigas em outros campos.
- Depois da venda gerada, `opcao_preco` entra em `CAMPOS_ABA_PRODUTO` (403 se mudar), como `produto`.
- Resposta (`AnaliseCreditoClienteSerializer`): + `opcao_preco` (id|null), `valor_produto`,
  `entrada_minima` (já resolvidos por `preco_da_analise`, nunca nulos se o produto tiver preço).

`POST /api/solicitacoes/{id}/gerar-venda/` (iPhone manda `entrada_informada`): piso e teto pela opção
congelada (`calcular_valores_venda`). Sem mudança de contrato.

`POST /api/solicitacoes/proposta-pdf/`: + `opcao_preco` opcional (ausente = principal); a opção precisa
ser ativa e do produto (400 `errors.opcao_preco`). O PDF mostra o preço da opção.
`calcular_proposta(produto, opcao=None, entrada, numero_parcelas)`.

`POST/PATCH /api/produtos/` (admin no SPA do vendedor): `valor`/`entrada_cliente` atualizam a principal
via `atualizar_principal`; `opcoes_preco` é só leitura aqui.

### API do backoffice (`/api/bo/v1/catalogo/`)

- Lista/detalhe: + `opcoes_preco: [{id, valor, entrada_minima, repasse, ordem, ativo}]` (detalhe traz
  também as inativas usadas, marcadas; lista só ativas). `valor`/`entrada_cliente` continuam (espelho);
  `?ordenar=valor` ordena pela principal.
- `POST produtos/` e `PATCH produtos/{id}/`: + `opcoes_preco` (lista completa, 1 a 20 linhas):
  `[{"id": 31, "valor": "1200.00", "entrada_minima": "350.00"}, {"valor": "1300.00", "entrada_minima": "550.00"}]`.
  Linha com `id` edita; sem `id` cria; opção do produto ausente da lista é desativada (ou apagada, se não
  usada). Ordem = posição. Erros por linha: `campos["opcoes_preco.<i>.<campo>"]` (mesmo padrão de
  `parcelamentos.<i>.<campo>` da simulação livre). Enviar `opcoes_preco` **e** `valor`/`entrada_cliente`
  → 400 `campos.opcoes_preco` (ambíguo). Sem `opcoes_preco`: comportamento atual sobre a principal.
  Produto sem nenhuma linha é aceito (fica fora da venda), igual ao "sem valor" de hoje.
- `GET produtos/{id}/simulacao/?entrada=&opcao=<id>` e o `simulacao` do detalhe: pela opção (padrão:
  principal). `POST simulacao-livre/` e `/pdf/`: + `opcao` opcional que define os padrões de `valor`
  e `entrada`; o aviso "abaixo da mínima" compara com a mínima da opção.
- `GET produtos/relatorio.pdf`: coluna "Opções" com `valor / entrada / repasse` por linha (A4 paisagem).

### API do backoffice — crédito (`/api/bo/v1/credito/`)

- Lista e detalhe: `valor`/`entrada` via `preco_da_analise`; detalhe + `opcao_preco`.
- `simular_parcelamento`: `valor_produto`/`entrada_minima` da análise.
- `opcoes_edicao`: cada produto + `opcoes_preco` (ativas + a gravada na análise).
- Edição: aceita `opcao_preco` com as mesmas regras da API do vendedor (código compartilhado em
  `vendas/services/opcao_preco.py:resolver_opcao_da_analise`, usado pelos dois).

## 5. Validações no servidor (resumo)

| Regra | Onde |
|---|---|
| `valor > 0`, `0 ≤ entrada_minima ≤ valor` | constraint + serializer do catálogo |
| sem duplicata ativa no produto | serviço `salvar_opcoes` + serializer |
| opção pertence ao produto e está ativa (exceto a já gravada) | `resolver_opcao_da_analise` |
| `entrada_minima ≤ entrada ≤ valor` da opção | criação/edição (vendedor e analista), proposta PDF, geração da venda |
| produto liberado para a loja autorizada | `produtos_permitidos_qs` (já existe) |
| juros/desconto | `Parcelamento(marca, qtd_vezes)` (sem mudança) |

## 6. Interfaces

**Backoffice — `ProdutoFormDrawer`**: a seção "Preço" vira uma tabela com `useFieldArray('opcoes_preco')`
(padrão de `ItensEdicao.tsx`): colunas Valor de venda (`MoneyInput`), Entrada mínima (`MoneyInput`),
Repasse (texto, `valor − entrada`, atualiza ao digitar, vermelho se negativo), botões remover/subir/descer
e "Adicionar opção". Mínimo de uma linha ao criar. Zod: por linha `entrada ≤ valor`; entre linhas, sem
par repetido. Lista e detalhe: "Valor base"/"Entrada mínima" mostram a principal com o selo "+N opções";
detalhe lista as opções com repasse; `SimulacaoProduto` ganha um seletor de opção.

**Vendedor — `EtapaProduto`**: o aparelho aparece uma vez (`ProdutoSearchSelect` com rótulo
"a partir de R$ X de entrada" quando há mais de uma opção). Escolhido o aparelho, uma grade de cartões
(`OpcoesPrecoCards`, um por opção) mostra **Preço** e **Entrada mínima** em destaque, com o cartão
selecionado marcado (borda e ícone, acessível por teclado, `role="radiogroup"`). Uma opção só: o cartão
vem marcado e a etapa segue como hoje. Clicar num cartão preenche `opcaoPrecoId` e `entrada` com a
mínima; o campo de entrada continua editável para cima; abaixo da mínima mostra o erro e bloqueia
"Próximo" (`validacao.ts`). `calcularSimulacao` recebe `valor`/`entradaMinima` da opção. Trocar de
produto limpa a opção. O rascunho no IndexedDB guarda `opcaoPrecoId`; ao recarregar, opção que não existe
mais é limpa com aviso. `montarCorpo` e `montarPedidoPropostaPdf` enviam `opcao_preco`. `MAPA_ERROS`
mapeia `analise_credito.opcao_preco` e `analise_credito.entrada_informada`. Detalhe
(`ProdutoCreditoCard`, `GerarVendaDialog`) mostra "Preço" e "Entrada mínima" da opção.

## 7. Riscos e mitigação

| Risco | Mitigação |
|---|---|
| Front e servidor calculam diferente | O servidor sempre recalcula pela opção congelada; o front só pré-visualiza. Teste de igualdade entre `resumo_venda` e a simulação para cada opção |
| Front antigo (cache/PWA) sem `opcao_preco` | Ausente = principal, que é o que o front antigo mostra pelo espelho |
| Produto sem opção | Fora da lista do vendedor e 400 na criação; catálogo mostra aviso "sem preço" |
| Excluir opção usada | `PROTECT` no FK + serviço desativa em vez de apagar; análise mantém valores congelados |
| Editar preço da opção com solicitações abertas | Congelamento: abertas não mudam; mudança registrada no histórico da opção |
| Espelho dessincronizado | Uma única função grava as opções e o espelho, em transação; teste cobre todos os caminhos de escrita (bo, `/api/produtos/`, Django) |
| Relatórios por preço do produto | Relatórios de vendas leem `Pagamento`/`repasse_logista` (não mudam); comodato e edição de venda passam a ler a análise |
| Trava nova quebra edições antigas | Checagem só quando produto/opção/entrada mudam |

## 8. Plano de PRs (ordem)

1. **credfacil — modelo e migração**: `OpcaoPreco`, migrações (esquema, dados, campos da análise),
   `salvar_opcoes`/`atualizar_principal`, `preco_da_analise`. Nenhum contrato muda (só os escritores
   passam a manter a opção principal). Deploy e conferência das opções migradas.
2. **credfacil — regras e APIs**: `resolver_opcao_da_analise`, trava da entrada, API do vendedor
   (produtos, solicitações, proposta PDF), geração da venda, comodato, edição de venda, crédito e
   catálogo do backoffice (contratos aditivos, PDFs), docs. Pode ser dividido em 2a (vendedor + venda) e
   2b (backoffice) se o diff passar de ~800 linhas.
3. **credfacil-backoffice**: formulário com linhas e repasse, lista/detalhe/simulação, tela do analista.
4. **front-connect-magic**: cartões de opção, envio de `opcao_preco` (inclui o PDF, depois do merge do
   `max/proposta-comercial-pdf`), detalhe.

Os PRs 3 e 4 só dependem do 2 e podem ir em paralelo. Rollback: reverter 3/4 é inofensivo (API
compatível); reverter 2 volta a regra antiga (espelho continua certo); reverter 1 exige migrar para trás
(apaga opções e campos novos — só antes de alguém cadastrar mais de uma opção).

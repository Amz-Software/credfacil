# Proposta: Opções de preço por produto

## Por quê

Hoje cada `Produto` tem **um** valor de venda (`valor`, "Valor base") e **uma** entrada mínima
(`entrada_cliente`). Para vender o mesmo aparelho com combinações diferentes de preço e entrada, as lojas
cadastram o produto várias vezes (ex.: o mesmo modelo aparece duas vezes, com entrada de R$ 400 e de
R$ 600). A lista do vendedor fica poluída, o estoque/IMEI fica espalhado entre cadastros "gêmeos" e o
vendedor escolhe pelo rótulo do produto o que na verdade é uma condição comercial.

Pedido: **um produto só, com N opções de preço** (valor de venda + entrada mínima), escolhidas pelo
vendedor na nova solicitação.

Decisões do dono do sistema:

1. No cadastro do produto (backoffice) os dois campos atuais viram **N linhas** (N livre), cada uma com
   valor de venda e entrada mínima.
2. Cada linha mostra o **repasse** calculado: `valor de venda − entrada mínima` (só exibição; não é digitado).
   Ex.: 1.200/350 → 850; 1.300/550 → 750; 1.400/750 → 650.
3. No front do vendedor (Nova solicitação, etapa Produto) o aparelho aparece **uma vez**; escolhido o
   aparelho, as opções aparecem como cartões. Clicar num cartão preenche preço e entrada mínima, e a
   entrada não pode ficar abaixo do mínimo da opção (trava no front **e** no servidor).
4. (Premissa recomendada, a confirmar) O vendedor pode dar entrada **maior** que a mínima da opção; o piso
   é a mínima da opção escolhida; total financiado = preço da opção − entrada.
5. Produtos existentes continuam funcionando sem mudança: cada um vira uma opção única com o valor e a
   entrada atuais. Produtos duplicados **não** são mesclados aqui.
6. Tudo que usa preço/entrada do produto passa a considerar a opção escolhida: API de solicitações do
   vendedor, geração da venda, simulações do backoffice, PDF da proposta comercial e PDFs do catálogo.

## O que muda

- **Modelo de dados (`produtos`)**: nova entidade `OpcaoPreco` (produto, `valor`, `entrada_minima`,
  `ordem`, `ativo`, auditoria `Base` + histórico). `Produto.valor` e `Produto.entrada_cliente` **ficam**
  como espelho da opção principal (a primeira ativa pela ordem), mantido pelo servidor, até uma mudança
  futura removê-los. O repasse **não é persistido**: é calculado na leitura.
- **Migração de dados**: cada produto com `valor` preenchido ganha uma opção `(valor, entrada_cliente)`,
  ordem 1, ativa. Produto sem `valor` fica sem opção (hoje ele já não consegue gerar venda).
- **Solicitação (`AnaliseCreditoCliente`)**: novo `opcao_preco` (FK opcional, `PROTECT`) e os valores
  congelados da opção no momento da escolha (`valor_produto`, `entrada_minima`). Um único ponto de
  leitura (`preco_da_analise`) devolve preço e entrada mínima da análise, com recuo para o produto em
  análises antigas sem opção.
- **Trava no servidor**: criação e edição da solicitação passam a recusar (400) entrada abaixo da mínima
  da opção ou acima do preço. Hoje essa checagem só existe ao gerar a venda.
- **API do vendedor (`/api/`)**:
  - `GET /api/produtos/` e `GET /api/produtos/{id}/` ganham `opcoes_preco` (ativas, ordenadas). `valor` e
    `entrada_cliente` continuam (espelho da principal).
  - `POST/PATCH /api/solicitacoes/` aceitam `opcao_preco` (id). **Ausente**: vale a opção principal
    (o que um front antigo mostra hoje, pelo espelho). Resposta da análise ganha `opcao_preco`,
    `valor_produto` e `entrada_minima`.
  - `POST /api/solicitacoes/proposta-pdf/` aceita `opcao_preco` (ausente: principal).
  - `POST/PATCH /api/produtos/` (telas admin do SPA do vendedor): `valor`/`entrada_cliente` continuam
    aceitos e passam a editar a opção principal.
- **API do backoffice (`/api/bo/v1/`)**:
  - Catálogo: lista e detalhe do produto ganham `opcoes_preco` (com `repasse` calculado); criação/edição
    aceitam `opcoes_preco: [{id?, valor, entrada_minima}]` (lista completa, ordem = posição). Sem
    `opcoes_preco`, `valor`/`entrada_cliente` editam a principal (compatível com o front atual).
    `GET produtos/{id}/simulacao/` e `simulacao-livre` aceitam `opcao` (padrão: principal).
  - Crédito (analista): detalhe, lista, simulação de parcelamento e edição da solicitação usam
    `preco_da_analise`; as opções de edição trazem as opções de preço de cada produto e a edição aceita
    `opcao_preco`.
- **Geração da venda**: `calcular_valores_venda` usa `preco_da_analise` (preço e piso da opção
  congelados na análise). O comodato (`sincronizar_comodato_da_venda`, `Venda.valor_financiado`) e o
  recálculo da edição da venda no Django deixam de reler `produto.valor`/`entrada_cliente` quando a
  venda veio de análise.
- **PDFs/relatórios do catálogo**: o relatório de produtos e o PDF da simulação mostram as opções.
- **Fronts (PRs separados)**: `credfacil-backoffice` (linhas dinâmicas com repasse no
  `ProdutoFormDrawer`, opções na lista/detalhe/simulação) e `front-connect-magic` (cartões de opção na
  etapa Produto, envio de `opcao_preco` na criação e no PDF, exibição da opção no detalhe).

Fluxos afetados:
- **Fluxo por análise de crédito**: muda (escolha da opção, trava da entrada, cálculo pela opção).
- **Fluxo de venda manual (Rota 1)**: sem mudança de regra; o recálculo da edição de pagamentos de uma
  venda gerada por análise passa a usar o preço da análise em vez do produto.
- **Interface web Django**: telas legadas de produto e de solicitação continuam funcionando pela opção
  principal (espelho); ver "Fora do escopo".
- **WebSocket**: sem mudança de payload (`solicitacao_atualizada` só avisa; o front recarrega o detalhe).

## Capacidades

### Novas capacidades
- `produto-opcoes-preco`: cadastro, leitura e migração das opções de preço de um produto, com repasse
  calculado e compatibilidade dos campos atuais.
- `solicitacao-opcao-preco`: escolha da opção na solicitação, trava da entrada mínima no servidor, uso da
  opção na geração da venda, nas simulações e no PDF da proposta.

### Capacidades modificadas
- Nenhuma em `openspec/specs/` (as mudanças `proposta-comercial-pdf` e `simulador-editavel-produto` ainda
  não foram arquivadas; os efeitos nelas estão descritos como requisitos novos em `solicitacao-opcao-preco`
  e `produto-opcoes-preco`).

## Impacto

- **Backend**: `produtos/models.py` + 2 migrações (esquema e dados), `produtos/services/opcoes_preco.py`
  (novo: gravação da lista e espelho), `vendas/models.py` + 1 migração (campos na análise),
  `vendas/services/venda.py`, `vendas/services/proposta.py`, `vendas/forms.py`, `vendas/views/vendas.py`,
  `vendas/views/clientes.py`, `api/serializers.py`, `api/views/solicitacoes_*.py`, `api/views/produtos.py`,
  `backoffice_api/catalogo/*`, `backoffice_api/credito/*`, templates de PDF do catálogo, docs
  (`docs/API.md`, `backoffice_api/catalogo/CONTRATO.md`, `CLAUDE.md`).
- **Payloads**: só aditivos para leitura (`opcoes_preco`, `opcao_preco`, `valor_produto`,
  `entrada_minima`); escrita com campo novo **opcional**. Nada existente muda de nome ou tipo.
  Mudança de comportamento visível: entrada abaixo da mínima passa a dar 400 já na criação/edição
  (antes só falhava ao gerar a venda).
- **Permissões**: as mesmas de hoje (cadastro: permissões de produto do catálogo; solicitação:
  `vendas.add_cliente`/edição atual). Escopo por loja inalterado: a opção só vale se o produto estiver em
  `Loja.produtos_permitidos_qs()` da loja autorizada.
- **Banco**: tabela nova (`produtos_opcaopreco` + histórico) e 3 colunas nulas na análise. Sem lock
  relevante (tabelas pequenas/médias; colunas nulas sem default).
- **Sessões / dependências**: sem mudança.

## Premissas (a confirmar na aprovação)

- Entrada maior que a mínima da opção é permitida (até o preço da opção).
- Repasse exibido no cadastro é o da entrada mínima. O repasse real da venda continua sendo
  `preço − entrada efetiva` (menor se o cliente der mais entrada) e 0 no comodato, como hoje.
- Preço e entrada mínima ficam **congelados** na solicitação no momento da escolha: editar a opção no
  catálogo depois não muda solicitações já criadas.
- Produto com **uma** opção ativa: o cartão já vem selecionado (sem clique extra).
- Produto ativo **sem** opção ativa não aparece para o vendedor e a solicitação com ele é recusada.

## Fora do escopo

- Mesclar produtos duplicados já existentes (limpeza separada, validada pelo dono do sistema).
- Remover as colunas `Produto.valor` e `Produto.entrada_cliente` (mudança futura, depois que todos os
  leitores usarem as opções e houver um deploy de folga).
- Telas Django legadas (cadastro de produto em `/produto/`, formulário de solicitação
  `form_cliente.html`): seguem pela opção principal; ganhar seletor de opção fica para depois se ainda
  forem usadas.
- Telas admin de produto do SPA do vendedor (`ProdutoFormDialog`): seguem editando só a principal.
- Opção de preço por loja, por período ou com juros próprios (juros e desconto continuam só em
  `Parcelamento` da marca).

## Em aberto

1. Confirmar a premissa 4 (entrada maior que a mínima permitida) e o congelamento do preço na
   solicitação (premissa 3 acima).
2. Produto sem opção ativa: esconder do vendedor (recomendado) ou mostrar desabilitado com aviso?
3. As telas Django legadas de produto e de solicitação ainda são usadas pelos analistas? Se sim, entram
   num PR seguinte com seletor de opção.
4. Opções com o mesmo `(valor, entrada_minima)` no mesmo produto: recusar (recomendado) ou permitir?
5. Rótulo dos cartões: só valores ("R$ 1.300 · entrada R$ 550") ou também um nome livre opcional por opção
   (ex.: "Promoção")? A proposta assume só valores; nome é aditivo depois.

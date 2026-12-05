# Tarefas

Ordem de entrega: PR 1 (modelo) → PR 2 (regras e APIs) → PRs 3 e 4 (fronts, em paralelo).

## 1. PR 1 — credfacil: modelo, migração e leitura única

- [x] 1.1 `produtos/models.py`: `OpcaoPreco(Base)` com `produto`, `valor`, `entrada_minima`, `ordem`, `ativo`, `HistoricalRecords`, `CheckConstraint`s e índice `(produto, ativo, ordem)`; `Produto.opcao_principal` e `OpcaoPreco.repasse` (propriedades). Conferir a versão do MySQL de produção (sem índice parcial: duplicata validada no serviço).
- [x] 1.2 Migração de esquema `produtos/00xx_opcaopreco` e migração de dados reversível (uma opção por produto com `valor > 0`; log dos produtos com `entrada_cliente > valor`; `bulk_create` em lotes).
- [x] 1.3 `vendas/models.py` + migração: `AnaliseCreditoCliente.opcao_preco` (FK nula, `PROTECT`), `valor_produto` e `entrada_minima` (nulos, sem backfill), refletidos no histórico.
- [x] 1.4 `produtos/services/opcoes_preco.py`: `salvar_opcoes(produto, linhas, user)` (lista completa, criar/editar/desativar/apagar, ordem, duplicatas, espelho em `Produto.valor`/`entrada_cliente`, transação) e `atualizar_principal(produto, valor, entrada, user)`.
- [x] 1.5 Ligar os escritores atuais ao espelho: `backoffice_api/catalogo` (corpo antigo), `api/serializers.py:ProdutoSerializer` (`/api/produtos/`) e `produtos/forms.py` (tela Django) passam por `atualizar_principal`.
- [x] 1.6 `vendas/services/preco.py:preco_da_analise(analise)` (congelados ou produto).
- [x] 1.7 Testes: migração de dados (ida e volta, produto sem valor, entrada > valor), constraints, `salvar_opcoes` (criar, editar, reordenar, remover usada → inativa, remover não usada → apagada, opção de outro produto, duplicata), espelho em todos os escritores, `preco_da_analise` (com e sem congelados).

## 2. PR 2 — credfacil: regras, APIs e PDFs

### 2.1 Regra compartilhada
- [x] 2.1.1 `vendas/services/opcao_preco.py:resolver_opcao_da_analise(produto, opcao_id, analise_atual)` (ativa e do produto; gravada aceita se inalterada; ausente = principal ou mantém) e `validar_entrada_da_opcao(entrada, valor, entrada_minima)` com `ErroDeNegocio`.
- [x] 2.1.2 `vendas/services/venda.py`: `calcular_valores_venda` e `resumo_da_venda` por `preco_da_analise` (teto da entrada incluído); `_valor_financiado`/`sincronizar_comodato_da_venda` e `Venda.valor_financiado` pela análise da venda (venda manual sem mudança).
- [x] 2.1.3 `vendas/views/vendas.py:_processar_pagamentos`: entrada e financiado base pela análise quando a venda veio de análise.

### 2.2 API do vendedor (`/api/`)
- [x] 2.2.1 `api/serializers.py`: `ProdutoSerializer` + `opcoes_preco` (ativas, ordenadas, sem repasse, `prefetch_related` filtrado); `AnaliseCreditoClienteSerializer` + `opcao_preco`, `valor_produto`, `entrada_minima`.
- [x] 2.2.2 `api/views/produtos.py`: listagem por loja sem produtos sem opção ativa.
- [x] 2.2.3 `vendas/forms.py:AnaliseCreditoClienteForm`: campo `opcao_preco` opcional; `api/views/solicitacoes_cadastro.py` (create e update): resolver opção, gravar congelados, trava da entrada (só quando produto/opção/entrada mudam na edição), `opcao_preco` em `CAMPOS_ABA_PRODUTO`.
- [x] 2.2.4 `api/views/solicitacoes_proposta.py` + `vendas/services/proposta.py:calcular_proposta`: `opcao_preco` opcional; template do PDF com o preço da opção.
- [x] 2.2.5 `gerar-venda` (iPhone com `entrada_informada`): piso e teto pela opção congelada.

### 2.3 API do backoffice
- [x] 2.3.1 Catálogo (`backoffice_api/catalogo/serializers.py`, `views/produtos.py`): `opcoes_preco` na lista/detalhe (com `repasse`), escrita da lista via `salvar_opcoes` com erros `opcoes_preco.<i>.<campo>`, 400 para `opcoes_preco` + `valor`/`entrada_cliente`.
- [x] 2.3.2 Catálogo (`servicos.py`): `simular_parcelas`, `simulacao_do_detalhe`, `simular_livre` e o PDF da simulação aceitam `opcao`; `GET simulacao/?opcao=`.
- [x] 2.3.3 PDF do relatório de produtos (`produtos/templates/produtos/produto_pdf.html`) com as opções e o repasse de cada uma.
- [x] 2.3.4 Crédito (`backoffice_api/credito/`): `simulacao.py`, `serializers/solicitacao_lista.py` (`valor`, `entrada_da_analise`), detalhe, `opcoes_edicao.py` (opções por produto) e `edicao.py` (`opcao_preco`, congelados, trava, trava pós-venda) usando os serviços de 2.1.

### 2.4 Testes do PR 2
- [x] 2.4.1 Solicitação do vendedor: criação com opção, sem opção (principal), opção de outro produto/inativa, produto sem opção, entrada abaixo/igual/acima da mínima e acima do preço, edição que não mexe no produto em solicitação antiga, troca de opção antes da venda, 403 depois da venda, leitura da resposta e recarga (`GET` detalhe).
- [x] 2.4.2 Escopo: usuário comum (loja vinculada e não vinculada), gerente, administrador global, produto fora de `produtos_permitidos_qs`.
- [x] 2.4.3 Venda: geração (tela e API) com cada uma das três opções do exemplo e `Parcelamento` da marca; análise antiga sem congelados igual a hoje; opção editada depois da solicitação não muda a venda; comodato liga/desliga; edição de pagamentos da venda (Django); venda manual inalterada.
- [x] 2.4.4 Igualdade: `resumo_venda`, simulação do crédito, simulação do catálogo e proposta PDF dão os mesmos números para a mesma opção, entrada e parcelas.
- [x] 2.4.5 Catálogo: gravação da lista (sem permissão 403, produto fora do escopo 404, erros por linha, corpo antigo, corpo ambíguo 400), leitura com `repasse`, simulação por opção, PDFs 200 `application/pdf`.
- [x] 2.4.6 Proposta PDF: com opção, sem opção (corpo antigo), opção inválida, entrada fora da faixa, nada gravado.
- [ ] 2.4.7 Rodar `python manage.py test produtos vendas api backoffice_api` e `python manage.py check` e `makemigrations --check`.
  (Parcial na VM de pouca memória: `check`, `makemigrations --check`, `produtos`, `api`, `backoffice_api.{catalogo,credito,relatorios,vendas,lojas}` e os módulos de `vendas` afetados passaram; a suíte completa de `vendas` e `backoffice_api` fica para o CI/revisão.)

### 2.5 Documentação
- [ ] 2.5.1 `docs/API.md` (produtos, solicitações, proposta PDF), `backoffice_api/catalogo/CONTRATO.md`, contrato do crédito e `CLAUDE.md` (modelo `OpcaoPreco`, cálculo pela opção, espelho legado).

## 3. PR 3 — credfacil-backoffice

- [ ] 3.1 `features/catalogo/schemas.ts`: `opcaoPrecoSchema`, `produtoSchema.opcoes_preco`, `produtoFormSchema.opcoes_preco` (array ≥ 1, `entrada ≤ valor` por linha, sem par repetido).
- [ ] 3.2 `features/catalogo/api.ts`: `ProdutoEntrada.opcoes_preco`, `simularProduto(id, entrada, opcao)`.
- [ ] 3.3 `ProdutoFormDrawer.tsx`: tabela com `useFieldArray` (valor, entrada mínima, repasse calculado, remover, subir/descer, adicionar), erros do servidor `opcoes_preco.<i>.<campo>`.
- [ ] 3.4 `colunasProdutos.tsx` e `ProdutoDetalhePage.tsx`: principal + "+N opções"; lista das opções com repasse no detalhe; seletor de opção em `SimulacaoProduto`.
- [ ] 3.5 Crédito: `schemas-detalhe.ts` (`opcao_preco`, opções por produto), `SecaoProduto.tsx` (seletor da opção e dica da mínima pela opção), `AbaAnalise.tsx` (entrada mínima da análise).
- [ ] 3.6 Mocks (`mocks/catalogo-administracao.ts`, `mocks/credito.ts`) e testes (`catalogo.test.tsx`, crédito): criar com 3 linhas, repasse ao digitar, erro por linha, editar/remover, carregar produto antigo de uma opção.

## 4. PR 4 — front-connect-magic

- [ ] 4.1 `types/produtos.ts` (`OpcaoPreco`, `Produto.opcoes_preco`) e `types/solicitacoes.ts` (`opcao_preco`, `valor_produto`, `entrada_minima`).
- [ ] 4.2 `nova/tipos.ts` + `useFormNovaSolicitacao.ts`: `opcaoPrecoId` (no rascunho); limpar ao trocar produto/marca; limpar com aviso se a opção do rascunho sumiu.
- [ ] 4.3 `EtapaProduto.tsx` + novo `components/solicitacoes/OpcoesPrecoCards.tsx` (radiogroup acessível, seleção automática com uma opção, preenche a entrada com a mínima); `ProdutoSearchSelect.tsx` com rótulo "a partir de".
- [ ] 4.4 `simulacao.ts`/`SimulacaoCards.tsx` com valor e mínima da opção; `validacao.ts` exige opção e entrada ≥ mínima da opção.
- [ ] 4.5 `nova/payload.ts`: `opcao_preco` em `montarCorpo` e em `montarPedidoPropostaPdf` (depois do merge de `max/proposta-comercial-pdf`); `MAPA_ERROS` com `analise_credito.opcao_preco` e `analise_credito.entrada_informada`.
- [ ] 4.6 Detalhe: `ProdutoCreditoCard` e `GerarVendaDialog`/`AvisoGerarVenda` mostram preço e entrada mínima da análise.
- [ ] 4.7 Testes: escolha de cartão, uma opção só, trava abaixo da mínima, entrada acima, corpo enviado, rascunho com opção removida, PDF com opção.

## 5. Depois (fora desta mudança)

- [ ] 5.1 Proposta separada para remover `Produto.valor`/`entrada_cliente` quando nenhum leitor depender do espelho.
- [ ] 5.2 Limpeza dos produtos duplicados (mesclar em opções), com validação do dono do sistema.

# Tarefas

## 1. Cálculo compartilhado

- [ ] 1.1 Extrair `calcular_financiamento(valor, entrada, porcentagem_juros)` em `vendas/services/venda.py` e usá-la em `calcular_valores_venda`; conferir que os testes de geração de venda (tela e API) seguem passando.

## 2. Serviço e validação (API do backoffice, catálogo)

- [ ] 2.1 `backoffice_api/catalogo/servicos.py`: `simular_livre(produto, valor, entrada, porcentagem_desconto, parcelamentos)` com opções na ordem enviada, `avisos` (entrada abaixo da mínima, nada a financiar) e defesa contra `qtd_vezes < 1`.
- [ ] 2.2 `backoffice_api/catalogo/serializers.py`: entrada (limites de valor, entrada ≤ valor, 1–12 itens, 1–120 parcelas, juros 0–999,99, desconto 0–100) e saída da simulação livre.

## 3. Endpoints

- [ ] 3.1 `POST produtos/{id}/simulacao-livre/` em `views/produtos.py` com `produtos.view_produto`, visibilidade do detalhe (`get_object`) e erros de item como `parcelamentos.<i>.<campo>` (`validar_entrada`).
- [ ] 3.2 `POST produtos/{id}/simulacao-livre/pdf/` com `gerar_pdf_simulacao` em `pdf.py` e template `produtos/simulacao_pdf.html` (estende `components/report_base.html`); papel padrão A4 retrato.

## 4. Testes

- [ ] 4.1 Cálculo: várias opções, ordem, padrões do cadastro, desconto do topo/por opção, marca sem `Parcelamento`, igualdade com a simulação pela tabela.
- [ ] 4.2 Avisos: entrada abaixo da mínima e entrada igual ao valor.
- [ ] 4.3 Validações: valor ≤ 0 ou ausente, entrada negativa/maior que o valor, lista vazia/grande, `qtd_vezes` 0/121, juros/desconto negativos, desconto > 100.
- [ ] 4.4 Permissão e escopo: sem permissão (403), usuário comum, gerente, administrador global, produto de outra loja (404), GET recusado (405).
- [ ] 4.5 Sem escrita: produto, estoque e vendas inalterados.
- [ ] 4.6 PDF: 200 `application/pdf`, papel escolhido, erro em JSON, sem permissão.

## 5. Contrato e verificação

- [ ] 5.1 Documentar os dois endpoints em `backoffice_api/catalogo/CONTRATO.md`.
- [ ] 5.2 Rodar `python manage.py test backoffice_api.catalogo vendas api` e `manage.py check`.

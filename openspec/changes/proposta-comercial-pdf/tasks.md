# Tarefas

- [x] 1. `vendas/services/proposta.py`: `calcular_proposta` sobre `calcular_valores_venda` (entrada entre a mínima e o preço, parcelas da marca, produto com valor e marca).
- [x] 2. `api/serializers.py`: `PropostaComercialInputSerializer` (produto, entrada opcional, numero_parcelas 1–120, loja opcional).
- [x] 3. `api/views/solicitacoes_proposta.py`: ação `proposta-pdf` com escopo de loja e produto permitido; `api/permissions.py`: `vendas.add_cliente`.
- [x] 4. `api/pdf.py` + template A4 retrato com loja, data, aparelho e valores.
- [x] 5. Testes (`api/tests_proposta_pdf.py`): cálculo, formato brasileiro, entrada padrão/inválida, parcelas inválidas, produto de outra loja/bloqueado/inativo, loja alheia no corpo e na sessão, gerente, acesso global, autenticação/permissão, nada gravado, sem dados pessoais, PDF real A4.
- [x] 6. `docs/API.md` e lista de endpoints do `CLAUDE.md`.

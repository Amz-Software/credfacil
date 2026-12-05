# Desenho técnico: simulador de produto editável com PDF

## 1. Contexto

O que existe (lido no código):

- `backoffice_api/catalogo/servicos.py:simular_parcelas` monta as opções a partir de `Parcelamento`
  da marca e chama `vendas.services.venda.calcular_valores_venda` com uma "análise" falsa
  (`SimpleNamespace`). Essa função busca o `Parcelamento` por `(marca, qtd_vezes)` e levanta
  `ErroDeNegocio` se a entrada for menor que a mínima do produto.
- `GET catalogo/produtos/{id}/simulacao/?entrada=` expõe isso; o detalhe do produto traz `simulacao`
  com a entrada mínima.
- `backoffice_api/catalogo/pdf.py` gera o PDF da listagem com WeasyPrint, template que estende
  `components/report_base.html` e `url_fetcher` restrito a arquivos estáticos locais (sem SSRF).

O pedido exige juros, desconto e quantidade de parcelas livres e entrada abaixo da mínima, o que
`calcular_valores_venda` recusa por desenho (ela é a regra da **venda**, e deve continuar recusando).

## 2. Opções consideradas

| Opção | Prós | Contras |
|---|---|---|
| A. Chamar `calcular_valores_venda` com objetos falsos (análise e `Parcelamento` montados na memória) | Zero mudança em `vendas` | Não dá: a função consulta o banco pelo `Parcelamento` e recusa entrada abaixo da mínima |
| B. Reescrever a conta no catálogo | Isolado | Duas fórmulas para a mesma coisa: risco de a simulação divergir da venda |
| **C. Extrair a conta pura `calcular_financiamento(valor, entrada, juros)` em `vendas/services/venda.py`** e usá-la em `calcular_valores_venda` e na simulação livre | Uma fórmula só; venda sem mudança de resultado; validações da venda continuam onde estão | Toca um arquivo de regra de venda (refatoração pequena, coberta pelos testes atuais de geração de venda) |

**Decisão: C.** A regra de *quais* juros/desconto valem para uma venda (tabela `Parcelamento` da marca)
continua exclusiva de `calcular_valores_venda`; a simulação livre só reaproveita a aritmética.

Risco residual de divergência: o arredondamento da parcela. A venda grava `valor_credfacil` e
`criar_parcelas` divide; a simulação mostra `valor_total / qtd_vezes` arredondado a centavos, igual à
simulação atual do catálogo. Diferença máxima de centavos na última parcela, já aceita hoje.

## 3. Contrato

### `POST catalogo/produtos/{id}/simulacao-livre/` — `produtos.view_produto`

```json
{
  "valor": "1000.00",
  "entrada": "150.00",
  "porcentagem_desconto": "5.00",
  "parcelamentos": [
    {"qtd_vezes": 2, "porcentagem_juros": "10.00"},
    {"qtd_vezes": 7, "porcentagem_juros": "35.00", "porcentagem_desconto": "0.00"},
    {"qtd_vezes": 10, "porcentagem_juros": "50.00"}
  ]
}
```

Resposta 200:

```json
{
  "produto": {"id": 1, "codigo": "123", "nome": "Galaxy A15", "valor": "1000.00", "entrada_cliente": "200.00"},
  "valor": "1000.00",
  "entrada": "150.00",
  "entrada_minima": "200.00",
  "entrada_abaixo_da_minima": true,
  "avisos": ["Entrada de R$ 150,00 abaixo da mínima do produto (R$ 200,00): a venda não aceita esse valor."],
  "opcoes": [
    {"qtd_vezes": 2, "porcentagem_juros": "10.00", "porcentagem_desconto": "5.00",
     "valor_financiado": "850.00", "valor_total": "935.00", "valor_parcela": "467.50"}
  ]
}
```

- `opcoes` na ordem enviada (repetir a mesma `qtd_vezes` com juros diferentes é permitido).
- Validação (400, `campos`): `valor` 0,01–99.999.999,99; `entrada` ≥ 0 e ≤ `valor`; `parcelamentos`
  com 1 a 12 itens; `qtd_vezes` 1–120 (teto do cadastro de `Parcelamento`); `porcentagem_juros` 0–999,99; `porcentagem_desconto` 0–100.
  Erros de item vêm como `parcelamentos.<i>.<campo>` (mesmo formato de `backoffice_api/vendas/entradas.py:achatar_erros`).
- Produto sem valor cadastrado e sem `valor` no corpo: 400 em `campos.valor`.
- Sem escrita: nenhuma gravação, auditoria ou notificação.

### `POST catalogo/produtos/{id}/simulacao-livre/pdf/` — `produtos.view_produto`

Mesmo corpo e validações. Query opcional `papel`/`orientacao` (mesma lista dos relatórios; padrão
A4 retrato). Resposta `application/pdf` inline, `simulacao-<codigo>.pdf`. Erros continuam em JSON.

O PDF mostra: loja escolhida (cabeçalho padrão), produto (código, nome, marca), valor e entrada
simulados, entrada mínima e valor do cadastro, avisos em destaque, tabela com todas as opções, data de
geração e o texto "Simulação sem valor de proposta: não reserva estoque e depende de análise de crédito".
Não mostra dado de cliente nem do usuário que gerou.

## 4. Autorização

`get_object()` do `ProdutoViewSet` (mesma visibilidade do detalhe: `produtos_visiveis` nas lojas
efetivas de `X-Loja`, cruzadas com o escopo do servidor). Usuário comum e gerente simulam só produtos
permitidos para as suas lojas; administrador global, todos os visíveis; fora do escopo = 404; sem
`produtos.view_produto` = 403.

## 5. Riscos

| Risco | Mitigação |
|---|---|
| Ver preço/juros por quem não deveria | Mesma permissão e escopo da simulação atual (que já expõe juros da tabela); permissão própria fica em aberto |
| Valor negativo / entrada maior que o valor | Validação no serializer (400) |
| Divisão por zero | `qtd_vezes ≥ 1` validado e reconferido no serviço |
| Números absurdos / PDF pesado | Limites de casas, faixas e no máximo 12 opções |
| PDF tomado como proposta oficial | Rodapé explicativo e avisos em destaque |
| SSRF no PDF | Mesmo `url_fetcher` local de `pdf.py` |
| Divergir da conta da venda | Fórmula única extraída (seção 2) e teste comparando simulação livre com a tabela |

## 6. Ordem de entrega

1. PR backend (este): proposta + endpoints + testes + contrato.
2. PR front (`credfacil-backoffice`): botões "Simular" (lista e detalhe), simulador editável, PDF.

Tamanho estimado do backend: ~400 linhas com testes.

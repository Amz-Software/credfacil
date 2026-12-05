# Proposta: PDF da proposta comercial na API do vendedor

## Por quê

Na nova solicitação (SPA do vendedor, etapa Produto) o vendedor vê preço, entrada, total financiado e
parcelas e hoje tira print da tela para mandar ao cliente; o print sai cortado e confuso. O front vai ganhar
um botão "Gerar PDF" (PR separado no `front-connect-magic`); falta o backend que gera esse PDF.

Decisões do dono do sistema:

1. O PDF traz **só a proposta comercial**: data de hoje, loja, aparelho, preço de venda, entrada, total
   financiado e "N parcelas de R$ X". Sem dados pessoais do cliente, sem iCloud, sem dados internos.
2. Nada é enviado (WhatsApp ou API): só gera o PDF; o vendedor envia depois.

## O que muda

- **API do vendedor (`/api/`)**: novo `POST /api/solicitacoes/proposta-pdf/` (ação do
  `SolicitacaoCreditoViewSet`), corpo `{produto, entrada?, numero_parcelas, loja?}`, resposta
  `application/pdf`. Permissão `vendas.add_cliente` (a de criar solicitação).
- **Cálculo**: `vendas/services/proposta.py:calcular_proposta` reaproveita
  `vendas.services.venda.calcular_valores_venda` (tabela `Parcelamento` da marca e entrada mínima), sem
  duplicar regra. Os números do navegador são ignorados.
- **Escopo de loja**: a loja (corpo, query, sessão, principal ou única do usuário) só vale se o usuário for
  usuário ou gerente dela, exceto com `vendas.can_view_all_stores`. O produto precisa estar em
  `Loja.produtos_permitidos_qs()`.
- **PDF**: WeasyPrint com `components/report_base.html` e a busca de recursos locais de
  `backoffice_api/catalogo/pdf.py`; template `vendas/templates/proposta/proposta_comercial_pdf.html`.
- `docs/API.md` documenta o contrato.

Fluxos afetados: só a API REST do vendedor (endpoint novo). Interface web Django, API do backoffice e
WebSocket: sem mudança. Fluxo de venda manual e por análise de crédito: sem mudança (nada é gravado).
Contratos existentes: sem mudança.

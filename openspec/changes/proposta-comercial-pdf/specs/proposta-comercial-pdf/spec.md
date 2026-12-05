# Delta da especificação

## Purpose

Define a geração, na API do vendedor, do PDF da proposta comercial de um produto, sem persistência e sem
envio, com valores recalculados no servidor pela tabela `Parcelamento` da marca.

## ADDED Requirements

### Requirement: PDF da proposta comercial calculado no servidor
A API MUST oferecer `POST /api/solicitacoes/proposta-pdf/` que recebe `produto`, `entrada` (opcional,
padrão a entrada mínima) e `numero_parcelas`, calcula `total_financiado = (preço − entrada) × (1 + juros/100)`
com os juros do `Parcelamento` da marca e quantidade de parcelas, `valor_parcela = total_financiado / parcelas`
(centavos), e devolve `application/pdf`. Valores enviados pelo navegador MUST ser ignorados. A requisição
MUST NOT gravar nem enviar nada.

#### Cenário: Proposta válida
- **QUANDO** o vendedor pedir o produto de preço 2500,50, entrada 300 e 10x com juros de 50%
- **ENTÃO** o PDF trará preço R$ 2.500,50, entrada R$ 300,00, total financiado R$ 3.300,75 e "10 parcelas de R$ 330,08"

#### Cenário: Parcelas sem Parcelamento na marca
- **QUANDO** `numero_parcelas` não tiver `Parcelamento` cadastrado para a marca do produto
- **ENTÃO** a resposta será 400 com a mensagem do erro

#### Cenário: Entrada fora da faixa
- **QUANDO** a entrada for negativa, maior que o preço ou menor que a entrada mínima do produto
- **ENTÃO** a resposta será 400 com a mensagem do erro

### Requirement: Escopo de loja e permissão
O endpoint MUST exigir `vendas.add_cliente`. A loja MUST ser uma a que o usuário está vinculado como usuário
ou gerente; administradores com `vendas.can_view_all_stores` escolhem qualquer loja. A loja da sessão, da
query ou do corpo MUST NOT conceder acesso por si só. O produto MUST estar disponível para a loja.

#### Cenário: Usuário comum em loja alheia
- **QUANDO** um vendedor informar (ou tiver na sessão) uma loja a que não está vinculado
- **ENTÃO** a resposta será 403

#### Cenário: Gerente
- **QUANDO** um gerente da loja pedir a proposta
- **ENTÃO** o PDF será gerado com o nome dessa loja

#### Cenário: Administrador
- **QUANDO** um usuário com `vendas.can_view_all_stores` informar qualquer loja
- **ENTÃO** o PDF será gerado

#### Cenário: Produto não disponível para a loja
- **QUANDO** o produto estiver inativo, bloqueado na loja ou com marca restrita a outras lojas
- **ENTÃO** a resposta será 404

### Requirement: Conteúdo sem dados pessoais
O PDF MUST conter só título "Proposta comercial", loja, data de hoje, aparelho, preço de venda, entrada,
total financiado e "N parcelas de R$ X" em formato brasileiro, e MUST NOT conter dados do cliente, iCloud,
juros, desconto ou dados internos da análise.

#### Cenário: Loja com clientes cadastrados
- **QUANDO** houver clientes e análises na loja
- **ENTÃO** nenhum dado deles aparecerá no PDF

# Delta da especificação

## Purpose

Define a simulação de financiamento de um produto do catálogo com parâmetros editáveis e vários
parcelamentos, sem persistência, e a exportação dessa simulação em PDF na API do backoffice.

## ADDED Requirements

### Requirement: Simulação livre só de cálculo
A API do backoffice MUST oferecer `POST /api/bo/v1/catalogo/produtos/{id}/simulacao-livre/` que calcula,
para cada parcelamento enviado, `valor_financiado = valor − entrada`,
`valor_total = valor_financiado × (1 + porcentagem_juros/100)` e
`valor_parcela = valor_total / qtd_vezes` (centavos), usando a mesma função de cálculo da geração da
venda. A requisição MUST NOT gravar nada em produto, estoque, venda, análise ou qualquer outra tabela.

#### Cenário: Várias opções de uma vez
- **QUANDO** o usuário enviar valor 1000, entrada 200 e parcelamentos 2x (10%), 7x (35%) e 10x (50%)
- **ENTÃO** a resposta trará as três opções, na ordem enviada, com totais 880,00, 1080,00 e 1200,00
- **E** o produto, o estoque e as vendas continuarão inalterados

#### Cenário: Parâmetros omitidos
- **QUANDO** o corpo não trouxer `valor` nem `entrada`
- **ENTÃO** valem o valor e a entrada mínima do cadastro do produto

#### Cenário: Desconto padrão e por opção
- **QUANDO** o corpo trouxer `porcentagem_desconto` no topo e uma opção sem desconto próprio
- **ENTÃO** essa opção usará o desconto do topo; opções com desconto próprio usarão o seu

#### Cenário: Independe da tabela da marca
- **QUANDO** a marca do produto não tiver `Parcelamento` para a quantidade de parcelas enviada, ou não tiver nenhum
- **ENTÃO** a simulação livre calcula com os juros e o desconto enviados

### Requirement: Entrada abaixo da mínima permitida com aviso
A simulação livre MUST aceitar entrada menor que `entrada_cliente` do produto e MUST sinalizar isso em
`entrada_abaixo_da_minima` e em `avisos`, na resposta JSON e no PDF. A regra da venda (que recusa essa
entrada) MUST continuar igual.

#### Cenário: Entrada abaixo da mínima
- **QUANDO** a entrada enviada for menor que a entrada mínima do produto
- **ENTÃO** a resposta será 200 com `entrada_abaixo_da_minima: true` e um aviso com os dois valores

#### Cenário: Entrada cobre o valor todo
- **QUANDO** a entrada for igual ao valor
- **ENTÃO** as opções terão valores zerados e `avisos` dirá que não há valor a financiar

### Requirement: Validação da simulação livre
A API MUST recusar com 400 (contrato de erro do backoffice, com `campos`): valor ausente (sem valor no
cadastro) ou fora de 0,01–99.999.999,99; entrada negativa ou maior que o valor; lista de parcelamentos
vazia ou com mais de 12 itens; `qtd_vezes` fora de 1–48; juros fora de 0–999,99; desconto fora de 0–100.
Erros de um item MUST vir como `parcelamentos[<índice>].<campo>`.

#### Cenário: Zero parcelas
- **QUANDO** um item tiver `qtd_vezes: 0`
- **ENTÃO** a resposta será 400 com `campos["parcelamentos[0].qtd_vezes"]`, sem divisão por zero

#### Cenário: Valor negativo
- **QUANDO** `valor` for negativo ou zero
- **ENTÃO** a resposta será 400 com `campos.valor`

### Requirement: Autorização por loja na simulação livre
Os endpoints de simulação livre MUST exigir `produtos.view_produto` e MUST só aceitar produtos visíveis
para o usuário nas lojas efetivas da requisição, conferidas no servidor (a loja em `X-Loja` não concede
acesso por si só).

#### Cenário: Usuário comum da loja
- **QUANDO** um usuário vinculado à loja A simular um produto permitido para a loja A
- **ENTÃO** receberá 200

#### Cenário: Produto de outra loja
- **QUANDO** um usuário vinculado só à loja A simular um produto exclusivo da loja B ou bloqueado na A
- **ENTÃO** receberá 404

#### Cenário: Gerente
- **QUANDO** um gerente da loja B simular um produto exclusivo da loja B
- **ENTÃO** receberá 200

#### Cenário: Administrador global
- **QUANDO** um usuário com acesso global, sem loja escolhida, simular qualquer produto visível
- **ENTÃO** receberá 200

#### Cenário: Sem permissão
- **QUANDO** um usuário sem `produtos.view_produto` chamar a simulação livre ou o PDF
- **ENTÃO** receberá 403

### Requirement: PDF da simulação livre
A API MUST oferecer `POST /api/bo/v1/catalogo/produtos/{id}/simulacao-livre/pdf/` com o mesmo corpo,
validações e autorização da simulação livre, devolvendo `application/pdf` no estilo dos relatórios do
catálogo, com o produto, os parâmetros usados (valor, entrada, entrada mínima), os avisos e todas as
opções. O PDF MUST NOT conter dado de cliente e MUST carregar recursos só dos arquivos estáticos locais.

#### Cenário: Gerar PDF com várias opções
- **QUANDO** o usuário pedir o PDF de uma simulação com três parcelamentos
- **ENTÃO** a resposta será 200, `application/pdf`, com as três opções e os parâmetros

#### Cenário: Erro de validação no PDF
- **QUANDO** o corpo do PDF for inválido
- **ENTÃO** a resposta será 400 em JSON, no contrato de erro

### Requirement: Contrato existente preservado
`GET produtos/{id}/simulacao/`, o campo `simulacao` do detalhe e a geração da venda MUST manter
contrato e resultados.

#### Cenário: Simulação pela tabela da marca
- **QUANDO** o detalhe do produto for consultado
- **ENTÃO** `simulacao` seguirá usando `Parcelamento` da marca e recusando entrada abaixo da mínima, como antes

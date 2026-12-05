# Delta da especificação

## Purpose

Define a escolha de uma opção de preço do produto na solicitação de crédito, a trava da entrada mínima
no servidor e o uso da opção escolhida na geração da venda (fluxo por análise de crédito), nas
simulações e no PDF da proposta comercial.

## ADDED Requirements

### Requirement: Solicitação guarda a opção e os valores congelados
Ao criar uma solicitação, ou ao editá-la alterando produto ou opção, o servidor MUST gravar na análise a
opção escolhida (`opcao_preco`) e copiar dela `valor_produto` e `entrada_minima`. Leituras de preço e
entrada mínima da análise MUST usar esses valores congelados; análise sem valores congelados (anterior a
esta mudança) MUST usar `Produto.valor` e `Produto.entrada_cliente`, como hoje. A opção referenciada por
uma análise MUST NOT poder ser apagada.

#### Cenário: Preço editado depois da solicitação
- **QUANDO** uma solicitação for criada com a opção 1300/550 e depois o catálogo mudar essa opção para 1350/550
- **ENTÃO** a solicitação continuará com preço 1300 e a venda gerada dela usará 1300

#### Cenário: Solicitação antiga
- **QUANDO** uma solicitação criada antes desta mudança gerar a venda
- **ENTÃO** preço e entrada mínima virão do produto, com o mesmo resultado de hoje

### Requirement: Opção escolhida na API do vendedor
`POST /api/solicitacoes/` e `PATCH /api/solicitacoes/{id}/` MUST aceitar `opcao_preco` opcional. A
opção MUST pertencer ao produto da solicitação e estar ativa; na edição, a opção já gravada MUST ser
aceita mesmo inativa se não mudou. Sem `opcao_preco`, com produto novo ou alterado, MUST valer a opção
principal; sem `opcao_preco` e com produto inalterado, a opção gravada MUST ser mantida. Produto sem
opção ativa MUST ser recusado na criação. Erros MUST vir em `errors.analise_credito.opcao_preco`.
Depois da venda gerada, alterar `opcao_preco` MUST resultar em 403, como os demais campos da aba Produto.
A resposta da análise MUST trazer `opcao_preco`, `valor_produto` e `entrada_minima`.

#### Cenário: Front novo escolhe a segunda opção
- **QUANDO** o vendedor enviar `produto` e `opcao_preco` da opção 1300/550
- **ENTÃO** a análise gravará a opção, `valor_produto` 1300 e `entrada_minima` 550

#### Cenário: Front antigo sem opção
- **QUANDO** um cliente antigo enviar só `produto` de um produto com três opções
- **ENTÃO** a análise usará a opção principal, cujo preço é o `valor` que esse cliente exibe

#### Cenário: Opção de outro produto ou inativa
- **QUANDO** `opcao_preco` for de outro produto ou estiver inativa
- **ENTÃO** a resposta será 400 em `errors.analise_credito.opcao_preco` e nada será gravado

#### Cenário: Produto sem opção
- **QUANDO** o produto não tiver opção ativa
- **ENTÃO** a criação será recusada com 400 em `errors.analise_credito.produto`
- **E** o produto não aparecerá em `GET /api/produtos/` para a loja

#### Cenário: Escopo de loja
- **QUANDO** um usuário comum ou gerente criar solicitação para uma loja da qual não é usuário nem gerente, ou com produto fora de `Loja.produtos_permitidos_qs()`
- **ENTÃO** a resposta será 400 como hoje, independentemente da opção enviada
- **E** o administrador com `vendas.can_view_all_stores` seguirá a exceção global atual

### Requirement: Trava da entrada mínima no servidor
A criação e a edição da solicitação (API do vendedor e edição do analista no backoffice), o PDF da
proposta e a geração da venda MUST recusar entrada informada menor que a `entrada_minima` da opção ou
maior que o seu `valor`. Entrada maior que a mínima e até o valor MUST ser aceita. Na edição, a checagem
MUST rodar quando produto, opção ou entrada mudarem. Erros da solicitação MUST vir em
`errors.analise_credito.entrada_informada`.

#### Cenário: Entrada abaixo da mínima da opção
- **QUANDO** o vendedor escolher a opção 1300/550 e enviar entrada 500
- **ENTÃO** a resposta será 400 em `errors.analise_credito.entrada_informada` citando o mínimo de R$ 550,00

#### Cenário: Entrada acima da mínima
- **QUANDO** o vendedor escolher a opção 1300/550 e enviar entrada 700
- **ENTÃO** a solicitação será criada com entrada 700

#### Cenário: Edição de outro campo em solicitação antiga
- **QUANDO** uma solicitação antiga com entrada abaixo do mínimo atual for editada só no telefone
- **ENTÃO** a edição será aceita

### Requirement: Venda gerada pela opção escolhida
No fluxo por análise de crédito, a geração da venda (tela e API) MUST calcular com o preço e a entrada
mínima congelados na análise: `entrada = entrada_informada ou entrada_minima`,
`valor_financiado = valor_produto − entrada`,
`valor_credfacil = valor_financiado × (1 + porcentagem_juros/100)` com `porcentagem_juros` e
`porcentagem_desconto` do `Parcelamento(marca do produto, numero_parcelas)`, `repasse_logista =
valor_financiado` (zero no comodato). A primeira parcela, o calendário e a geração das parcelas MUST
seguir iguais. O recálculo do repasse no comodato e o recálculo da edição de pagamentos de uma venda
gerada por análise MUST usar o preço da análise. O fluxo de venda manual MUST NOT mudar.

#### Cenário: Venda com a terceira opção
- **QUANDO** a análise tiver a opção 1400/750, entrada 750, 10 parcelas e o `Parcelamento` da marca para 10x tiver juros de 50%
- **ENTÃO** a venda terá ENTRADA 750, IPX 975,00 em 10 parcelas e repasse ao logista 650,00

#### Cenário: Comodato desligado depois
- **QUANDO** o comodato for desligado numa venda gerada da opção 1300/550 com entrada 550
- **ENTÃO** o repasse voltará a 750, calculado com o preço da análise e não com o `Produto.valor`

#### Cenário: Marca sem parcelamento
- **QUANDO** não existir `Parcelamento` para a marca e o número de parcelas
- **ENTÃO** a geração da venda será abortada como hoje

### Requirement: Opção na tela do analista (backoffice)
A API de crédito do backoffice MUST exibir na lista e no detalhe da solicitação o preço e a entrada
mínima da análise, MUST calcular a simulação de parcelamento da solicitação com eles, MUST oferecer nas
opções de edição as opções de preço de cada produto (ativas e a gravada) e MUST aceitar `opcao_preco` na
edição com as mesmas regras da API do vendedor.

#### Cenário: Analista troca a opção
- **QUANDO** o analista editar uma solicitação sem venda de 1200/350 para 1400/750
- **ENTÃO** a análise gravará a nova opção e os novos valores congelados
- **E** a simulação de parcelamento mostrará valores calculados com 1400/750

### Requirement: Opção na proposta comercial em PDF
`POST /api/solicitacoes/proposta-pdf/` MUST aceitar `opcao_preco` opcional (ausente: opção principal),
MUST exigir que ela seja ativa e do produto (400 em `errors.opcao_preco`) e MUST calcular preço, entrada,
total financiado e parcelas com a opção, pela mesma regra da geração da venda. Nada MUST ser gravado.

#### Cenário: PDF da segunda opção
- **QUANDO** o vendedor pedir o PDF com a opção 1300/550, sem entrada, em 10x
- **ENTÃO** o PDF mostrará preço R$ 1.300,00 e entrada R$ 550,00

#### Cenário: Corpo antigo
- **QUANDO** o corpo trouxer só `produto`, `numero_parcelas` e `entrada`
- **ENTÃO** o PDF usará a opção principal, como o `valor` exibido hoje

### Requirement: Escolha da opção no front do vendedor
Na Nova solicitação (etapa Produto) cada aparelho MUST aparecer uma vez. Escolhido o aparelho, as
opções ativas MUST aparecer como cartões selecionáveis com preço e entrada mínima. Com uma opção só, ela
MUST vir selecionada. Escolher um cartão MUST preencher a entrada com a mínima da opção; a entrada MUST
poder ser aumentada até o preço e MUST bloquear o avanço abaixo da mínima. A simulação na tela MUST usar
o preço e a mínima da opção. A criação e o PDF MUST enviar `opcao_preco`.

#### Cenário: Aparelho com três opções
- **QUANDO** o vendedor escolher um aparelho com três opções
- **ENTÃO** verá três cartões e nenhum estará selecionado até ele clicar
- **E** "Próximo" ficará bloqueado enquanto nenhuma opção estiver escolhida

#### Cenário: Rascunho com opção removida
- **QUANDO** o rascunho guardado tiver uma opção que não está mais ativa
- **ENTÃO** a escolha será limpa e o vendedor verá um aviso para escolher de novo

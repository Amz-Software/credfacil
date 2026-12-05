# Delta da especificação

## Purpose

Define as opções de preço de um produto (valor de venda + entrada mínima, N por produto), o repasse
calculado de cada opção, a migração dos produtos atuais e a compatibilidade dos campos `valor` e
`entrada_cliente` do produto.

## ADDED Requirements

### Requirement: Produto com N opções de preço
O sistema MUST permitir que um produto tenha zero ou mais opções de preço, cada uma com `valor` (preço de
venda, maior que zero), `entrada_minima` (de zero até o `valor`), `ordem` e `ativo`. Entre as opções
ativas de um mesmo produto MUST NOT haver dois pares `(valor, entrada_minima)` iguais. A opção principal
MUST ser a primeira ativa pela `ordem`.

#### Cenário: Cadastro com três opções
- **QUANDO** o usuário do backoffice salvar um produto com as linhas 1200/350, 1300/550 e 1400/750
- **ENTÃO** o produto terá três opções ativas nessa ordem
- **E** a opção principal será 1200/350

#### Cenário: Entrada mínima maior que o valor
- **QUANDO** uma linha tiver entrada mínima 1500 e valor 1400
- **ENTÃO** a resposta será 400 com `campos["opcoes_preco.<i>.entrada_minima"]` e nada será gravado

#### Cenário: Par repetido
- **QUANDO** duas linhas ativas do mesmo produto tiverem o mesmo valor e a mesma entrada mínima
- **ENTÃO** a resposta será 400 apontando a linha repetida

### Requirement: Repasse calculado por opção
O backoffice MUST exibir, para cada opção, `repasse = valor − entrada_minima`, calculado na leitura e
MUST NOT gravá-lo nem aceitá-lo como entrada. O repasse da venda MUST continuar sendo
`preço da opção − entrada efetiva` (zero no comodato).

#### Cenário: Repasse na leitura
- **QUANDO** o detalhe de um produto com a opção 1300/550 for lido no backoffice
- **ENTÃO** a opção trará `repasse: "750.00"`

#### Cenário: Repasse enviado é ignorado
- **QUANDO** o corpo de gravação trouxer `repasse` numa linha
- **ENTÃO** o campo será ignorado e o repasse continuará sendo o calculado

### Requirement: Gravação da lista de opções no backoffice
`POST /api/bo/v1/catalogo/produtos/` e `PATCH /api/bo/v1/catalogo/produtos/{id}/` MUST aceitar
`opcoes_preco` como a lista completa das opções do produto: linha com `id` edita a opção, linha sem `id`
cria, e opção do produto ausente da lista MUST ser desativada se alguma solicitação a referencia ou
apagada se nenhuma referencia. A ordem MUST ser a posição na lista. A gravação MUST ser atômica.
Enviar `opcoes_preco` junto com `valor` ou `entrada_cliente` MUST resultar em 400. As permissões e o
escopo de loja MUST ser os mesmos da edição de produto atual.

#### Cenário: Remover opção usada por solicitação
- **QUANDO** o usuário salvar o produto sem a opção 1300/550 e existir solicitação com essa opção
- **ENTÃO** a opção ficará inativa, não aparecerá mais para o vendedor
- **E** a solicitação continuará com o preço 1300 e a entrada mínima 550

#### Cenário: Remover opção nunca usada
- **QUANDO** o usuário salvar o produto sem uma opção que nenhuma solicitação usa
- **ENTÃO** a opção será apagada

#### Cenário: Opção de outro produto
- **QUANDO** uma linha trouxer o `id` de uma opção de outro produto
- **ENTÃO** a resposta será 400 e nada será gravado

#### Cenário: Usuário comum, gerente e administrador
- **QUANDO** um usuário comum ou gerente sem permissão de alterar produto tentar gravar opções
- **ENTÃO** a resposta será 403
- **E** um usuário com a permissão só alterará produto visível nas lojas efetivas da requisição (fora disso, 404)
- **E** o administrador com acesso global alterará qualquer produto

### Requirement: Campos atuais do produto como espelho da principal
`Produto.valor` e `Produto.entrada_cliente` MUST continuar existindo e MUST refletir a opção principal
depois de qualquer gravação de opções. Gravações que enviem só `valor`/`entrada_cliente` (API do vendedor
`/api/produtos/`, tela Django de produto, corpo antigo do backoffice) MUST atualizar a opção principal,
criando-a se não existir. Nenhum cálculo de venda, proposta ou simulação MUST ler o espelho quando houver
opção disponível.

#### Cenário: Cliente antigo edita o valor
- **QUANDO** um cliente enviar `PATCH /api/produtos/{id}/` com `valor` 1250 para um produto de três opções
- **ENTÃO** a opção principal passará a valer 1250 e `Produto.valor` também
- **E** as outras opções não mudarão

#### Cenário: Reordenar muda a principal
- **QUANDO** o usuário mover 1300/550 para a primeira posição
- **ENTÃO** `Produto.valor` e `Produto.entrada_cliente` passarão a 1300 e 550

### Requirement: Migração dos produtos atuais
A migração MUST criar, para cada produto com `valor` maior que zero, uma opção ativa de ordem 1 com o
`valor` e a `entrada_cliente` atuais, e MUST ser reversível. Produto sem valor MUST ficar sem opção.
Produtos duplicados MUST NOT ser mesclados.

#### Cenário: Produto existente
- **QUANDO** a migração rodar sobre um produto com valor 1200 e entrada 400
- **ENTÃO** o produto terá uma opção 1200/400 e continuará sendo vendido com o mesmo preço e piso

#### Cenário: Dois cadastros do mesmo aparelho
- **QUANDO** houver dois produtos do mesmo modelo com entradas 400 e 600
- **ENTÃO** cada um terá a sua opção única e ambos continuarão na lista, como hoje

### Requirement: Leitura das opções nas APIs e PDFs do catálogo
A lista e o detalhe do catálogo do backoffice MUST trazer `opcoes_preco` (`id`, `valor`,
`entrada_minima`, `repasse`, `ordem`, `ativo`). A API do vendedor MUST trazer em `/api/produtos/` só as
opções ativas, em ordem, sem `repasse`. O relatório PDF de produtos MUST listar as opções de cada
produto. A simulação do catálogo (`simulacao` do detalhe, `GET simulacao/`, `POST simulacao-livre/` e o
PDF da simulação) MUST aceitar `opcao` e usar o valor e a entrada mínima dela, com a principal como padrão.

#### Cenário: Simulação por opção
- **QUANDO** o usuário pedir `GET produtos/{id}/simulacao/?opcao=<id da 1300/550>`
- **ENTÃO** as opções de parcelamento serão calculadas com valor 1300 e entrada 550, com juros e desconto do `Parcelamento` da marca

#### Cenário: Opção que não é do produto
- **QUANDO** `opcao` não pertencer ao produto
- **ENTÃO** a resposta será 400 com `campos.opcao`

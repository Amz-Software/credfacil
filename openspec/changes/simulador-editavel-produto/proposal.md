# Proposta: Simulador de produto editável com PDF

## Por quê

A loja que usa o painel (backoffice) quer, a partir de um produto do catálogo, simular condições
diferentes das cadastradas para negociar com o cliente: outro valor, outra entrada, outros juros, outras
quantidades de parcelas e outro desconto, e entregar essa simulação em PDF. Hoje a simulação do
catálogo (`GET catalogo/produtos/{id}/simulacao/`) só aceita a entrada, usa obrigatoriamente a tabela
`Parcelamento` da marca e recusa entrada abaixo da mínima do produto. Não há PDF da simulação.

O dono do sistema decidiu:

1. São editáveis: valor do produto, entrada, juros, quantidade de parcelas e desconto. A simulação pode
   ser exportada em PDF.
2. Entrada abaixo da mínima do produto é permitida, com aviso na tela e no PDF.
3. A simulação editada **não é salva**: nenhuma escrita em produto, estoque, venda ou qualquer tabela.
4. Vários parcelamentos de uma vez: o usuário adiciona quantas opções quiser (ex.: 2x, 7x e 10x), cada
   uma com juros e desconto próprios. A simulação calcula todas e o PDF mostra todas, com os parâmetros
   usados. A tabela `Parcelamento` da marca serve só de sugestão inicial.
5. Botão "Simular" na listagem de produtos (ação por linha) e no detalhe do produto, abrindo o mesmo
   simulador já preenchido com os dados do produto (front, PR separado).

## O que muda

- **API REST do backoffice (`/api/bo/v1/catalogo/`)**, dois endpoints novos, só de cálculo:
  - `POST produtos/{id}/simulacao-livre/`: recebe `valor`, `entrada`, `porcentagem_desconto` (padrão das
    opções) e `parcelamentos: [{qtd_vezes, porcentagem_juros, porcentagem_desconto}]`; devolve as opções
    calculadas e `avisos` (entrada abaixo da mínima, entrada que cobre o valor todo).
  - `POST produtos/{id}/simulacao-livre/pdf/`: mesmo corpo, devolve `application/pdf` com o mesmo estilo
    dos PDFs do catálogo (`components/report_base.html`), via `backoffice_api/catalogo/pdf.py`.
- **Regra de cálculo**: a conta `(valor − entrada) × (1 + juros/100)` é extraída de
  `vendas.services.venda.calcular_valores_venda` para uma função pura `calcular_financiamento`, usada pela
  geração da venda (sem mudar resultado) e pela simulação livre. Assim a simulação não diverge da venda.
- Os endpoints e o cálculo atuais (`GET produtos/{id}/simulacao/`, `simulacao` no detalhe, geração da
  venda) **não mudam de contrato nem de comportamento**.
- `backoffice_api/catalogo/CONTRATO.md` documenta os dois endpoints.

Fluxos afetados: só a API REST do backoffice (catálogo). Interface web Django, API do vendedor (`/api/`)
e WebSocket: sem mudança. Fluxo de venda manual e fluxo por análise de crédito: sem mudança de regra;
a geração da venda por análise passa a chamar a função extraída (refatoração sem efeito observável).

## Capacidades

### Novas capacidades
- `catalogo-simulacao-livre`: simulação de financiamento de um produto com parâmetros editáveis e vários
  parcelamentos, sem persistência, com exportação em PDF.

### Capacidades modificadas
- Nenhuma (a simulação pela tabela da marca continua igual).

## Impacto

- **Backend**: `backoffice_api/catalogo/{servicos.py, serializers.py, views/produtos.py, pdf.py, CONTRATO.md}`,
  template novo `produtos/templates/produtos/simulacao_pdf.html`, `vendas/services/venda.py` (extração
  da conta), testes em `backoffice_api/catalogo/tests/`.
- **Payloads**: só aditivos (endpoints novos). Nenhuma resposta existente muda; consumidores atuais
  (SPA do backoffice, SPA do vendedor) não são afetados.
- **Permissões**: `produtos.view_produto` (a mesma da simulação atual) e o produto precisa estar visível
  para o usuário nas lojas efetivas da requisição (mesma regra do detalhe: fora do escopo = 404).
- **Sessões / banco / dependências**: sem mudança. Nenhuma migração.
- **Front (`credfacil-backoffice`, PR separado)**: botão "Simular" em `colunasProdutos.tsx` e em
  `ProdutoDetalhePage.tsx`; simulador editável (evolução de `SimulacaoProduto.tsx`) com lista de
  parcelamentos adicionáveis/removíveis, pré-preenchida com `simulacao.opcoes` do detalhe; botão "Gerar
  PDF" chamando o endpoint de PDF; exibição dos `avisos`.

## Premissas

- "Desconto" mantém o significado atual do sistema: `porcentagem_desconto` é o percentual gravado no
  pagamento IPX e aplicado na **quitação antecipada**; ele **não** reduz o valor da parcela. A simulação
  mostra o percentual por opção (como a simulação atual), sem recalcular o total com ele.
- `porcentagem_desconto` no topo do corpo é o padrão para as opções que não informarem o seu.
- `valor` e `entrada` são opcionais: ausentes, valem o valor e a entrada mínima do cadastro.
- Limites: até 12 opções por simulação; 1 a 120 parcelas por opção (o mesmo teto do cadastro de `Parcelamento`); juros de 0 a 999,99%; desconto de
  0 a 100%; valor de 0,01 a 99.999.999,99.
- Quem pode ver o produto pode simular (mesma permissão da simulação atual).

## Em aberto

- Se a simulação livre deve ficar atrás de uma permissão própria (ex.: só gerente pode mexer em juros).
  Hoje segue `produtos.view_produto`, igual à simulação existente.
- Se o PDF deve mostrar também o valor de quitação com o desconto (hoje mostra só o percentual).
- Se haverá limite de taxa (throttle) para geração de PDF; o relatório de produtos atual não tem.

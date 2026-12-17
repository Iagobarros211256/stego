# ADR-005: Chunking pela estrutura do documento, uma estratégia por tipo

**Status:** Reconstruído (revisar)

## Contexto

Os trechos recuperados vão inteiros para o prompt e são a unidade da
citação `[n]`. Um corte ruim separa a pergunta da resposta, ou uma
tabela do seu cabeçalho.

## Decisão

**Uma estratégia de chunking por tipo de documento**, cortando pelas
fronteiras do próprio documento. Para Markdown: por heading, depois por
parágrafo, entre 200 e 2400 caracteres (~4 caracteres por token em
português). Blocos de código cercados não contam como heading. O
`locator` de cada chunk guarda de onde ele veio (ex.: `## Instalação`).

## Justificativa

_A preencher pelo Iago._

## O que o código diz

> Janela deslizante de N tokens corta no meio da frase e da tabela; a
> estrutura do documento é a melhor fronteira disponível.
> — `chunkers/__init__.py`

> Sem isso, um comentário `# TODO` dentro de um bloco Python vira
> heading e parte o chunk no lugar errado. — `chunkers/__init__.py`

## Consequências

- Formato novo (PDF, conversas) precisa de parser **e** de chunker próprio
- O tamanho dos chunks varia; com 5 trechos, o prompt real ficou entre
  1037 e 2061 tokens (medição de 2026-12-15)

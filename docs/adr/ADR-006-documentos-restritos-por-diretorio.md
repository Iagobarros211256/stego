# ADR-006: Documentos restritos marcados pelo diretório

**Status:** Reconstruído (revisar)

## Contexto

Parte do acervo é sensível (finanças, documentos pessoais) e não deveria
aparecer numa resposta qualquer, mas ainda deve ser consultável quando
pedido de propósito.

## Decisão

**A sensibilidade vem do caminho.** Um documento é `restricted` se
algum diretório do caminho tiver o nome exato de um item de
`STEGO_RESTRICTED_DIRS` (padrão: `financeiro,financas,documentos-pessoais,pessoal`).
Restritos ficam fora da busca por padrão e só entram com
`--restricted` (CLI), "Incluir documentos restritos" (web) ou "Incluir restritos" (Gremlin).

## Justificativa

_A preencher pelo Iago._

## O que o código diz

> Casamento por nome de componente do caminho, não por substring, para
> que "financeiro" case mas "refinanceiramento" não. — `documents.py`

## Consequências

- Não exige marcar arquivo por arquivo: mover para a pasta certa basta
  (com reindexação)
- Restrito continua no índice em texto integral: a marcação protege
  contra resposta acidental, não contra quem tem o arquivo (SECURITY.md)
- Mudar a lista exige reindexar para remarcar os documentos

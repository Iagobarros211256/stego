# ADR-002: Índice num único arquivo SQLite com sqlite-vec e FTS5

**Status:** Reconstruído (revisar)

## Contexto

O índice precisa guardar documentos, chunks, um índice textual (BM25) e
um índice vetorial, ser consultado pelo servidor enquanto o indexador
escreve, e caber num PC doméstico sem serviço de banco rodando.

## Decisão

**Um único arquivo SQLite** (`~/.local/share/stego/index.sqlite`), com a
extensão `sqlite-vec` para os vetores e FTS5 para o texto. WAL para
leitor e escritor conviverem. Esquema versionado por `PRAGMA
user_version`, com migrações só de acréscimo (`migrations.py`).

## Justificativa

_A preencher pelo Iago._

## O que o código diz

> Um único arquivo SQLite carrega a extensão sqlite-vec e guarda tudo:
> documentos, chunks, índice textual e índice vetorial. — `db.py`

> WAL: leitor (servidor) e escritor (indexador) convivem sem se
> bloquear. — `db.py`

## Consequências

- Sem servidor de banco: backup e remoção são copiar ou apagar um arquivo
- O arquivo guarda o texto integral do acervo e é dado sensível (SECURITY.md)
- `chunks_vec` é tabela virtual e não participa de chave estrangeira: a
  remoção em cascata precisa de trigger (migração 2)
- As migrações só rodam no `stego init-db`; `ask` e `serve` recusam
  esquema atrasado

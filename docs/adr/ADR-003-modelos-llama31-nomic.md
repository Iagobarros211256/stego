# ADR-003: Modelos — llama3.1:8b para gerar, nomic-embed-text para embeddings

**Status:** Reconstruído (revisar)

## Contexto

Os dois modelos têm que caber juntos nos 8 GB da RX 580, responder em
português e, no caso do embedding, devolver vetores que aceitem corte de
dimensão (ADR-004).

## Decisão

- **Geração:** `llama3.1:8b`, com `num_ctx` 4096 e temperatura 0.1
- **Embeddings:** `nomic-embed-text` (768 dimensões, normalizados)
- Os dois configuráveis por `STEGO_GENERATE_MODEL` e `STEGO_EMBED_MODEL`

## Justificativa

_A preencher pelo Iago._

## O que o código diz

> Temperatura baixa por padrão: a tarefa é sintetizar trechos
> recuperados, não inventar (RF-04). — `ollama.py`

Medições de 2026-12-12 a 15, no hardware alvo: os dois residentes 100% na
GPU (4,5 GB + 0,3 GB); 52,8 tokens/s no `stego check`; maior prompt real
de 2061 tokens, metade do `num_ctx`.

## Consequências

- Um modelo de 8B segue regras de prompt de forma imperfeita (ADR-007)
- Trocar o modelo de embedding exige reindexar tudo: os vetores mudam
- Os dois ocupam ~4,8 GB de VRAM enquanto carregados (`STEGO_KEEP_ALIVE`)

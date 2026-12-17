# ADR-001: Backend de modelos — Ollama pela API nativa

**Status:** Reconstruído (revisar)

## Contexto

O Stego precisa de duas operações num modelo local: gerar embeddings em
lote (indexação e consulta) e gerar texto com streaming (resposta). A
máquina é uma RX 580 de 8 GB via Vulkan, sem ROCm e sem CUDA. O Ollama
oferece duas APIs: a nativa (`/api/embed`, `/api/generate`) e uma
compatível com a da OpenAI.

## Decisão

**Ollama, usando a API nativa.** `ollama.py` fala só com `/api/embed`
(lote nativo) e `/api/generate` (streaming NDJSON). Trocar o Ollama pelo
`llama-server` do llama.cpp é o caminho previsto se o backend mudar, e
as duas rotas continuam existindo lá.

## Justificativa

_A preencher pelo Iago._

## O que o código diz

> A API compatível com OpenAI existe, mas a nativa expõe o lote de
> embeddings de forma mais direta, e o ADR-001 já garante que trocar de
> backend (llama-server) mantém as duas rotas. — `ollama.py`

Hoje o código também depende de parâmetros por requisição da API
nativa: `num_ctx` e `keep_alive` nas `options`/corpo, e `format` (JSON
schema) no modo de recusa `json`.

## Consequências

- Um cliente HTTP só (`httpx`), sem SDK de terceiros
- `stego check` valida o serviço, os modelos e se estão na GPU
- Recursos só da API nativa (`keep_alive`, `format`) amarram o código ao
  Ollama; um backend novo precisa oferecer equivalentes

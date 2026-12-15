"""Configuracao central.

Tudo que e' ajustavel vive aqui, com sobrescrita por variavel de ambiente.
Os valores padrao vem direto dos ADRs do PRD.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Config:
    # --- Indice (ADR-002) ---
    db_path: Path = Path(_env("STEGO_DB", "~/.local/share/stego/index.sqlite")).expanduser()

    # --- Modelos (ADR-003) ---
    ollama_host: str = _env("STEGO_OLLAMA_HOST", "http://127.0.0.1:11434")
    embed_model: str = _env("STEGO_EMBED_MODEL", "nomic-embed-text")
    generate_model: str = _env("STEGO_GENERATE_MODEL", "llama3.1:8b")
    context_length: int = _env_int("STEGO_CONTEXT_LENGTH", 4096)
    # Quanto tempo o Ollama mantem os modelos carregados depois de cada
    # uso. O padrao dele e' 5 min: num uso esporadico (o Gremlin), quase
    # toda pergunta pegava o modelo frio e levava ~18 s. "-1" mantem para
    # sempre (ocupa ~4,8 GB de VRAM o tempo todo); "0" descarrega na hora.
    keep_alive: str = _env("STEGO_KEEP_ALIVE", "30m")
    # Como o modelo sinaliza que os trechos nao bastam (RF-04):
    # "marcador" (responde SEM_RESPOSTA) ou "json" (campo "recusa" num
    # JSON forcado por schema). Ver answer.py e scripts/medir_recusa.py.
    recusa_modo: str = _env("STEGO_RECUSA_MODO", "marcador")

    # --- Embeddings (ADR-004) ---
    # Dimensao nativa do nomic-embed-text.
    embed_dims_full: int = 768
    # Truncamento Matryoshka para o indice de busca.
    embed_dims_indexed: int = _env_int("STEGO_EMBED_DIMS", 256)

    # --- Busca (RF-03) ---
    candidates_per_branch: int = _env_int("STEGO_CANDIDATES", 50)
    rescore_top_n: int = _env_int("STEGO_RESCORE", 20)
    context_chunks: int = _env_int("STEGO_CONTEXT_CHUNKS", 5)
    # Constante do Reciprocal Rank Fusion. 60 e' o valor do paper original.
    rrf_k: int = _env_int("STEGO_RRF_K", 60)

    # --- Ingestao ---
    embed_batch_size: int = _env_int("STEGO_EMBED_BATCH", 32)

    # --- Servidor (RNF-01) ---
    host: str = "127.0.0.1"
    port: int = _env_int("STEGO_PORT", 8080)


CONFIG = Config()

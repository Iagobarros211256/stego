"""Mede se o prompt de cada pergunta cabe no num_ctx configurado.

Quando o prompt passa do num_ctx, o Ollama nao avisa quem chamou: ele
descarta o MEIO do prompt (guarda o comeco e o fim) e so registra
"truncating input prompt" no log dele. No prompt do Stego o meio sao
os trechos. E depois do corte o prompt_eval_count ja vem do prompt
cortado, entao o query_log sozinho nao mostra o estouro.

Este script mede o tamanho real: para cada pergunta, busca os trechos e
monta o prompt exatamente como o `ask` monta, e gera 1 token com um
num_ctx grande (16384 por padrao), onde nada e' cortado. O
prompt_eval_count dessa geracao e' o tamanho de verdade, que e'
comparado com STEGO_CONTEXT_LENGTH menos uma folga para a resposta.

Uso, com o .venv do Stego ativado:

    python scripts/medir_contexto.py                 # ultimas 30 perguntas do query_log
    python scripts/medir_contexto.py --ultimas 100
    python scripts/medir_contexto.py --perguntas minhas.txt   # uma por linha

Nao grava nada no query_log (usa a busca, nao o `ask`). Trocar o
num_ctx faz o Ollama recarregar o modelo: a medicao leva alguns
segundos a mais no comeco, e a primeira pergunta normal depois dela
tambem.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

from stego.answer import (
    SCHEMA_RESPOSTA,
    _validar_modo,
    build_prompt,
    system_prompt,
)
from stego.config import CONFIG
from stego.db import connect
from stego.ollama import GenerationStats, OllamaClient
from stego.search import search

# Quanto do contexto fica reservado para a resposta. O prompt pede duas a
# quatro frases; 512 tokens cobre isso com sobra, citacoes incluidas.
FOLGA_RESPOSTA = 512


def perguntas_do_log(conn, ultimas: int) -> list[tuple[str, bool]]:
    rows = conn.execute(
        """
        SELECT question, MAX(include_restricted) AS restricted, MAX(id) AS ultimo
        FROM query_log GROUP BY question ORDER BY ultimo DESC LIMIT ?
        """,
        (ultimas,),
    ).fetchall()
    return [(r["question"], bool(r["restricted"])) for r in rows]


def perguntas_do_arquivo(caminho: Path) -> list[tuple[str, bool]]:
    linhas = caminho.read_text(encoding="utf-8").splitlines()
    return [(l.strip(), False) for l in linhas if l.strip() and not l.startswith("#")]


def medir(conn, client, pergunta: str, restricted: bool, modo: str, ctx_medida: int):
    resultado = search(conn, pergunta, client, include_restricted=restricted)
    if not resultado.hits:
        return None, 0
    prompt = build_prompt(pergunta, resultado.hits, modo)
    extra = {"format": SCHEMA_RESPOSTA} if modo == "json" else {}
    stats = None
    for item in client.generate_stream(
        prompt, system=system_prompt(modo), num_ctx=ctx_medida, num_predict=1, **extra
    ):
        if isinstance(item, GenerationStats):
            stats = item
    return (stats.prompt_eval_count if stats else None), len(resultado.hits)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    fonte = parser.add_mutually_exclusive_group()
    fonte.add_argument("--ultimas", type=int, default=30,
                       help="quantas perguntas recentes do query_log (padrao 30)")
    fonte.add_argument("--perguntas", type=Path, help="arquivo com uma pergunta por linha")
    parser.add_argument("--ctx-medida", type=int, default=16384,
                        help="num_ctx usado so para medir, grande o bastante para nao cortar")
    parser.add_argument("--recusa", choices=["marcador", "json"], default=None)
    args = parser.parse_args()

    if not CONFIG.db_path.exists():
        sys.exit("indice nao existe. Rode: stego init-db")
    modo = _validar_modo(args.recusa or CONFIG.recusa_modo)
    limite = CONFIG.context_length - FOLGA_RESPOSTA

    conn = connect()
    perguntas = (perguntas_do_arquivo(args.perguntas) if args.perguntas
                 else perguntas_do_log(conn, args.ultimas))
    if not perguntas:
        sys.exit("nenhuma pergunta: o query_log esta vazio. Use --perguntas arquivo.txt")

    print(f"num_ctx configurado: {CONFIG.context_length} "
          f"(cabe se o prompt <= {limite}, deixando {FOLGA_RESPOSTA} para a resposta)\n")
    tamanhos = []
    with OllamaClient() as client:
        if not client.is_alive():
            sys.exit("ollama fora do ar")
        for pergunta, restricted in perguntas:
            tokens, n_hits = medir(conn, client, pergunta, restricted, modo, args.ctx_medida)
            if tokens is None:
                print(f"   -      sem trechos   {pergunta}")
                continue
            tamanhos.append(tokens)
            marca = "ok " if tokens <= limite else "ESTOURA" if tokens > CONFIG.context_length else "APERTADO"
            print(f"{marca:8} {tokens:5} tok ({tokens / CONFIG.context_length:4.0%})  "
                  f"{n_hits} trechos  {pergunta}")
    conn.close()

    if not tamanhos:
        return 0
    estouram = sum(t > CONFIG.context_length for t in tamanhos)
    apertados = sum(limite < t <= CONFIG.context_length for t in tamanhos)
    print(f"\n{len(tamanhos)} perguntas medidas: mediana {statistics.median(tamanhos):.0f} tok, "
          f"maior {max(tamanhos)} tok")
    print(f"  estouram o num_ctx (o meio do prompt e' cortado): {estouram}")
    print(f"  apertados (sobra menos de {FOLGA_RESPOSTA} para a resposta): {apertados}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

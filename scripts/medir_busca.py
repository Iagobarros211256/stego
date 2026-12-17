"""Mede a busca contra um gabarito: recall@1/5/20 e MRR por configuracao.

Compara, com as mesmas perguntas, quatro jeitos de ordenar os trechos:
so vetorial, so BM25, RRF, e RRF + rescore (o que o Stego usa hoje).
Mede so a busca: nao chama o modelo de resposta e nao grava no
query_log. Cada pergunta e' embedada uma vez.

Uso:

    uv run --extra dev python scripts/medir_busca.py perguntas.txt
    uv run --extra dev python scripts/medir_busca.py perguntas.txt --restritos

O arquivo e' o mesmo do medir_recusa.py; as perguntas "a" ganham uma
terceira coluna com o arquivo certo (ver src/stego/avaliacao.py):

    a | por que usar Ollama em vez de uma API de nuvem? | stego/docs/adr/ADR-001-backend-ollama-api-nativa.md

As perguntas "r" e as "a" sem arquivo sao ignoradas aqui.

Leitura: recall@5 e' o que importa para a resposta (sao os 5 trechos
que vao para o modelo); recall@20 e' o teto do rescore, que so reordena
os 20 finalistas do RRF — por isso "RRF" e "atual" tem o mesmo @20.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from stego.avaliacao import (
    KS,
    GabaritoInvalido,
    Medida,
    conferir_gabarito,
    ler_gabarito,
    medir,
    resumir,
)
from stego.config import CONFIG
from stego.db import connect
from stego.ollama import OllamaClient

ATUAL = "RRF + rescore (atual)"


def curto(caminho: str, partes: int = 3) -> str:
    return "/".join(caminho.split("/")[-partes:])


def mostrar_tabela(medidas: list[Medida]) -> None:
    resumos = resumir(medidas)
    n = resumos[0].n
    print(f"\n{n} perguntas com gabarito\n")
    cabecalho = f"{'configuracao':24}" + "".join(f"{'rec@' + str(k):>8}" for k in KS) + f"{'MRR':>8}"
    print(cabecalho)
    print("-" * len(cabecalho))
    for r in resumos:
        linha = f"{r.configuracao:24}" + "".join(f"{r.recall[k]:>8.2f}" for k in KS)
        print(linha + f"{r.mrr:>8.2f}")


def mostrar_perdidas(medidas: list[Medida], k: int = 5) -> None:
    atuais = [m for m in medidas if m.configuracao == ATUAL]
    perdidas = [m for m in atuais if m.recall(k) < 1.0]
    if not perdidas:
        print(f"\nNenhuma pergunta com arquivo esperado fora do top {k} na busca atual.")
        return
    print(f"\nFora do top {k} na busca atual ({len(perdidas)}):")
    for m in perdidas:
        pos = m.posicao
        onde = f"posicao {pos}" if pos else "nao apareceu"
        topo = curto(m.ranking[0]) if m.ranking else "-"
        print(f"  - {m.caso.pergunta}")
        print(f"      esperado: {'; '.join(m.caso.esperados)} ({onde})")
        print(f"      1o lugar: {topo}")
        # Qual configuracao teria achado? Ajuda a saber o que mexer.
        outras = [
            o.configuracao for o in medidas
            if o.caso is m.caso and o.configuracao != ATUAL and o.recall(k) == 1.0
        ]
        if outras:
            print(f"      no top {k} em: {', '.join(outras)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("perguntas", type=Path)
    parser.add_argument(
        "--restritos", action="store_true",
        help="inclui documentos restritos na busca (como o alternador da web)",
    )
    args = parser.parse_args()

    if not CONFIG.db_path.exists():
        sys.exit("indice nao existe. Rode: stego init-db")
    try:
        casos = ler_gabarito(args.perguntas.read_text(encoding="utf-8"), str(args.perguntas))
    except GabaritoInvalido as exc:
        sys.exit(str(exc))
    com_gabarito = [c for c in casos if c.esperados]
    if not com_gabarito:
        sys.exit(f"{args.perguntas}: nenhuma pergunta 'a' com arquivo esperado")

    conn = connect()
    erros, avisos = conferir_gabarito(conn, com_gabarito, args.restritos)
    for p in avisos:
        print(f"aviso: '{p.esperado}' {p.motivo} (pergunta: {p.pergunta})")
    if erros:
        for p in erros:
            print(f"erro: '{p.esperado}' {p.motivo} (pergunta: {p.pergunta})")
        sys.exit("corrija o gabarito: a busca nunca acharia esses arquivos")

    with OllamaClient() as client:
        if not client.is_alive():
            sys.exit("ollama fora do ar")
        medidas = medir(conn, com_gabarito, client, include_restricted=args.restritos)
    conn.close()

    ignoradas = len(casos) - len(com_gabarito)
    if ignoradas:
        print(f"({ignoradas} perguntas sem arquivo esperado ignoradas)")
    mostrar_tabela(medidas)
    mostrar_perdidas(medidas)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

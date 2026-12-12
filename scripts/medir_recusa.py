"""Mede como cada modo de recusa se sai com o modelo de verdade.

Roda as mesmas perguntas nos dois modos ("marcador" e "json") contra o
indice e o Ollama reais, e conta:

* recusas certas: deveria recusar e o Stego detectou a recusa;
* recusas perdidas: deveria recusar e passou como resposta normal (o
  caso do "Não há menção a você nos trechos");
* recusas falsas: deveria responder e o Stego marcou como recusa;
* quantas recusas vieram pelo sinal (marcador/JSON) e quantas so pela
  frase por extenso (a rede de seguranca).

Uso, com o .venv do Stego ativado:

    python scripts/medir_recusa.py scripts/perguntas_recusa.txt
    python scripts/medir_recusa.py perguntas.txt --modos json --repeticoes 3

Formato do arquivo de perguntas: uma por linha, "r | pergunta" para as
que o acervo NAO responde e "a | pergunta" para as que responde. Linhas
vazias e comecadas por # sao ignoradas.

Cada pergunta entra no query_log como uma consulta normal.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from stego.answer import MODOS_RECUSA, ask
from stego.config import CONFIG
from stego.db import connect
from stego.ollama import OllamaClient


@dataclass
class Caso:
    pergunta: str
    deve_recusar: bool


@dataclass
class Resultado:
    caso: Caso
    modo: str
    recusou: bool
    pelo_sinal: bool
    texto: str
    segundos: float

    @property
    def certo(self) -> bool:
        return self.recusou == self.caso.deve_recusar


def ler_casos(caminho: Path) -> list[Caso]:
    casos = []
    for numero, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), 1):
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        tipo, sep, pergunta = linha.partition("|")
        tipo = tipo.strip().lower()
        if not sep or tipo not in ("r", "a") or not pergunta.strip():
            sys.exit(f"{caminho}:{numero}: use 'r | pergunta' ou 'a | pergunta'")
        casos.append(Caso(pergunta.strip(), deve_recusar=tipo == "r"))
    if not casos:
        sys.exit(f"{caminho}: nenhuma pergunta")
    return casos


def medir(casos: list[Caso], modos: list[str], repeticoes: int) -> list[Resultado]:
    resultados = []
    conn = connect()
    with OllamaClient() as client:
        if not client.is_alive():
            sys.exit("ollama fora do ar")
        for modo in modos:
            for _ in range(repeticoes):
                for caso in casos:
                    inicio = time.monotonic()
                    resposta = ask(conn, caso.pergunta, client, recusa_modo=modo)
                    r = Resultado(
                        caso=caso,
                        modo=modo,
                        recusou=resposta.refused,
                        pelo_sinal=resposta.recusa_marcada,
                        texto=resposta.text,
                        segundos=time.monotonic() - inicio,
                    )
                    resultados.append(r)
                    mostrar(r)
    conn.close()
    return resultados


def mostrar(r: Resultado) -> None:
    marca = "ok " if r.certo else "ERRO"
    esperado = "recusar" if r.caso.deve_recusar else "responder"
    obtido = "recusou" if r.recusou else "respondeu"
    if r.recusou:
        obtido += " (sinal)" if r.pelo_sinal else " (frase)"
    resumo = " ".join(r.texto.split())[:90]
    print(f"[{r.modo:8}] {marca} devia {esperado:9} -> {obtido:18} {r.segundos:5.1f}s  {r.caso.pergunta}")
    if not r.certo:
        print(f"           resposta: {resumo}")


def resumir(resultados: list[Resultado], modos: list[str]) -> None:
    print("\nResumo")
    print(f"{'modo':10} {'certas':>7} {'perdidas':>9} {'falsas':>7} {'pelo sinal':>11} {'tempo medio':>12}")
    for modo in modos:
        rs = [r for r in resultados if r.modo == modo]
        devem = [r for r in rs if r.caso.deve_recusar]
        nao_devem = [r for r in rs if not r.caso.deve_recusar]
        certas = sum(r.recusou for r in devem)
        perdidas = len(devem) - certas
        falsas = sum(r.recusou for r in nao_devem)
        recusas = [r for r in rs if r.recusou]
        sinal = sum(r.pelo_sinal for r in recusas)
        medio = sum(r.segundos for r in rs) / len(rs)
        print(
            f"{modo:10} {certas:>3}/{len(devem):<3} {perdidas:>9} {falsas:>3}/{len(nao_devem):<3}"
            f" {sinal:>5}/{len(recusas):<5} {medio:>10.1f}s"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("perguntas", type=Path)
    parser.add_argument("--modos", nargs="+", choices=MODOS_RECUSA, default=list(MODOS_RECUSA))
    parser.add_argument(
        "--repeticoes", type=int, default=1,
        help="roda cada pergunta N vezes por modo (temperatura 0.1 ainda varia um pouco)",
    )
    args = parser.parse_args()

    if not CONFIG.db_path.exists():
        sys.exit("indice nao existe. Rode: stego init-db")
    casos = ler_casos(args.perguntas)
    resultados = medir(casos, args.modos, args.repeticoes)
    resumir(resultados, args.modos)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Avaliacao da busca contra um gabarito escrito a mao (RNF-05).

O gabarito e' o mesmo arquivo de perguntas do `scripts/medir_recusa.py`,
com uma terceira coluna opcional nas perguntas que o acervo responde:

    r | pergunta que o acervo NAO responde
    a | pergunta que o acervo responde | caminho/do/arquivo.md
    a | outra pergunta | notas/a.md; notas/b.md

O certo e' marcado por arquivo, nao por trecho: os ids dos trechos mudam
a cada reindexacao, o caminho nao. Um caminho relativo casa com qualquer
documento cujo caminho termine nele; um absoluto (ou com ~) casa exato.

As configuracoes comparadas usam as mesmas pecas do `search.py`. A
"atual" chama o proprio `search()`, para que a medicao nao se afaste do
que roda de verdade se a busca mudar.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .config import CONFIG
from .search import (
    reciprocal_rank_fusion,
    search,
    text_search,
    vector_search,
)

KS = (1, 5, 20)


@dataclass
class Caso:
    pergunta: str
    deve_recusar: bool
    esperados: list[str] = field(default_factory=list)


class GabaritoInvalido(ValueError):
    pass


def ler_gabarito(texto: str, origem: str = "gabarito") -> list[Caso]:
    casos = []
    for numero, linha in enumerate(texto.splitlines(), 1):
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        partes = [p.strip() for p in linha.split("|")]
        tipo = partes[0].lower()
        if len(partes) < 2 or tipo not in ("r", "a") or not partes[1]:
            raise GabaritoInvalido(
                f"{origem}:{numero}: use 'r | pergunta' ou 'a | pergunta | caminho'"
            )
        if len(partes) > 3:
            raise GabaritoInvalido(
                f"{origem}:{numero}: '|' a mais; separe varios caminhos com ';'"
            )
        esperados = []
        if len(partes) == 3:
            if tipo == "r":
                raise GabaritoInvalido(
                    f"{origem}:{numero}: pergunta 'r' nao tem arquivo certo"
                )
            esperados = [c.strip() for c in partes[2].split(";") if c.strip()]
        casos.append(Caso(partes[1], deve_recusar=tipo == "r", esperados=esperados))
    if not casos:
        raise GabaritoInvalido(f"{origem}: nenhuma pergunta")
    return casos


def casa(source_path: str, esperado: str) -> bool:
    if esperado.startswith(("/", "~")):
        return source_path == str(Path(esperado).expanduser().resolve())
    sufixo = esperado.strip("/")
    return source_path == sufixo or source_path.endswith("/" + sufixo)


@dataclass
class Problema:
    pergunta: str
    esperado: str
    motivo: str


def conferir_gabarito(
    conn: sqlite3.Connection, casos: list[Caso], include_restricted: bool
) -> tuple[list[Problema], list[Problema]]:
    """Devolve (erros, avisos) dos caminhos esperados contra o indice.

    Erro: caminho que nao casa com nenhum documento (erro de digitacao
    ou arquivo nao indexado) ou so com restritos sem --restritos — a
    busca nunca o encontraria e a medida sairia injusta.
    Aviso: caminho que casa com mais de um documento.
    """
    documentos = conn.execute("SELECT source_path, sensitivity FROM documents").fetchall()
    erros, avisos = [], []
    for caso in casos:
        for esperado in caso.esperados:
            achados = [d for d in documentos if casa(d["source_path"], esperado)]
            if not achados:
                erros.append(Problema(caso.pergunta, esperado, "nenhum documento indexado"))
                continue
            visiveis = [
                d for d in achados
                if include_restricted or d["sensitivity"] == "normal"
            ]
            if not visiveis:
                erros.append(Problema(
                    caso.pergunta, esperado, "so existe como restrito; rode com --restritos"
                ))
            elif len(achados) > 1:
                avisos.append(Problema(
                    caso.pergunta, esperado, f"casa com {len(achados)} documentos"
                ))
    return erros, avisos


class EmbedComCache:
    """Embeda cada pergunta uma vez so, mesmo com search() pedindo de novo."""

    def __init__(self, client):
        self._client = client
        self._cache: dict[str, list[float]] = {}

    def embed_one(self, text: str, model: str | None = None) -> list[float]:
        if text not in self._cache:
            self._cache[text] = self._client.embed_one(text, model)
        return self._cache[text]

    def __getattr__(self, nome):
        return getattr(self._client, nome)


Ranqueador = Callable[[sqlite3.Connection, str, EmbedComCache, bool], list[str]]


def _caminhos(conn: sqlite3.Connection, chunk_ids: list[int]) -> list[str]:
    if not chunk_ids:
        return []
    marcadores = ",".join("?" * len(chunk_ids))
    por_id = {
        r["id"]: r["source_path"]
        for r in conn.execute(
            f"SELECT c.id, d.source_path FROM chunks c "
            f"JOIN documents d ON d.id = c.document_id WHERE c.id IN ({marcadores})",
            chunk_ids,
        )
    }
    return [por_id[c] for c in chunk_ids if c in por_id]


def _so_vetorial(conn, pergunta, client, restritos):
    hits = vector_search(
        conn, client.embed_one(pergunta), CONFIG.candidates_per_branch, restritos
    )
    return _caminhos(conn, [cid for cid, _ in hits])


def _so_bm25(conn, pergunta, client, restritos):
    hits = text_search(conn, pergunta, CONFIG.candidates_per_branch, restritos)
    return _caminhos(conn, [cid for cid, _ in hits])


def _rrf(conn, pergunta, client, restritos):
    vec = vector_search(
        conn, client.embed_one(pergunta), CONFIG.candidates_per_branch, restritos
    )
    fts = text_search(conn, pergunta, CONFIG.candidates_per_branch, restritos)
    fundidos = reciprocal_rank_fusion(vec, fts)
    ordem = sorted(fundidos, key=lambda cid: -fundidos[cid][0])
    return _caminhos(conn, ordem)


def _atual(conn, pergunta, client, restritos):
    # limit=rescore_top_n: devolve todos os finalistas, nao so os 5 que
    # vao para o modelo, para o recall@20 fazer sentido.
    resultado = search(
        conn, pergunta, client, limit=CONFIG.rescore_top_n, include_restricted=restritos
    )
    return [h.source_path for h in resultado.hits]


CONFIGURACOES: dict[str, Ranqueador] = {
    "so vetorial": _so_vetorial,
    "so BM25": _so_bm25,
    "RRF": _rrf,
    "RRF + rescore (atual)": _atual,
}


def posicao(ranking: list[str], esperados: list[str]) -> int | None:
    """Posicao (1 = primeiro) do primeiro trecho de um arquivo esperado."""
    for i, caminho in enumerate(ranking, 1):
        if any(casa(caminho, e) for e in esperados):
            return i
    return None


def recall(ranking: list[str], esperados: list[str], k: int) -> float:
    """Fracao dos arquivos esperados com algum trecho entre os k primeiros."""
    topo = ranking[:k]
    achados = sum(any(casa(c, e) for c in topo) for e in esperados)
    return achados / len(esperados)


@dataclass
class Medida:
    caso: Caso
    configuracao: str
    ranking: list[str]

    @property
    def posicao(self) -> int | None:
        return posicao(self.ranking, self.caso.esperados)

    def recall(self, k: int) -> float:
        return recall(self.ranking, self.caso.esperados, k)

    @property
    def rr(self) -> float:
        p = self.posicao
        return 1.0 / p if p else 0.0


def medir(
    conn: sqlite3.Connection,
    casos: list[Caso],
    client,
    include_restricted: bool = False,
    configuracoes: dict[str, Ranqueador] | None = None,
) -> list[Medida]:
    configuracoes = configuracoes or CONFIGURACOES
    com_cache = EmbedComCache(client)
    medidas = []
    for caso in casos:
        if not caso.esperados:
            continue
        for nome, ranqueador in configuracoes.items():
            ranking = ranqueador(conn, caso.pergunta, com_cache, include_restricted)
            medidas.append(Medida(caso, nome, ranking))
    return medidas


@dataclass
class Resumo:
    configuracao: str
    n: int
    recall: dict[int, float]
    mrr: float


def resumir(medidas: list[Medida]) -> list[Resumo]:
    nomes = list(dict.fromkeys(m.configuracao for m in medidas))
    resumos = []
    for nome in nomes:
        ms = [m for m in medidas if m.configuracao == nome]
        resumos.append(Resumo(
            configuracao=nome,
            n=len(ms),
            recall={k: sum(m.recall(k) for m in ms) / len(ms) for k in KS},
            mrr=sum(m.rr for m in ms) / len(ms),
        ))
    return resumos

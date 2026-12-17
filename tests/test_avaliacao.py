"""Testes da avaliacao da busca (scripts/medir_busca.py)."""

from __future__ import annotations

import hashlib

import pytest

from stego.avaliacao import (
    CONFIGURACOES,
    Caso,
    EmbedComCache,
    GabaritoInvalido,
    casa,
    conferir_gabarito,
    ler_gabarito,
    medir,
    posicao,
    recall,
    resumir,
)
from stego.db import connect
from stego.indexer import index_directory
from stego.migrations import migrate


class BagOfWordsEmbedder:
    def __init__(self):
        self.chamadas = 0

    def is_alive(self):
        return True

    def _vector(self, texto):
        vetor = [0.0] * 768
        for palavra in texto.lower().split():
            indice = int(hashlib.sha256(palavra.encode()).hexdigest()[:8], 16) % 768
            vetor[indice] += 1.0
        norma = sum(v * v for v in vetor) ** 0.5
        return [v / norma for v in vetor] if norma else [0.01] * 768

    def embed(self, texts, model=None):
        return [self._vector(t) for t in texts]

    def embed_one(self, text, model=None):
        self.chamadas += 1
        return self._vector(text)


@pytest.fixture
def acervo(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    (corpus / "notas").mkdir(parents=True)
    (corpus / "notas" / "deploy.md").write_text(
        "# Deploy\n\n" + "O servidor de producao roda atras de nginx na porta 8080. " * 8
    )
    (corpus / "notas" / "pao.md").write_text(
        "# Receita de pao\n\n" + "Misture farinha fermento agua e sal na tigela. " * 8
    )
    (corpus / "outra").mkdir()
    (corpus / "outra" / "deploy.md").write_text(
        "# Deploy antigo\n\n" + "Rascunho velho sobre apache e cron. " * 8
    )
    restrito = corpus / "financeiro"
    restrito.mkdir()
    (restrito / "extrato.md").write_text(
        "# Extrato\n\n" + "Pagamento de aluguel no valor do contrato. " * 8
    )
    monkeypatch.setenv("STEGO_RESTRICTED_DIRS", str(restrito))

    conn = connect(tmp_path / "idx.sqlite")
    migrate(conn, verbose=False)
    embedder = BagOfWordsEmbedder()
    index_directory(conn, corpus, embedder)
    yield conn, embedder, corpus
    conn.close()


# --- Gabarito ---------------------------------------------------------------

def test_le_as_tres_formas_de_linha():
    casos = ler_gabarito(
        "# comentario\n"
        "r | capital da Mongolia?\n"
        "a | como e o deploy?\n"
        "a | qual a porta? | notas/deploy.md\n"
        "a | e o pao? | notas/pao.md; outra/deploy.md\n"
    )
    assert [c.deve_recusar for c in casos] == [True, False, False, False]
    assert casos[1].esperados == []
    assert casos[2].esperados == ["notas/deploy.md"]
    assert casos[3].esperados == ["notas/pao.md", "outra/deploy.md"]


@pytest.mark.parametrize("linha", [
    "x | pergunta",
    "a |",
    "a pergunta sem barra",
    "r | nao responde | notas/a.md",
    "a | p | a.md | b.md",
])
def test_rejeita_linha_mal_formada(linha):
    with pytest.raises(GabaritoInvalido):
        ler_gabarito(linha)


def test_rejeita_arquivo_sem_perguntas():
    with pytest.raises(GabaritoInvalido):
        ler_gabarito("# so comentario\n\n")


def test_caminho_relativo_casa_por_sufixo_de_componente():
    assert casa("/home/i/acervo/notas/deploy.md", "notas/deploy.md")
    assert casa("/home/i/acervo/notas/deploy.md", "deploy.md")
    # "ploy.md" nao e' um componente do caminho
    assert not casa("/home/i/acervo/notas/deploy.md", "ploy.md")
    assert not casa("/home/i/acervo/notas/deploy.md", "outra/deploy.md")


def test_caminho_absoluto_casa_exato(tmp_path):
    arquivo = tmp_path / "a.md"
    assert casa(str(arquivo.resolve()), str(arquivo))
    assert not casa(str(arquivo.resolve()) + ".bak", str(arquivo))


# --- Conferencia contra o indice --------------------------------------------

def test_confere_caminho_inexistente_e_ambiguo(acervo):
    conn, _, _ = acervo
    casos = [
        Caso("porta?", False, ["notas/deploy.md"]),
        Caso("x?", False, ["notas/naoexiste.md"]),
        Caso("deploy?", False, ["deploy.md"]),
    ]
    erros, avisos = conferir_gabarito(conn, casos, include_restricted=False)
    assert [e.esperado for e in erros] == ["notas/naoexiste.md"]
    assert [a.esperado for a in avisos] == ["deploy.md"]


def test_confere_restrito_sem_a_opcao(acervo):
    conn, _, _ = acervo
    casos = [Caso("aluguel?", False, ["financeiro/extrato.md"])]
    erros, _ = conferir_gabarito(conn, casos, include_restricted=False)
    assert len(erros) == 1 and "--restritos" in erros[0].motivo
    erros, _ = conferir_gabarito(conn, casos, include_restricted=True)
    assert erros == []


# --- Metricas ---------------------------------------------------------------

def test_posicao_e_recall_contam_trechos():
    ranking = ["/a/x.md", "/a/y.md", "/a/x.md", "/a/z.md"]
    assert posicao(ranking, ["y.md"]) == 2
    assert posicao(ranking, ["w.md"]) is None
    assert recall(ranking, ["y.md"], 1) == 0.0
    assert recall(ranking, ["y.md"], 2) == 1.0
    assert recall(ranking, ["y.md", "z.md"], 2) == 0.5
    assert recall(ranking, ["y.md", "z.md"], 4) == 1.0


def test_mede_as_quatro_configuracoes(acervo):
    conn, embedder, _ = acervo
    casos = [
        Caso("servidor producao nginx porta", False, ["notas/deploy.md"]),
        Caso("farinha fermento tigela", False, ["notas/pao.md"]),
        Caso("capital da Mongolia?", True),  # sem gabarito: ignorada
    ]
    medidas = medir(conn, casos, embedder)
    assert len(medidas) == 2 * len(CONFIGURACOES)

    resumos = {r.configuracao: r for r in resumir(medidas)}
    assert set(resumos) == set(CONFIGURACOES)
    for r in resumos.values():
        assert r.n == 2
        # Acervo pequeno e perguntas com as palavras do texto: todas acham.
        assert r.recall[1] == 1.0
        assert r.mrr == 1.0


def test_rrf_e_atual_tem_o_mesmo_recall_20(acervo):
    """O rescore so reordena os 20 finalistas do RRF."""
    conn, embedder, _ = acervo
    casos = [Caso("apache cron rascunho", False, ["outra/deploy.md"])]
    resumos = {r.configuracao: r for r in resumir(medir(conn, casos, embedder))}
    assert resumos["RRF"].recall[20] == resumos["RRF + rescore (atual)"].recall[20]


def test_restrito_fica_fora_sem_a_opcao(acervo):
    conn, embedder, _ = acervo
    casos = [Caso("aluguel contrato pagamento", False, ["financeiro/extrato.md"])]
    sem = resumir(medir(conn, casos, embedder, include_restricted=False))
    com = resumir(medir(conn, casos, embedder, include_restricted=True))
    assert all(r.recall[20] == 0.0 for r in sem)
    assert all(r.recall[1] == 1.0 for r in com)


def test_embeda_cada_pergunta_uma_vez(acervo):
    conn, embedder, _ = acervo
    antes = embedder.chamadas
    medir(conn, [Caso("servidor nginx", False, ["notas/deploy.md"])], embedder)
    assert embedder.chamadas - antes == 1


def test_cache_repassa_o_resto_do_cliente():
    embedder = BagOfWordsEmbedder()
    assert EmbedComCache(embedder).is_alive() is True

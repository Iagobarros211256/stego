"""Testes da geracao ancorada e do servidor web."""

from __future__ import annotations

import hashlib
import json

import pytest

from stego.answer import (
    MARCADOR_RECUSA,
    RECUSA,
    SCHEMA_RESPOSTA,
    Answer,
    ask,
    ask_stream,
    build_prompt,
    decodificar_json,
    filtrar_marcador,
)
from stego.db import connect
from stego.indexer import index_directory
from stego.migrations import migrate
from stego.config import CONFIG
from stego.ollama import GenerationStats
from stego.search import Hit


class FakeClient:
    """Embedder por saco de palavras + gerador roteirizado."""

    def __init__(self, resposta="A porta e' 8080 [1].", pedacos=None):
        self.resposta = resposta
        # Pedacos exatos do stream; sem isso, a resposta sai palavra a palavra.
        self.pedacos = pedacos
        self.prompts = []
        self.systems = []
        self.kwargs = []

    def is_alive(self):
        return True

    def _vector(self, texto):
        vetor = [0.0] * 768
        for palavra in texto.lower().split():
            i = int(hashlib.sha256(palavra.encode()).hexdigest()[:8], 16) % 768
            vetor[i] += 1.0
        n = sum(v * v for v in vetor) ** 0.5
        return [v / n for v in vetor] if n else [0.01] * 768

    def embed(self, texts, model=None):
        return [self._vector(t) for t in texts]

    def embed_one(self, text, model=None):
        return self._vector(text)

    def generate_stream(self, prompt, system=None, **kwargs):
        self.prompts.append(prompt)
        self.systems.append(system)
        self.kwargs.append(kwargs)
        pedacos = self.pedacos or [p + " " for p in self.resposta.split(" ")]
        yield from pedacos
        yield GenerationStats(
            eval_count=10, eval_duration_ns=500_000_000,
            prompt_eval_count=100, load_duration_ns=0,
        )


@pytest.fixture
def indexed(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "deploy.md").write_text(
        "# Deploy\n\n## Configuracao\n\n"
        + "A aplicacao escuta na porta 8080 por padrao no servidor. " * 8
    )
    conn = connect(tmp_path / "idx.sqlite")
    migrate(conn, verbose=False)
    index_directory(conn, corpus, FakeClient())
    yield conn
    conn.close()


# --- Prompt -----------------------------------------------------------------


def test_prompt_numera_trechos_e_cita_fontes():
    hits = [
        Hit(1, "conteudo um", "## A", "/tmp/a.md", "Doc A", "markdown", "normal"),
        Hit(2, "conteudo dois", "## B", "/tmp/b.md", "Doc B", "markdown", "normal"),
    ]
    prompt = build_prompt("pergunta?", hits)

    assert "[1] Fonte: Doc A — ## A" in prompt
    assert "[2] Fonte: Doc B — ## B" in prompt
    # a pergunta vem depois dos trechos
    assert prompt.index("Pergunta:") > prompt.index("conteudo dois")


def test_prompt_nao_vaza_caminho_absoluto_na_citacao():
    hit = Hit(1, "x", "## A", "/home/user/secreto/a.md", "Doc A", "markdown", "normal")
    assert "/home/user" not in build_prompt("q", [hit])


# --- Geracao ----------------------------------------------------------------


def test_ask_passa_o_system_prompt(indexed):
    cliente = FakeClient()
    ask(indexed, "qual a porta?", cliente)

    system = cliente.systems[0]
    assert "APENAS com base nos trechos" in system
    assert MARCADOR_RECUSA in system


def test_system_prompt_avisa_que_os_trechos_nao_sao_o_acervo_inteiro(indexed):
    # So garante que a regra chega ao modelo. Se o llama obedece, so da
    # para medir com o modelo de verdade.
    cliente = FakeClient()
    ask(indexed, "liste o que tem no meu acervo", cliente)

    system = cliente.systems[0]
    assert "nao o acervo inteiro" in system
    assert "stego status" in system


def test_prompt_cita_a_fonte_sem_titulo_duplicado(indexed):
    cliente = FakeClient()
    ask(indexed, "qual a porta?", cliente)

    prompt = cliente.prompts[0]
    assert "Fonte: Deploy > Configuracao" in prompt
    assert "Deploy — Deploy" not in prompt


def test_ask_devolve_texto_e_hits(indexed):
    resposta = ask(indexed, "qual a porta da aplicacao?", FakeClient())
    assert resposta.text
    assert resposta.hits
    assert not resposta.refused


def test_indice_vazio_recusa_sem_chamar_o_modelo(tmp_path):
    conn = connect(tmp_path / "vazio.sqlite")
    migrate(conn, verbose=False)
    cliente = FakeClient()

    resposta = ask(conn, "qualquer coisa", cliente)

    assert resposta.refused
    assert resposta.text == RECUSA
    assert cliente.prompts == []  # nao gastou geracao a toa
    conn.close()


def test_recusa_do_modelo_e_detectada(indexed):
    resposta = ask(indexed, "pergunta", FakeClient(resposta=RECUSA))
    assert resposta.refused


# --- Recusa: marcador (sinal principal) ----------------------------------------


def _tokens(conn, cliente):
    return [i for i in ask_stream(conn, "pergunta", cliente) if isinstance(i, str)]


def test_marcador_vira_a_frase_de_recusa(indexed):
    cliente = FakeClient(resposta=MARCADOR_RECUSA)
    assert _tokens(indexed, cliente) == [RECUSA]  # o marcador nunca aparece

    resposta = ask(indexed, "pergunta", FakeClient(resposta=MARCADOR_RECUSA))
    assert resposta.refused
    assert resposta.recusa_marcada
    assert resposta.text == RECUSA


def test_marcador_partido_em_pedacos(indexed):
    cliente = FakeClient(pedacos=["SEM", "_RES", "POS", "TA", "."])
    resposta = ask(indexed, "pergunta", cliente)
    assert resposta.recusa_marcada
    assert resposta.text == RECUSA


def test_recusa_marcada_e_registrada_com_a_frase(indexed):
    ask(indexed, "pergunta", FakeClient(resposta=MARCADOR_RECUSA))
    row = indexed.execute("SELECT answer FROM query_log").fetchone()
    assert row["answer"] == RECUSA


def test_indice_vazio_conta_como_recusa_marcada(tmp_path):
    conn = connect(tmp_path / "vazio.sqlite")
    migrate(conn, verbose=False)
    assert ask(conn, "qualquer coisa", FakeClient()).recusa_marcada
    conn.close()


def _filtrar(pedacos):
    return list(filtrar_marcador(pedacos))


def test_filtro_resposta_normal_passa_igual():
    assert _filtrar(["A ", "porta ", "e' 8080."]) == ["A ", "porta ", "e' 8080.", False]


def test_filtro_retem_so_enquanto_pode_ser_o_marcador():
    # "Sem" pode ser o comeco de SEM_RESPOSTA; "Sempre" ja nao e'.
    assert _filtrar(["Sem", "pre que ", "roda"]) == ["Sempre que ", "roda", False]


def test_filtro_ignora_espaco_antes_do_marcador():
    assert _filtrar(["\n", "  SEM_", "RESPOSTA"]) == [RECUSA, True]


def test_filtro_descarta_o_que_vem_depois_do_marcador():
    assert _filtrar(["SEM_RESPOSTA", " porque os trechos", " falam de outra coisa."]) == [
        RECUSA,
        True,
    ]


def test_filtro_aceita_marcador_em_minusculas():
    assert _filtrar(["sem_resposta"]) == [RECUSA, True]


def test_filtro_quase_marcador_no_fim_e_texto():
    assert _filtrar(["SEM_RES"]) == ["SEM_RES", False]


def test_filtro_resposta_vazia():
    assert _filtrar([]) == [False]
    assert _filtrar(["  ", "\n"]) == [False]


def test_filtro_repassa_as_estatisticas_na_ordem():
    stats = GenerationStats(
        eval_count=1, eval_duration_ns=1, prompt_eval_count=1, load_duration_ns=0
    )
    assert _filtrar(["SEM_RESPOSTA", stats]) == [RECUSA, stats, True]
    assert _filtrar(["Oi.", stats]) == ["Oi.", stats, False]


# --- Recusa: frase por extenso (rede de seguranca) ------------------------------


@pytest.mark.parametrize(
    "texto",
    [
        "Não encontrei isso no seu acervo.",  # o caso real: o llama pos o til
        "NAO ENCONTREI ISSO NO SEU ACERVO",
        "Desculpe, não encontrei isso no seu acervo.",
    ],
)
def test_recusa_por_extenso_com_ou_sem_acento(indexed, texto):
    resposta = ask(indexed, "pergunta", FakeClient(resposta=texto))
    assert resposta.refused
    assert not resposta.recusa_marcada


def test_resposta_normal_nao_e_recusa():
    resposta = Answer(text="Encontrei isso no seu acervo: porta 8080 [1].", hits=[], timings={})
    assert not resposta.refused


def test_stream_entrega_hits_antes_dos_tokens(indexed):
    ordem = []
    for item in ask_stream(indexed, "qual a porta?", FakeClient()):
        if isinstance(item, list):
            ordem.append("hits")
        elif isinstance(item, Answer):
            ordem.append("answer")
        else:
            ordem.append("token")

    assert ordem[0] == "hits"
    assert ordem[-1] == "answer"
    assert "token" in ordem


# --- Log --------------------------------------------------------------------


def test_consulta_e_registrada(indexed):
    ask(indexed, "qual a porta?", FakeClient())

    row = indexed.execute(
        "SELECT question, chunk_ids, timings, answer FROM query_log"
    ).fetchone()

    assert row["question"] == "qual a porta?"
    assert json.loads(row["chunk_ids"])
    assert "embed" in json.loads(row["timings"])
    assert row["answer"]


def test_recusa_tambem_e_registrada(tmp_path):
    conn = connect(tmp_path / "v.sqlite")
    migrate(conn, verbose=False)
    ask(conn, "nada", FakeClient())
    assert conn.execute("SELECT count(*) FROM query_log").fetchone()[0] == 1
    conn.close()


# --- Interface --------------------------------------------------------------


def test_html_nao_faz_requisicao_externa():
    from stego.web_ui import INDEX_HTML

    # RNF-01: a pagina nao pode buscar fonte, script ou estilo de fora.
    for proibido in ("http://", "https://", "//fonts.", "cdn."):
        assert proibido not in INDEX_HTML


def test_html_tem_os_elementos_que_o_js_procura():
    from stego.web_ui import INDEX_HTML

    for elemento_id in (
        "pergunta", "enviar", "restrito", "resposta", "fontes", "lista",
        "medidas", "erro", "vazio", "resumo", "modelo",
    ):
        assert f'id="{elemento_id}"' in INDEX_HTML


# --- Modo de recusa: prompt e escolha --------------------------------------------


HITS = [Hit(1, "conteudo", "## A", "/tmp/a.md", "Doc A", "markdown", "normal")]


def test_fecho_do_prompt_repete_a_regra_de_recusa():
    # Primeiro teste com o llama3.1:8b: so a regra do system nao bastou.
    assert build_prompt("p?", HITS).rstrip().endswith(f"escreva apenas {MARCADOR_RECUSA}.")
    assert '"recusa": true' in build_prompt("p?", HITS, "json").splitlines()[-1]


def test_modo_desconhecido_falha_cedo(indexed):
    with pytest.raises(ValueError):
        ask(indexed, "pergunta", FakeClient(), recusa_modo="telepatia")


def test_modo_marcador_nao_manda_schema(indexed):
    cliente = FakeClient()
    ask(indexed, "qual a porta?", cliente, recusa_modo="marcador")
    assert "format" not in cliente.kwargs[0]


JSON_NORMAL = (
    '{\n  "recusa": false,\n  "resposta": "A porta \\u00e9 8080 [1].\\n'
    'Com \\"aspas\\", barra \\\\ e emoji \\ud83d\\ude00."\n}'
)
TEXTO_NORMAL = 'A porta é 8080 [1].\nCom "aspas", barra \\ e emoji 😀.'
JSON_RECUSA = '{"recusa": true, "resposta": ""}'


def test_modo_json_manda_schema_e_regra(indexed):
    cliente = FakeClient(pedacos=[JSON_NORMAL])
    resposta = ask(indexed, "qual a porta?", cliente, recusa_modo="json")

    assert cliente.kwargs[0]["format"] == SCHEMA_RESPOSTA
    assert '"recusa"' in cliente.systems[0]
    assert MARCADOR_RECUSA not in cliente.systems[0]
    assert resposta.text == TEXTO_NORMAL
    assert not resposta.refused


def test_modo_json_recusa(indexed):
    cliente = FakeClient(pedacos=list(JSON_RECUSA))
    assert [i for i in ask_stream(indexed, "p", cliente, recusa_modo="json") if isinstance(i, str)] == [RECUSA]

    resposta = ask(indexed, "p", FakeClient(pedacos=[JSON_RECUSA]), recusa_modo="json")
    assert resposta.refused and resposta.recusa_marcada
    assert resposta.text == RECUSA


def test_modo_padrao_vem_da_config(indexed, monkeypatch):
    from stego import answer

    monkeypatch.setattr(answer, "CONFIG", answer.CONFIG.__class__(recusa_modo="json"))
    cliente = FakeClient(pedacos=[JSON_RECUSA])
    assert ask(indexed, "p", cliente).recusa_marcada
    assert cliente.kwargs[0]["format"] == SCHEMA_RESPOSTA


# --- Decodificador de JSON incremental -------------------------------------------


def _em_pedacos(texto, tamanho):
    return [texto[i : i + tamanho] for i in range(0, len(texto), tamanho)]


def _decodificar(pedacos):
    saida = list(decodificar_json(pedacos))
    textos = [i for i in saida if isinstance(i, str)]
    return textos, saida[-1]


@pytest.mark.parametrize("tamanho", range(1, 31))
def test_json_qualquer_corte_da_o_mesmo_texto(tamanho):
    # Cortes no meio de "\u00e9", do par do emoji, de "\\" e de "\"".
    textos, recusa = _decodificar(_em_pedacos(JSON_NORMAL, tamanho))
    assert "".join(textos) == TEXTO_NORMAL
    assert recusa is False


@pytest.mark.parametrize("tamanho", [1, 3, 7, 50])
def test_json_recusa_em_qualquer_corte(tamanho):
    assert _decodificar(_em_pedacos(JSON_RECUSA, tamanho)) == ([RECUSA], True)


def test_json_texto_sai_aos_poucos_com_recusa_primeiro():
    textos, _ = _decodificar(_em_pedacos(JSON_NORMAL, 5))
    assert len(textos) > 5  # streaming de verdade, nao tudo no fim


def test_json_resposta_antes_da_recusa_segura_e_acerta():
    normal = '{"resposta": "Oi [1].", "recusa": false}'
    recusa = '{"resposta": "nao sei", "recusa": true}'
    for tamanho in (1, 4, 100):
        assert _decodificar(_em_pedacos(normal, tamanho)) == (["Oi [1]."], False)
        assert _decodificar(_em_pedacos(recusa, tamanho)) == ([RECUSA], True)


def test_json_recusa_descarta_o_texto_que_vier():
    assert _decodificar(['{"recusa": true, "resposta": "explicacao"}']) == ([RECUSA], True)


def test_json_resposta_vazia_conta_como_recusa():
    assert _decodificar(['{"recusa": false, "resposta": ""}']) == ([RECUSA], True)


def test_json_citando_o_campo_recusa_nao_vira_recusa():
    texto = '{"resposta": "o campo \\"recusa\\": true aparece", "recusa": false}'
    assert _decodificar([texto]) == (['o campo "recusa": true aparece'], False)


def test_json_cortado_no_meio_vale_o_que_chegou():
    assert _decodificar(['{"recusa": false, "resposta": "começo da re']) == (["começo da re"], False)
    assert _decodificar(['{"resposta": "meio']) == (["meio"], False)


def test_json_repassa_as_estatisticas():
    stats = GenerationStats(eval_count=1, eval_duration_ns=1, prompt_eval_count=1, load_duration_ns=0)
    saida = list(decodificar_json([JSON_RECUSA, stats]))
    assert saida == [RECUSA, stats, True]


# --- query_log: tokens e recusa ----------------------------------------------------


class ClienteComStats(FakeClient):
    """FakeClient que termina com um GenerationStats, como o Ollama real."""

    def generate_stream(self, prompt, system=None, **kwargs):
        yield from super().generate_stream(prompt, system, **kwargs)
        yield GenerationStats(eval_count=12, eval_duration_ns=1, prompt_eval_count=3456,
                              load_duration_ns=0)


def _ultimo_log(conn):
    return conn.execute(
        "SELECT prompt_tokens, completion_tokens, num_ctx, refused FROM query_log "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()


def test_log_guarda_tokens_e_num_ctx(indexed):
    ask(indexed, "qual a porta?", ClienteComStats())
    row = _ultimo_log(indexed)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (3456, 12)
    assert row["num_ctx"] == CONFIG.context_length
    assert row["refused"] == 0


def test_log_guarda_a_recusa(indexed):
    ask(indexed, "p", ClienteComStats(resposta=MARCADOR_RECUSA))
    assert _ultimo_log(indexed)["refused"] == 1


def test_log_sem_geracao_fica_sem_tokens(tmp_path):
    conn = connect(tmp_path / "vazio.sqlite")
    migrate(conn, verbose=False)
    ask(conn, "qualquer coisa", FakeClient())
    row = _ultimo_log(conn)
    assert row["prompt_tokens"] is None and row["num_ctx"] is None
    assert row["refused"] == 1
    conn.close()

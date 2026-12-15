"""Geracao ancorada nos trechos recuperados (RF-04).

O modelo recebe so os trechos e a instrucao de responder a partir
deles. Quando os trechos nao contem a resposta, a recusa e' o
comportamento correto — nao uma falha.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .config import CONFIG
from .db import transaction
from .ollama import GenerationStats, OllamaClient
from .search import Hit, search

_SYSTEM_PROMPT = """Voce responde perguntas sobre o acervo pessoal do usuario.

Regras, sem excecao:
1. Responda APENAS com base nos trechos fornecidos. Nao use conhecimento proprio.
2. {regra_recusa}
3. Cite a fonte de cada afirmacao usando o numero do trecho, assim: [1], [2].
4. Seja breve. Duas a quatro frases na maioria dos casos.
5. Responda em portugues do Brasil.
6. Se os trechos se contradizem, aponte a contradicao em vez de escolher um lado.
7. Os trechos sao so os poucos mais parecidos com a pergunta, nao o acervo inteiro. Nunca diga que eles mostram tudo o que o acervo contem. Se pedirem uma visao geral do acervo (listar ou contar tudo), diga que voce so ve alguns trechos e sugira o comando `stego status`."""

RECUSA = "Nao encontrei isso no seu acervo."

# Como o modelo sinaliza que os trechos nao bastam. Um sinal fixo em vez
# da frase: a frase o modelo reescreve ("Não", com til; "Não há menção a
# isso nos trechos"), o sinal e' so comparar. Quem ve a resposta nunca ve
# o sinal: o Stego troca por RECUSA antes de repassar.
#
# * "marcador": o modelo responde SEM_RESPOSTA. Texto livre, entao o
#   modelo pode ignorar a regra e escrever a recusa do jeito dele.
# * "json": o Ollama forca um JSON com o campo "recusa" (SCHEMA_RESPOSTA).
#   O campo sempre existe; o que o modelo pode errar e' o valor dele.
#
# Os dois existem para serem comparados com o modelo de verdade:
# scripts/medir_recusa.py. O padrao vem de STEGO_RECUSA_MODO.
MODOS_RECUSA = ("marcador", "json")
MARCADOR_RECUSA = "SEM_RESPOSTA"

# "recusa" vem antes de "resposta" de proposito: com os dois obrigatorios,
# a gramatica do llama.cpp gera os campos nessa ordem, e o Stego sabe se
# e' recusa antes do texto comecar. Se vierem na outra ordem, o
# decodificador ainda acerta, so que segura o texto ate saber.
SCHEMA_RESPOSTA = {
    "type": "object",
    "properties": {
        "recusa": {"type": "boolean"},
        "resposta": {"type": "string"},
    },
    "required": ["recusa", "resposta"],
}

_REGRA_RECUSA = {
    "marcador": (
        f"Se os trechos nao contem a resposta, responda somente {MARCADOR_RECUSA}, "
        "sem nada antes nem depois. Nao tente adivinhar nem completar."
    ),
    "json": (
        'Responda sempre em JSON com dois campos: "recusa" e "resposta". Se os '
        'trechos nao contem a resposta, use "recusa": true e "resposta": "". Senao, '
        '"recusa": false e a resposta (com as citacoes) em "resposta". Nao tente '
        "adivinhar nem completar."
    ),
}

# Ultima linha do prompt, depois da pergunta. Modelos pequenos obedecem
# mais ao que leram por ultimo (ver build_prompt), entao a regra de
# recusa e' repetida aqui: no primeiro teste com o llama3.1:8b, so a
# regra 2 do system nao bastou e ele escreveu a recusa com as palavras
# dele ("Não há menção a você nos trechos").
_FECHO = {
    "marcador": (
        "Responda usando apenas os trechos acima, citando [numero]. "
        f"Se eles nao respondem a pergunta, escreva apenas {MARCADOR_RECUSA}."
    ),
    "json": (
        'Responda em JSON usando apenas os trechos acima, citando [numero] dentro de '
        '"resposta". Se eles nao respondem a pergunta, use "recusa": true.'
    ),
}


def _validar_modo(modo: str) -> str:
    if modo not in MODOS_RECUSA:
        raise ValueError(f"modo de recusa desconhecido: {modo!r} (use {MODOS_RECUSA})")
    return modo


def system_prompt(modo: str = "marcador") -> str:
    return _SYSTEM_PROMPT.format(regra_recusa=_REGRA_RECUSA[_validar_modo(modo)])


def _normalizar(texto: str) -> str:
    """Sem acento e sem caixa: "Não" e "NAO" viram "nao"."""
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).casefold()


@dataclass
class Answer:
    text: str
    hits: list[Hit]
    timings: dict[str, float]
    stats: GenerationStats | None = None
    # True quando o modelo usou o marcador, ou quando nem chegou a ser
    # chamado (indice sem trecho nenhum).
    recusa_marcada: bool = False

    @property
    def refused(self) -> bool:
        # O marcador e' o sinal principal. A frase escrita por extenso
        # fica como rede de seguranca: um modelo de 8B as vezes ignora a
        # regra e escreve a recusa do jeito dele, com ou sem acento, com
        # ou sem o ponto final.
        frase = _normalizar(RECUSA).rstrip(".")
        return self.recusa_marcada or frase in _normalizar(self.text)


def filtrar_marcador(
    stream: Iterable[str | GenerationStats],
) -> Iterator[str | GenerationStats | bool]:
    """Troca o marcador de recusa pela frase, sem atrasar respostas normais.

    O modelo manda o texto em pedacos ("SEM", "_RES", "POSTA"), entao no
    comeco nao da para saber se vem o marcador ou uma resposta. Os
    primeiros pedacos ficam retidos so enquanto ainda podem ser o comeco
    do marcador; no primeiro caractere que desmente, tudo o que estava
    retido sai de uma vez e o resto passa direto.

    Rende os pedacos de texto e o GenerationStats como chegam e, por
    ultimo, um bool: se a resposta foi o marcador. Nesse caso o unico
    texto rendido e' RECUSA; o que o modelo escrever depois do marcador
    e' descartado (a regra pede "nada antes nem depois").

    So o comeco e' verificado: um marcador no meio de uma resposta ja
    terminou de ser repassado quando aparece.
    """
    retido = ""
    decidido = False
    recusa = False

    for item in stream:
        if isinstance(item, GenerationStats):
            yield item
            continue
        if recusa:
            continue  # descarta o que vier depois do marcador
        if decidido:
            yield item
            continue

        retido += item
        inicio = retido.lstrip().upper()
        if not inicio:
            continue  # so espaco ate agora
        if inicio.startswith(MARCADOR_RECUSA):
            recusa = True
            yield RECUSA
        elif MARCADOR_RECUSA.startswith(inicio):
            continue  # "SEM_RES": ainda pode ser o marcador
        else:
            decidido = True
            yield retido

    if not decidido and not recusa and retido.strip():
        yield retido  # acabou no meio de um "quase marcador": e' texto

    yield recusa


_CAMPO_RECUSA = re.compile(r'"recusa"\s*:\s*(true|false)')
_INICIO_RESPOSTA = re.compile(r'"resposta"\s*:\s*"')
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def _ler_string_json(bruto: str, pos: int) -> tuple[str, int, bool]:
    """Decodifica o valor de uma string JSON a partir de `pos` (depois da aspa).

    Vai ate onde der: um escape cortado no fim do pedaco ("\\u00" sem o
    resto) fica para a proxima chamada. Devolve (texto decodificado, onde
    parou, se achou a aspa que fecha).
    """
    saida: list[str] = []
    i = pos
    while i < len(bruto):
        c = bruto[i]
        if c == '"':
            return "".join(saida), i + 1, True
        if c != "\\":
            saida.append(c)
            i += 1
            continue
        if i + 1 >= len(bruto):
            break  # "\" no fim do pedaco
        escape = bruto[i + 1]
        if escape != "u":
            saida.append(_ESCAPES.get(escape, escape))
            i += 2
            continue
        if i + 6 > len(bruto):
            break  # "\u00" sem o resto
        try:
            codigo = int(bruto[i + 2 : i + 6], 16)
        except ValueError:
            saida.append(bruto[i : i + 6])  # escape quebrado: mostra cru
            i += 6
            continue
        if 0xD800 <= codigo <= 0xDBFF:  # metade alta de um par (emoji)
            if i + 12 > len(bruto):
                break
            baixa = bruto[i + 6 : i + 12]
            if baixa.startswith("\\u"):
                try:
                    lo = int(baixa[2:], 16)
                    saida.append(chr(0x10000 + ((codigo - 0xD800) << 10) + (lo - 0xDC00)))
                    i += 12
                    continue
                except ValueError:
                    pass
        saida.append(chr(codigo))
        i += 6
    return "".join(saida), i, False


def decodificar_json(
    stream: Iterable[str | GenerationStats],
) -> Iterator[str | GenerationStats | bool]:
    """Le o JSON de SCHEMA_RESPOSTA em pedacos e repassa so o texto da resposta.

    Mesmo contrato do filtrar_marcador: rende os pedacos de texto e o
    GenerationStats como chegam e, por ultimo, um bool dizendo se foi
    recusa. O JSON nunca chega a quem ve a resposta.

    * "recusa" chega primeiro (a ordem do schema): o texto de "resposta"
      passa direto, pedaco a pedaco, ja decodificado (\\n, \\", \\u00e3).
    * "resposta" chega primeiro: o texto fica retido ate saber o valor
      de "recusa", e ai sai de uma vez.
    * recusa true: rende RECUSA e descarta o que vier em "resposta".
    * recusa false com "resposta" vazia: conta como recusa. Resposta
      vazia nao e' resposta, e o balao ficaria em branco.
    * JSON cortado antes de "recusa" (ex.: o contexto acabou): o que
      chegou de "resposta" vale como texto, sem recusa.
    """
    bruto = ""
    recusa: bool | None = None
    inicio: int | None = None  # primeira letra do texto de "resposta"
    pos: int | None = None  # ate onde o texto de "resposta" ja foi lido
    fim: int | None = None  # logo depois da aspa que fecha "resposta"
    retido: list[str] = []
    rendeu_texto = False

    def fora_da_resposta() -> str:
        # "recusa" so vale fora do texto da resposta. Em JSON valido isso
        # ja nao casaria la dentro (as aspas vem escapadas), mas a defesa
        # e' barata e nao depende de o JSON estar certo.
        if inicio is None:
            return bruto
        return bruto[:inicio] + (bruto[fim:] if fim is not None else "")

    def decidir() -> list[str]:
        nonlocal recusa, retido, rendeu_texto
        m = _CAMPO_RECUSA.search(fora_da_resposta())
        if m is None:
            return []
        recusa = m.group(1) == "true"
        saida = [RECUSA] if recusa else ["".join(retido)] if retido else []
        rendeu_texto = rendeu_texto or (not recusa and bool(retido))
        retido = []
        return saida

    for item in stream:
        if isinstance(item, GenerationStats):
            yield item
            continue
        bruto += item

        if inicio is None and (m := _INICIO_RESPOSTA.search(bruto)):
            inicio = pos = m.end()

        if recusa is None:
            yield from decidir()

        if pos is not None and fim is None:
            texto, pos, fechou = _ler_string_json(bruto, pos)
            if fechou:
                fim = pos
            if texto:
                if recusa is None:
                    retido.append(texto)
                elif not recusa:
                    rendeu_texto = True
                    yield texto

        if recusa is None and fim is not None:
            yield from decidir()  # "recusa" veio depois da resposta

    if recusa is None:  # JSON cortado
        recusa = False
        if retido:
            yield "".join(retido)
            rendeu_texto = True

    if not recusa and not rendeu_texto:
        yield RECUSA
        recusa = True

    yield recusa


def build_prompt(question: str, hits: list[Hit], modo: str = "marcador") -> str:
    """Monta o prompt com os trechos numerados e a pergunta no fim.

    A pergunta vai depois dos trechos de proposito: modelos pequenos
    aderem melhor a instrucao quando ela e' a ultima coisa lida.
    """
    blocos = []
    for numero, hit in enumerate(hits, start=1):
        blocos.append(f"[{numero}] Fonte: {hit.citation}\n{hit.content}")

    trechos = "\n\n---\n\n".join(blocos)
    return (
        f"Trechos do acervo:\n\n{trechos}\n\n"
        f"---\n\nPergunta: {question}\n\n"
        f"{_FECHO[_validar_modo(modo)]}"
    )


def log_query(
    conn: sqlite3.Connection,
    question: str,
    hits: list[Hit],
    timings: dict[str, float],
    answer: str,
    include_restricted: bool,
    stats: GenerationStats | None = None,
    refused: bool | None = None,
) -> None:
    """Registra a consulta para avaliacao posterior (RNF-05)."""
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO query_log
                (question, include_restricted, chunk_ids, timings, answer,
                 prompt_tokens, completion_tokens, num_ctx, refused)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                question,
                int(include_restricted),
                json.dumps([h.chunk_id for h in hits]),
                json.dumps({k: round(v, 4) for k, v in timings.items()}),
                answer,
                stats.prompt_eval_count if stats else None,
                stats.eval_count if stats else None,
                CONFIG.context_length if stats else None,
                None if refused is None else int(refused),
            ),
        )


def ask_stream(
    conn: sqlite3.Connection,
    question: str,
    client: OllamaClient,
    include_restricted: bool = False,
    limit: int | None = None,
    recusa_modo: str | None = None,
) -> Iterator[list[Hit] | str | Answer]:
    """Busca e responde, rendendo em tres fases.

    Primeiro os hits (para a interface ja mostrar as fontes), depois os
    pedacos de texto, por fim o Answer completo. A interface consegue
    exibir de onde a resposta vem antes de a resposta existir.

    `recusa_modo` ("marcador" ou "json") escolhe como o modelo sinaliza
    a recusa; sem ele, vale STEGO_RECUSA_MODO.
    """
    modo = _validar_modo(recusa_modo or CONFIG.recusa_modo)
    resultado = search(
        conn, question, client, limit=limit, include_restricted=include_restricted
    )
    yield resultado.hits

    if not resultado.hits:
        resposta = Answer(
            text=RECUSA, hits=[], timings=resultado.timings, recusa_marcada=True
        )
        log_query(
            conn, question, [], resultado.timings, RECUSA, include_restricted,
            refused=resposta.refused,
        )
        yield RECUSA
        yield resposta
        return

    prompt = build_prompt(question, resultado.hits, modo)
    marco = time.monotonic()
    pedacos: list[str] = []
    stats: GenerationStats | None = None
    recusa_marcada = False

    if modo == "json":
        gerado = client.generate_stream(
            prompt, system=system_prompt(modo), format=SCHEMA_RESPOSTA
        )
        filtrado = decodificar_json(gerado)
    else:
        gerado = client.generate_stream(prompt, system=system_prompt(modo))
        filtrado = filtrar_marcador(gerado)

    for item in filtrado:
        if isinstance(item, GenerationStats):
            stats = item
        elif isinstance(item, bool):
            recusa_marcada = item
        else:
            pedacos.append(item)
            yield item

    timings = dict(resultado.timings)
    timings["geracao"] = time.monotonic() - marco

    texto = "".join(pedacos).strip()
    resposta = Answer(
        text=texto,
        hits=resultado.hits,
        timings=timings,
        stats=stats,
        recusa_marcada=recusa_marcada,
    )
    log_query(
        conn, question, resultado.hits, timings, texto, include_restricted,
        stats=stats, refused=resposta.refused,
    )
    yield resposta


def ask(
    conn: sqlite3.Connection, question: str, client: OllamaClient, **kwargs
) -> Answer:
    """Versao nao-streaming."""
    resposta: Answer | None = None
    for item in ask_stream(conn, question, client, **kwargs):
        if isinstance(item, Answer):
            resposta = item
    assert resposta is not None
    return resposta

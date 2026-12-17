# ADR-007: Recusa sinalizada por um marcador fixo, não pela frase

**Status:** Aceito (justificativa pendente)
**Data:** 2026-12-12

## Contexto

RF-04 exige que o Stego recuse quando os trechos não contêm a resposta.
Até aqui o modelo era instruído a escrever a frase exata "Nao encontrei
isso no seu acervo." e o Stego detectava a recusa procurando essa frase
no texto. O `llama3.1:8b` não segue a regra ao pé da letra:

- escreve "**Não** encontrei…", com til, e a comparação falhava;
- escreve a recusa com as próprias palavras ("Não há menção a você nos
  trechos fornecidos").

Com isso a recusa passava como resposta normal: o Gremlin mostrava
"Pronto" e fazia a reação de sucesso, e o `query_log` registrava
resposta.

## Decisão

**O modelo sinaliza a recusa com um sinal fixo, e o Stego troca o sinal
pela frase antes de repassar.** Dois modos, escolhidos por
`STEGO_RECUSA_MODO`:

- **`marcador` (padrão):** o modelo responde só `SEM_RESPOSTA`. O Stego
  retém o começo do stream apenas enquanto ele ainda pode ser o
  marcador. A regra é repetida na última linha do prompt.
- **`json`:** o Ollama força `{"recusa": bool, "resposta": str}` por
  JSON schema, e um decodificador incremental repassa só o texto de
  `resposta`, mantendo o streaming.

Nos dois, a frase por extenso (sem acento, sem caixa, sem o ponto final)
continua contando como recusa, como rede de segurança.

## Justificativa

_A preencher pelo Iago._

## Medição

`scripts/medir_recusa.py`, `llama3.1:8b`, 8 perguntas que o acervo não
responde e 6 que responde, 2 rodadas (2026-12-12):

| Modo | Recusas detectadas | Recusas falsas | Tempo médio |
|------|-------------------:|---------------:|------------:|
| marcador (regra repetida no fim do prompt) | 8/8 | 0/6 | 6,8 s |
| json | 4/8 | 0/6 | 8,1 s |

Antes de repetir a regra no fim do prompt, o modo marcador perdeu as
duas recusas testadas: o modelo escreveu a recusa com as próprias
palavras. No modo json o schema garante o campo, não o valor: o modelo
marcou `"recusa": false` e escreveu a paráfrase em `resposta`.

Amostra pequena; as perguntas que o acervo responde ainda eram de
exemplo, não do acervo real.

## Alternativas consideradas

- **Só comparar a frase sem acento:** resolve o "Não" com til, mas não
  as paráfrases. Ficou como rede de segurança.
- **Lista de paráfrases conhecidas:** frágil; cada resposta nova pede
  mais uma frase.

## Consequências

- `refused` sai do sinal; `recusa_marcada` diz se veio do sinal ou da
  frase, e `stego ask` mostra qual
- O `query_log` passa a guardar a recusa numa coluna (migração 3)
- Só o começo da resposta é verificado: um marcador no meio de um
  parágrafo apareceria cru
- O modo json fica disponível para medir de novo se o modelo mudar
- Pendente: medir recusa demais com perguntas do acervo real

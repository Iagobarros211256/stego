# ADR-004: Índice vetorial truncado e quantizado, com rescore em precisão cheia

**Status:** Reconstruído (revisar)

## Contexto

Vetores de 768 dimensões em float32 ocupam 3 KB por chunk e deixam a
busca por vizinho mais lenta. A RAM é o recurso escasso (RNF-02).

## Decisão

- **Índice de busca:** os vetores são cortados para 256 dimensões
  (Matryoshka), renormalizados e quantizados para int8 com escala fixa
  de 127, distância de cosseno (`chunks_vec`)
- **Vetores cheios:** os 768 em float32 ficam fora do índice
  (`chunk_vectors_full`), usados só para reordenar os 20 finalistas
- Dimensão do índice configurável por `STEGO_EMBED_DIMS`

## Justificativa

_A preencher pelo Iago._

## O que o código diz

> Quantiza para int8 assumindo entrada normalizada em [-1, 1]. O
> nomic-embed-text devolve vetores normalizados, então a escala fixa de
> 127 basta e dispensa guardar parâmetros de quantização por vetor.
> — `db.py`

## Consequências

- Índice de busca ~12x menor que 768D em float32 (256 bytes contra 3 KB por chunk)
- A busca aproximada pode errar a ordem fina; o rescore com os vetores
  cheios corrige entre os finalistas
- Mudar `STEGO_EMBED_DIMS` exige recriar o índice vetorial

# PRD — Stego

**Status:** Reconstruído (rascunho para revisão)
**Fase:** Em uso; MVP implementado

> **Sobre este documento.** O PRD original do Stego se perdeu: o código
> cita RF-01 a RF-06 e RNF-01 a RNF-05, mas nenhum arquivo com eles
> existia no disco. Esta versão foi reconstruída em 2026-12-15 a partir
> do que o código faz e diz nos comentários. Onde o código não cita um
> requisito (RF-02, RF-05, RNF-03), a linha está marcada como
> **lacuna** e traz hipóteses, não o texto original. Revisar e
> confirmar antes de mudar o status para Aceito.

## 1. Visão

Uma base de conhecimento pessoal que indexa os documentos do Nobara (a
máquina onde roda) e responde perguntas em linguagem natural, citando o
trecho de origem. O acervo nunca sai da máquina; a internet só é usada
para pesquisar algo, quando o usuário pede (RNF-01, RF-07).

## 2. Objetivo do projeto

_A preencher: o objetivo original (aprendizado, uso diário, portfólio)
não está registrado no código._

## 3. Não-objetivos

Registrados implicitamente no código e no SECURITY.md:

- Uso por mais de uma pessoa ou acesso pela rede (o servidor não tem
  autenticação e só escuta em 127.0.0.1)
- Ler documentos fora do Nobara: nuvem, outras máquinas, serviços online
- Qualquer outro uso da internet além da pesquisa do RF-07: modelos,
  busca no acervo e interface são locais, sem telemetria
- Pesquisa na internet automática (por exemplo, quando o acervo não
  responde): só acontece quando o usuário pede
- Mandar para a internet trechos do acervo ou uma consulta reescrita
  pelo modelo: só vai o texto da pergunta, como o usuário escreveu
- Treinar ou ajustar modelos

> Esta seção foi corrigida em 2026-12-17. A reconstrução de 2026-12-15
> dizia "rodando inteiramente offline"; o escopo confirmado pelo Iago é
> o da Visão acima.

## 4. Contexto e motivação

Hardware modesto: AMD RX 580 de 8 GB via Vulkan, sem ROCm e sem CUDA,
com a RAM como recurso escasso. Modelos locais pelo Ollama.

## 5. Requisitos funcionais

| ID | Requisito | Onde está no código |
|----|-----------|---------------------|
| RF-01 | Indexar um diretório de forma incremental e idempotente: só reprocessa o que mudou (hash do conteúdo) e remove do índice o que sumiu do disco | `indexer.py`, `migrations.py` |
| RF-02 | **Lacuna.** Hipótese: ingerir vários formatos do acervo. Hoje lê `.md`, `.markdown` e `.txt`; o próprio `parsers/__init__.py` cita PDF e conversas exportadas como os próximos | `parsers/` |
| RF-03 | Buscar por dois caminhos sobre o mesmo índice, vetorial (paráfrase) e textual BM25 (números e nomes próprios), fundidos por Reciprocal Rank Fusion, com reordenação dos finalistas pelos vetores em precisão cheia | `search.py` |
| RF-04 | Responder apenas com base nos trechos recuperados, citando cada afirmação com `[n]`, e recusar quando os trechos não bastam | `answer.py` |
| RF-05 | **Lacuna.** Hipóteses: (a) interface de linha de comando (`index`, `search`, `ask`, `forget`, `status`, `check`); ou (b) documentos restritos fora da busca por padrão (que tem o próprio ADR-006) | `cli.py` / `documents.py` |
| RF-06 | Interface web local com a resposta chegando por streaming e as fontes numeradas | `server.py`, `web_ui.py` |
| RF-07 | Pesquisar na internet quando o usuário pede explicitamente (botão na web, opção na CLI), enviando só o texto da pergunta. **Não implementado**; serviço de busca e forma de citar os resultados ficam para um ADR próprio | — |

## 6. Requisitos não funcionais

| ID | Requisito | Onde está no código |
|----|-----------|---------------------|
| RNF-01 | O acervo nunca sai da máquina: servidor só em 127.0.0.1, página sem CDN, fonte externa ou telemetria. A única saída para a internet permitida é a pesquisa do RF-07, disparada pelo usuário e levando só a pergunta. Hoje, sem o RF-07, nenhuma requisição sai | `server.py`, `web_ui.py`, `config.py` |
| RNF-02 | Caber no hardware modesto: pico de memória independente do tamanho do corpus (um documento por vez, embeddings em lote, commit incremental), cache do SQLite pequeno, sem dependência desnecessária | `indexer.py`, `db.py`, `server.py`, `ollama.py` |
| RNF-03 | **Lacuna.** Não citado. Hipóteses: latência de resposta (o `stego check` mede tokens/s e se o modelo está na GPU) ou proteção do índice, que guarda o texto integral (SECURITY.md) | — |
| RNF-04 | O índice é cache derivado do corpus: apagar nunca perde dado original, só obriga a reindexar | `cli.py` (`forget`) |
| RNF-05 | Observabilidade para avaliação: cada consulta fica registrada no `query_log` (trechos usados, tempos, resposta, tokens e recusa) | `answer.py`, `migrations.py` |

## 7. Escopo atual

**Implementado:**
- Indexação incremental de Markdown e texto, com `.ragignore`, `--exclude` e `--dry-run`
- Busca híbrida com RRF e rescore
- Resposta ancorada com citação e recusa estruturada (ADR-007)
- CLI completa e interface web local
- Documentos restritos por diretório

**Fora do escopo atual (backlog):**
- PDF e conversas exportadas de assistentes
- Memória de conversa (fatos ditos ao Gremlin, não só o acervo)
- Avaliação da busca com gabarito (recall@k)
- Pesquisa na internet sob pedido (RF-07)
- Piloto de segurança com Strix (`docs/planejamento/STRIX_PENDENTE.md`)

## 8. Critério de sucesso

_A preencher: o critério original não está registrado no código._

## 9. Riscos conhecidos

| Risco | Impacto | Mitigação |
|-------|---------|-----------|
| O índice guarda o texto integral do acervo, inclusive segredos que estejam em `.md`/`.txt` | Alto | `--dry-run`, `.ragignore`, índice fora do repositório (SECURITY.md) |
| O servidor não tem autenticação | Alto | Escuta só em 127.0.0.1; não expor a porta (SECURITY.md) |
| A pesquisa na internet (RF-07) leva a pergunta para fora, e a pergunta pode conter dado pessoal | Médio | Só sob pedido explícito, só o texto da pergunta, nunca trechos do acervo; o usuário vê o que vai sair antes de enviar (a detalhar no ADR) |
| Modelo de 8B ignora regras do prompt (ex.: escreve a recusa com as próprias palavras) | Médio | Sinal fixo de recusa, regra repetida no fim do prompt, medição com `scripts/medir_recusa.py` (ADR-007) |
| Prompt maior que o `num_ctx`: o Ollama descarta o meio (os trechos) sem avisar | Médio | `scripts/medir_contexto.py`; medição de 2026-12-15: maior prompt 2061 de 4096 tokens |

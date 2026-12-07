# SPEC-5: Coletor nativo do Claude Code via statusline passiva, com instalação e desinstalação reversíveis

**Issue:** #5 · **PRD:** F1 (usa o contrato de F2) · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-07

## Contexto
O item 3 do fatiamento (`docs/prd.md`, M1) é o primeiro coletor sobre o contrato da #4 ([SPEC-4](SPEC-4.md)). O Claude Code entrega `rate_limits` no JSON de stdin do comando `statusLine`; a baseline já usa essa via (`MET-P02` §2.2). F1 exige funcionar sem a Fábrica Next, preservar a statusline existente e permitir desfazer a instalação.

## Objetivo
O usuário instala e desinstala a captura do METREO sem perder a statusline que já tinha, e `metreo` converte a última captura num `CollectionResult` que não apresenta valor repetido como leitura nova.

## Comportamento esperado

### Comandos
| Comando | Quem chama | Efeito |
|---|---|---|
| `metreo claude install` | usuário | passa a `statusLine` pelo METREO |
| `metreo claude uninstall` | usuário | devolve a `statusLine` anterior |
| `metreo claude statusline` | Claude Code | captura e executa o comando anterior |

`install` e `uninstall` saem com 0 quando fazem ou quando não há o que fazer, e com 1 quando recusam. Toda recusa explica o motivo em stderr e não altera arquivo nenhum.

O arquivo de configuração é `$CLAUDE_CONFIG_DIR/settings.json`; sem a variável (ou vazia), `~/.claude/settings.json`. Configurações de projeto e gerenciadas não são lidas nem alteradas.

### Instalação
| Situação | Resultado |
|---|---|
| diretório de configuração inexistente | recusa |
| `settings.json` inexistente | cria só com `statusLine` |
| JSON inválido, raiz que não é objeto, ou `statusLine` que não é `{"type": "command", "command": <texto não vazio>}` com ou sem outros campos | recusa |
| sem `statusLine` | adiciona `type` e `command` |
| com `statusLine` de outro comando | guarda o objeto anterior e troca **só** `command` |
| já instalado, mesmo comando | nada muda, sai 0 |
| já instalado, caminho do interpretador diferente | atualiza `command`, mantém o registro |
| comando do METREO presente sem registro de instalação | recusa |
| arquivo mudou entre a leitura e a troca | recusa |
| `disableAllHooks` verdadeiro | instala e avisa que a statusline não vai rodar |

- O comando gravado é `<python absoluto, com aspas de shell quando preciso> -P -m metreo claude statusline`. "Comando do METREO" é o que termina em `-m metreo claude statusline`.
- O registro de instalação é gravado antes do `settings.json`.
- A escrita é atômica, mantém as permissões do arquivo (novo: `0o600`) e, se `settings.json` for link simbólico, grava no destino sem trocar o link. Os dados são preservados; a formatação passa a ser JSON com 2 espaços.
- Nenhuma cópia do `settings.json` é guardada nos arquivos do METREO, porque ele pode conter segredos em `env`.

### Desinstalação
| Situação | Resultado |
|---|---|
| nunca instalado (sem registro e sem comando do METREO) | nada muda, sai 0 |
| comando do METREO com registro, havia `statusLine` antes | devolve o `command` anterior; os outros campos ficam como estão hoje |
| comando do METREO com registro, não havia `statusLine` | remove a chave `statusLine` |
| registro existe e o `command` atual não é do METREO | recusa e mantém o registro |
| comando do METREO sem registro | recusa |

Depois de desfazer, o registro e o arquivo de captura são apagados.

### Execução da statusline
1. Lê todo o stdin em bytes.
2. Tenta capturar. Qualquer falha é engolida, sem escrever em stdout.
3. Se há comando anterior, o processo é **substituído** por `/bin/sh -c <comando>`, com os mesmos bytes em stdin e o mesmo ambiente. A saída, o código de saída e o cancelamento são os do comando anterior.
4. Sem comando anterior, ou com registro ausente ou ilegível, não imprime nada e sai 0.

### Captura
O arquivo `capture.json` guarda, por janela, `used_percentage`, `resets_at` e o horário da captura; os achados de drift; o motivo de falha; e, por sessão, o SHA-256 do `session_id` e o último `cost.total_api_duration_ms`. Nenhum outro campo do stdin é guardado.

| Stdin | Efeito no arquivo |
|---|---|
| não é JSON, ou a raiz não é objeto | registra a falha `invalid_response` |
| sem `rate_limits`, ou sem `five_hour` e `seven_day` | nada muda |
| quebra de formato em `rate_limits` | registra a falha `schema_drift` com os achados |
| leitura repetida (ver abaixo) | nada muda |
| leitura nova | atualiza as janelas recebidas, troca os avisos de drift e limpa a falha |

**Formato verificado** (só a subárvore `rate_limits`, para os demais campos do stdin não virarem aviso): `five_hour` e `seven_day` opcionais, cada um com `used_percentage` (número, obrigatório) e `resets_at` (inteiro ou número, opcional); `spend_limit` opcional, aceito como mapa de escalares e ignorado.

**Leitura nova ou repetida.** O Claude Code reexecuta a statusline sem resposta nova da API (por `refreshInterval`, troca de modo etc.), e uma sessão parada reenvia valores antigos.
- Sessão conhecida com o mesmo `total_api_duration_ms`: repetida. Nem valor nem horário mudam.
- Sessão conhecida com valor diferente de `total_api_duration_ms`: nova.
- Sessão vista pela primeira vez: nova, mas uma janela do mesmo ciclo com uso **menor** que o guardado é ignorada.
- Sem `session_id` ou sem `total_api_duration_ms` válidos: toda captura é nova.
- São lembradas 32 sessões; a 33ª descarta a vista há mais tempo.

**Ciclo, por janela:**
- Janela recebida com `resets_at` mais de 60 s **antes** do guardado: ciclo anterior, ignorada. Exatamente 60 s é o mesmo ciclo.
- Sem `resets_at` em um dos lados: mesmo ciclo.
- Se o `resets_at` guardado já passou, a janela recebida é aceita.
- Janela ausente na captura: a guardada fica como está.

**Valores:**
- `used_percentage` de -0,001 a 0 vira 0, e de 100 a 100,001 vira 100, inclusive nos extremos (arredondamento de ponto flutuante). Fora disso, a janela é guardada sem valor.
- `resets_at` menor ou igual a 0, ou posterior à captura em mais que a duração da janela somada a 24 h, é tratado como ausente.

### Resultado da coleta
| Situação, nesta ordem | `status` |
|---|---|
| sem `claude` no `PATH` e sem diretório de configuração | `absent` |
| sem arquivo de captura | `waiting` |
| arquivo ilegível por permissão ou erro de E/S | `failed`, `internal_error` |
| arquivo corrompido ou de versão desconhecida | `failed`, `invalid_response` |
| falha registrada | `failed`, com o motivo e os achados |
| nenhuma janela guardada com valor | `failed`, `invalid_response` |
| demais | `ok` |

| Campo da métrica | `five_hour` | `seven_day` |
|---|---|---|
| `window` / duração | `5h` / 18000 s | `7d` / 604800 s |
| `window_kind` | `fixed` | `fixed` |
| `limit_group`, `account` | `default`, ausente | `default`, ausente |
| `remaining_percent` | `100 - used_percentage`, com 6 casas | idem |
| precisão, completude, bloqueio, procedência | `native`, `complete`, `unknown`, `claude_statusline` | idem |

- `observed_at` é o horário da captura da janela; `attempted_at`, o da coleta.
- `complete_listing` é sempre falso: a fonte omite janelas.
- Janela guardada sem valor sai como `unavailable`, sem valor.
- A idade máxima de 180 s é **mantida**. Como repetição não renova o horário, uma sessão aberta e parada fica `stale` depois de 180 s, com ou sem `refreshInterval`.

## Telas
nenhuma (Interface: não)

## Critérios de aceite
| ID | Critério | Verificação |
|---|---|---|
| CA1 | Cada linha da tabela "Instalação" produz o resultado descrito; nas recusas, os bytes de `settings.json` e do registro não mudam | unitário `tests/test_claude_install.py` |
| CA2 | Cada linha da tabela "Desinstalação" produz o resultado descrito; instalar e desinstalar devolve o mesmo conteúdo JSON, e um `refreshInterval` alterado entre os dois é mantido | unitário `test_claude_install.py` |
| CA3 | Permissões, link simbólico e escrita atômica seguem as regras; falha injetada antes da troca deixa o arquivo original intacto | unitário `test_claude_install.py` |
| CA4 | Com um segredo sintético em `env` do `settings.json`, ele não aparece em nenhum arquivo sob o estado do METREO nem na saída dos comandos | unitário `test_claude_install.py` |
| CA5 | `metreo claude statusline` entrega ao comando anterior os mesmos bytes e `COLUMNS`, e devolve a saída e o código de saída dele; comando com espaços e aspas funciona | integração por subprocesso `tests/test_claude_statusline.py` |
| CA6 | Com stdin inválido, estado sem permissão de escrita ou trava ocupada, o comando anterior ainda roda; sem comando anterior ou com registro corrompido, saída vazia e código 0 | integração `test_claude_statusline.py` |
| CA7 | Cada linha da tabela "Captura" e cada quebra do formato produzem o efeito descrito; campos fora de `rate_limits` não geram aviso | unitário `tests/test_claude_collector.py` |
| CA8 | Cada regra de "Leitura nova ou repetida", inclusive a 33ª sessão | unitário `test_claude_collector.py` |
| CA9 | Cada regra de "Ciclo", inclusive 60 s e 61 s | unitário `test_claude_collector.py` |
| CA10 | Cada regra de "Valores", nos limites e logo fora deles | unitário `test_claude_collector.py` |
| CA11 | Cada linha de "Resultado da coleta" e o mapeamento das métricas; o resultado é aceito por `merge_snapshot` | unitário `test_claude_collector.py` |
| CA12 | `capture.json` não contém `session_id`, `cwd`, caminho da conversa nem outro campo do stdin (testado com segredos sintéticos); diretórios ficam `0o700` e arquivos `0o600`, mesmo com `umask` aberta | unitário `tests/test_claude_state.py` |
| CA13 | Capturas simultâneas de processos diferentes não perdem a janela uma da outra nem deixam JSON parcial | integração `test_claude_state.py` |
| CA14 | Os testes usam `HOME`, `CLAUDE_CONFIG_DIR` e `XDG_STATE_HOME` temporários; `make lint` e `make test` passam, a fronteira de camadas é respeitada e não há dependência de runtime | comandos + leitura de `pyproject.toml` |
| CA15 | Numa sessão real do Claude Code, depois de uma resposta, a statusline anterior continua igual e o `capture.json` tem as janelas | depois do merge — depende de uma sessão interativa do usuário e de ele decidir instalar nas configurações reais |

## Fora de escopo
- Snapshot compartilhado, histórico, retenção e a trava de coleta (#9).
- Exibir o resultado, `--json` e snippets (#10 a #12).
- Desabilitar o harness (sem issue; ver riscos da SPEC-4).
- `spend_limit` de gateway, tokens, custos e qualquer fallback por OAuth.
- Alterar o Resource Monitor ou a statusline da Fábrica.

## Desenho técnico
**Arquivos e módulos:**
- `src/metreo/collectors/claude_code.py` (novo): formato esperado, interpretação do stdin, regras de captura e montagem do `CollectionResult`. Funções puras.
- `src/metreo/collectors/claude_settings.py` (novo): transformação do conteúdo de `settings.json` na instalação e desinstalação. Funções puras.
- `src/metreo/storage/files.py` (novo): diretório de estado, escrita atômica e trava curta com `fcntl.flock`; a #9 reutiliza.
- `src/metreo/interfaces/cli/claude.py` (novo): leitura e escrita em disco, orquestração e execução do comando anterior.
- `src/metreo/interfaces/cli/main.py`: subcomandos `claude install|uninstall|statusline`.
- `src/metreo/core/staleness.py`: atualizar o comentário (180 s validado para o Claude Code).
- `README.md`: instalar, desinstalar e a necessidade de desinstalar antes de remover o METREO.
- `tests/test_claude_{collector,install,statusline,state}.py` (novos).

**Dados:** em `$XDG_STATE_HOME/metreo/claude_code/` (sem a variável, ou se for caminho relativo, `~/.local/state/metreo/claude_code/`): `capture.json` e `install.json`, ambos com `version: 1`.

**Interfaces:**
- `apply_capture(state?, raw_stdin, now) -> state?` (ausente = nada muda).
- `build_result(state?, harness_present, now, generation) -> CollectionResult`; leitura impossível ou corrompida é informada por quem lê.
- `plan_install(settings?, record?, command)` e `plan_uninstall(settings?, record?)`: devolvem o novo conteúdo, o registro ou a recusa.

**Decisões:**
- Encadear o comando anterior, trocando só `command` (recomendação da triagem). Alternativa descartada: substituir a statusline.
- Instalar só nas configurações de usuário (recomendação da triagem), respeitando `CLAUDE_CONFIG_DIR`. Alternativa descartada: instalar por projeto.
- Gravar só o arquivo de entrada do Claude Code; o snapshot fica na #9 (recomendação da triagem). Alternativa descartada: esperar a #9.
- Só `five_hour` e `seven_day`, `complete_listing` falso (recomendação da triagem). Alternativa descartada: incluir `spend_limit`.
- Janelas `fixed`, porque cada uma renova num `resets_at` único (recomendação da triagem). A documentação usa "rolling" para a de 5 horas sem descrever renovação parcial. Alternativa descartada: `rolling`, que deixaria a série sem ciclo.
- Manter 180 s e não mexer no `refreshInterval` (recomendação da triagem). Alternativa descartada: aumentar o prazo.
- Testes só em ambiente temporário (recomendação da triagem). Alternativa descartada: instalar durante a implementação.
- Só uma resposta nova da API renova o horário da leitura, detectada por `cost.total_api_duration_ms`. Por isso o arquivo guarda, além do que a triagem previu, o resumo do `session_id` e esse número. Alternativa descartada: horário de toda execução (como a baseline), que mostra como atual um valor parado.
- Guardar o comando anterior como está em `install.json` (`0o600`), porque sem ele não há como encadear nem desfazer. Alternativa descartada: pô-lo nos argumentos do comando novo, que o exporia na lista de processos.
- `exec` de `/bin/sh -c` com o stdin num `memfd`, para saída, código e cancelamento serem os do comando anterior sem gravar o stdin em disco. Alternativa descartada: subprocesso intermediário.
- Regras puras em `collectors`, disco em `storage` e união na CLI, porque o ADR 0001 impede `collectors` de importar `storage`.

**Fontes da documentação:**
- Claude Code (instalado: 2.1.337) — Context7 `/websites/code_claude` (páginas `statusline`, `settings-reference`, `env-vars`); versão não confirmada. `session_id` no stdin: não verificada.
- Python 3.14, só biblioteca padrão (`fcntl`, `os.memfd_create`, `tempfile`) — não verificada.

**ADR:** nenhum (segue os ADRs 0001 a 0003).

## Testes
`pytest` com relógio por parâmetro nas funções puras e diretórios temporários nos testes de disco e de subprocesso; nenhum toca nas configurações reais. Comandos: `make lint`, `make test`.

## Passos de produção
nenhum

## Riscos e dúvidas
- Se o METREO (ou o ambiente virtual dele) for apagado sem `uninstall`, a statusline inteira fica em branco, inclusive a anterior. Instalar a partir de uma worktree de issue teria esse efeito quando ela fosse removida.
- Um comando anterior que dependa de recursos que o `/bin/sh` não tem deixaria de funcionar; não foi verificado qual shell o Claude Code usa.
- Um comando anterior com segredo escrito nele passaria a existir também no `install.json`.
- Se o Claude Code deixar de enviar `total_api_duration_ms` ou `session_id`, valores parados voltam a parecer atuais, sem aviso.
- Se `rate_limits` mudar de nome, não há como distinguir de "ainda sem leitura": a coleta fica `waiting` ou `stale`.
- Se a janela de 5 horas tiver renovação parcial na prática, tratá-la como `fixed` afetará o ICS (#13).
- Consumo feito fora desta máquina só aparece na próxima resposta de uma sessão local.

## Histórico
- 2026-12-07: criação.

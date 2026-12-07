# SPEC-6: Coletor nativo do Codex CLI via `codex app-server --stdio`, sem acoplamento fixo ao `fnm`

**Issue:** #6 · **PRD:** F1 (usa o contrato de F2) · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-07

## Contexto
O item 4 do fatiamento (`docs/prd.md`, M1) é o segundo coletor sobre o contrato da #4 ([SPEC-4](SPEC-4.md)). A baseline consulta o Codex por `codex app-server --stdio` (JSON-RPC: `initialize` → `initialized` → `account/rateLimits/read`), mas fixa `fnm exec --using 24` e repassa a mensagem de erro do servidor (`MET-P02` §2). F1 pede o mesmo mecanismo sem acoplamento a gerenciador de versão, com falhas isoladas, última leitura válida preservada e testes de contrato.

## Objetivo
`metreo codex collect` consulta o Codex instalado, grava um snapshot do contrato da #4 que preserva a última leitura válida em qualquer falha, e não depende do `fnm`, não deixa processo para trás nem repassa segredos.

## Comportamento esperado

### Comando
| Comando | Efeito |
|---|---|
| `metreo codex collect [--codex <caminho>] [--force]` | faz no máximo uma consulta ao Codex e grava `codex_cli/snapshot.json` no diretório de estado |

O diretório de estado é o de `files.state_dir()` (`$XDG_STATE_HOME/metreo`, ou `~/.local/state/metreo` sem caminho absoluto na variável). O subdiretório `codex_cli/` é criado como `0o700` com `ensure_private_dir`, e os arquivos ficam `0o600`.

Passos, nesta ordem:
1. **Single-flight:** tenta a trava `codex_cli/collect.lock` sem esperar (prazo = agora). Ocupada: outra coleta está em andamento. Sai sem consultar nem gravar (tabela "Saída").
2. **Intervalo mínimo:** lê o snapshot (trava curta `codex_cli/snapshot.lock`, prazo de 5 s). Sem `--force`, a consulta é pulada quando `0 ≤ agora − last_attempt_at < intervalo`. O intervalo é de 30 s depois de `ok`, `waiting` ou `absent`, e de 120 s depois de `failed`. Exatamente no intervalo, coleta. `last_attempt_at` no futuro (relógio corrigido para trás) não pula. Sem snapshot, coleta. `--force` ignora o intervalo, mas não a trava do passo 1.
3. **Localização:** com `--codex`, usa o caminho dado, tornado absoluto a partir do diretório atual, sem resolver links. Se não for arquivo regular executável (`os.access(..., X_OK)`), o resultado é `absent`. Sem `--codex`, usa `shutil.which("codex")` com o `PATH` do processo. Sem resultado, `absent`. Nunca chama `fnm`, `nvm` nem `volta`, e não procura em diretórios deles.
4. **Consulta** (seção "Consulta ao app-server"), com prazo total de 45 s desde o início do processo.
5. **Resultado:** converte a resposta num `CollectionResult` (seções "Formato esperado" e "Mapeamento").
6. **Gravação:** sob `snapshot.lock` (prazo de 5 s), relê o snapshot anterior, aplica `merge_snapshot(anterior, resultado, agora)` e grava `snapshot.json` com `write_atomic`. `attempted_at` é o início do passo 3. `generation` é a do snapshot lido no passo 2, ou 0 sem snapshot.

Um `snapshot.json` ilegível, de versão desconhecida ou de outro harness é tratado como ausente e regravado. Temporários com o prefixo de `files.TEMP_PREFIX` em `codex_cli/` são removidos sob `snapshot.lock`.

### Consulta ao app-server
- **Processo:** argumentos `[<codex>, "app-server", "--stdio"]`, sem shell, com `start_new_session=True` (grupo próprio), `close_fds`, diretório atual `codex_cli/` do estado, stdin e stdout por pipe e stderr em `/dev/null`. stderr nunca é lido.
- **Ambiente:** só estas variáveis do processo do METREO, quando existem: `PATH`, `HOME`, `USER`, `LOGNAME`, `LANG`, `LANGUAGE`, `LC_ALL`, `LC_CTYPE`, `TZ`, `TMPDIR`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`, `CODEX_HOME`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `NODE_EXTRA_CA_CERTS` e `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`, `ALL_PROXY` (maiúsculas e minúsculas). Com `--codex`, o diretório do caminho dado vai na frente do `PATH` (ou é o `PATH` inteiro, se ele faltar), para o `#!/usr/bin/env node` achar o `node` instalado junto. Nenhuma outra variável passa: `OPENAI_API_KEY`, `CODEX_API_KEY` e qualquer token ficam de fora.
- **Mensagens:** uma por linha, em JSON, nesta sequência:
  1. `{"method":"initialize","id":0,"params":{"clientInfo":{"name":"metreo","title":"METREO","version":<__version__>}}}`, e espera a resposta `id` 0;
  2. `{"method":"initialized"}`;
  3. `{"method":"account/rateLimits/read","id":1,"params":{"excludeResetCreditDetails":true}}`, e espera a resposta `id` 1.
- Linhas sem `id` igual ao esperado (notificações como `remoteControl/status/changed` e pedidos do servidor) e linhas que não são JSON são ignoradas. Linha acima de 1 MiB ou mais de 4 MiB lidos no total resultam em `invalid_response`.
- **Fim:** depois da resposta 1, ou em qualquer falha, o METREO fecha o stdin, envia `SIGTERM` ao grupo, espera até 2 s e envia `SIGKILL` ao grupo. Volta só depois de recolher o processo. Nenhum processo do grupo sobra, inclusive filhos.

| Situação | Resultado |
|---|---|
| executável sumiu entre a localização e a execução (`FileNotFoundError`) | `absent` |
| não executa (`PermissionError`, `ENOEXEC`, outro `OSError`) | `failed`, `process_error` |
| processo encerra ou fecha o stdout antes da resposta esperada, ou o stdin quebra (`BrokenPipeError`) | `failed`, `process_error` (inclui o `node` ausente: o `env` sai com 127) |
| resposta 0 ou 1 com `error` (ex.: sem login, código -32600) | `failed`, `process_error` |
| resposta 1 sem `result`, ou `result` que não é objeto | `failed`, `invalid_response` |
| 45 s desde o início do processo sem a resposta 1 (no próprio limite, já é timeout) | `failed`, `timeout` |
| exceção inesperada do METREO durante a consulta ou a conversão | `failed`, `internal_error` |

O texto de `error.message`, `error.data`, stderr e da exceção nunca é guardado, impresso nem registrado.

### Formato esperado (schema drift)
O verificador da SPEC-4 (`check_shape`) roda sobre `result`. Antes dele, os campos conhecidos que o METREO não usa são trocados por `null`, para uma mudança neles não quebrar a coleta. Um campo novo continua aparecendo como `unknown_fields`.
- **Não usados, trocados por `null`:** na raiz, `accountId`, `rateLimitResetCredits` e `rateLimitUpsell`. Em cada limite, `limitName`, `normalModelSlug`, `credits`, `individualLimit`, `spendControlReached`, `planType` e `rateLimitReachedType`. Todos são declarados como opcionais e aceitam `null`.
- **Usados:**

| Caminho | Nó |
|---|---|
| `rateLimits` | limite, obrigatório |
| `rateLimitsByLimitId` | `MapOf(limite)`, opcional, aceita `null` |
| `ordinaryUsageAllowed` | `boolean`, opcional, aceita `null` |
| limite → `limitId` | `string`, opcional, aceita `null` |
| limite → `primary`, `secondary` | janela, opcionais, aceitam `null` |
| janela → `usedPercent` | `number`, obrigatório |
| janela → `windowDurationMins`, `resetsAt` | `integer`, opcionais, aceitam `null` |

Com quebra, o resultado é `failed` com `schema_drift` e os achados. Sem quebra, os avisos seguem com o resultado (`ok` ou `waiting`).

### Mapeamento
- **Grupos:** com `rateLimitsByLimitId` objeto e não vazio, cada chave é um `limit_group` e `rateLimits` é ignorado, por ser espelho de um deles. Senão, vale `rateLimits`, com `limit_group` igual ao `limitId` dele quando esse valor é válido (`[A-Za-z0-9_.-]{1,64}`), ou `default`. Uma chave inválida descarta o limite dela.
- **Janelas:** `primary` e `secondary` de cada limite; `null` ou ausente não gera série.

| `windowDurationMins` | `window` | `window_duration` | `window_kind` |
|---|---|---|---|
| inteiro positivo múltiplo de 1440 | `<n/1440>d` | minutos × 60 | `fixed` |
| inteiro positivo múltiplo de 60 (e não de 1440) | `<n/60>h` | minutos × 60 | `fixed` |
| outro inteiro positivo | `<n>m` | minutos × 60 | `fixed` |
| `null` ou ausente | `unknown` | ausente | `unknown` |
| zero ou negativo | série omitida | — | — |

  Exemplos: 300 → `5h`, 10080 → `7d`, 1440 → `1d`, 60 → `1h`, 90 → `90m`.
- **Colisão:** se `primary` e `secondary` do mesmo limite dão a mesma `window`, as duas usam `limit_group` `<grupo>.primary` e `<grupo>.secondary`. Uma série que ainda se repita ou tenha identidade inválida (ex.: grupo com sufixo acima de 64 caracteres) é omitida em todas as ocorrências.
- **`resets_at`:** `resetsAt` em segundos Unix, convertido para UTC. `null` ou ausente fica ausente. Zero, negativo ou fora do intervalo de `datetime` (`OverflowError`, `ValueError`, `OSError`) omite a série.
- **Valor:** `remaining_percent = 100 − usedPercent`, com `usedPercent` de 0 a 100, inclusive. Fora disso, ou NaN/infinito, a série vai sem valor (`availability` `unavailable`), conforme a regra de "valor fora do contrato" da SPEC-4.
- **Bloqueio:** `ordinaryUsageAllowed` `false` → `blocked`; `true` → `free`; `null` ou ausente → `unknown`. Vale para todas as séries da resposta e nunca é inferido do percentual.
- **Demais campos:** `account` ausente, `precision` `native`, `completeness` `complete`, `source` `codex_app_server`, `availability` `available` com valor, `observed_at` = instante em que a resposta 1 chegou. `complete_listing` é sempre falso.

| Resposta válida | Resultado |
|---|---|
| ao menos uma série | `ok` |
| nenhuma janela em nenhum limite (ex.: conta sem franquia informada) | `waiting` |
| há séries, mas nenhuma com valor válido nem bloqueio informado | `failed`, `invalid_response` (SPEC-4) |
| todas as séries omitidas por identidade inválida | `failed`, `invalid_response` |

### Saída
Nada em stdout. Em stderr, no máximo uma linha, sempre de texto fixo do METREO:

| Situação | Código | stderr |
|---|---|---|
| `ok` | 0 | nada |
| `waiting` | 0 | `codex: a resposta não trouxe nenhuma janela de limite` |
| consulta pulada pelo intervalo mínimo | 0 | nada |
| outra coleta em andamento | 0 | `codex: outra coleta já está em andamento` |
| `absent` sem `--codex` | 1 | `codex: executável não encontrado no PATH; indique-o com --codex` |
| `absent` com `--codex` | 1 | `codex: o caminho de --codex não é um executável` |
| `failed` | 1 | `codex: falha na coleta (<motivo>)`, com o valor de `FailureReason` |
| trava `snapshot.lock` ocupada além do prazo, ou erro ao criar o diretório ou gravar | 1 | `codex: não foi possível gravar o estado do METREO` (nada gravado) |

Nos casos `absent` e `failed`, o snapshot é gravado antes da mensagem.

### Isolamento
A coleta do Codex só lê e grava em `codex_cli/` e não toca em `claude_code/` nem em arquivos de outro coletor. Uma falha dela não muda o estado dos outros.

## Telas
nenhuma (Interface: não)

## Critérios de aceite
| ID | Critério | Verificação |
|---|---|---|
| CA1 | Uma resposta com `rateLimitsByLimitId` de dois limites e janelas de 300 e 10080 min gera quatro séries `codex_cli` com `5h`/`7d`, `fixed`, `remaining_percent = 100 − usedPercent`, `resets_at` em UTC, `source` `codex_app_server` e `account` ausente; `rateLimits` é ignorado nesse caso | unitário `tests/test_codex_collector.py` |
| CA2 | Sem `rateLimitsByLimitId` (ausente, `null` ou `{}`), vale `rateLimits` com o `limitId` como grupo; `limitId` ausente, `null` ou inválido usa `default`; chave inválida do mapa descarta só aquele limite | unitário `test_codex_collector.py` |
| CA3 | Cada linha da tabela de `windowDurationMins`, inclusive 1440 → `1d`, 60 → `1h`, 90 → `90m`, 0 e −5 (série omitida) e `null` (`unknown`); a colisão de janelas aplica os sufixos e a série que ainda se repete é omitida | unitário `test_codex_collector.py` |
| CA4 | `usedPercent` 0 e 100 dão 100% e 0%; −1, 101, 50.5 (vale 49.5) e o caso sem nenhuma série válida seguem a regra de "valor fora do contrato"; `resetsAt` `null` fica ausente; 0, negativo e fora do intervalo omitem a série | unitário `test_codex_collector.py` |
| CA5 | `ordinaryUsageAllowed` `false`, `true`, `null` e ausente dão `blocked`, `free` e `unknown` em todas as séries; um `usedPercent` 100 com `null` continua `unknown` | unitário `test_codex_collector.py` |
| CA6 | Resposta sem nenhuma janela dá `waiting`; todo resultado das tabelas é construído sem `SnapshotContractError` e aceito por `merge_snapshot` | unitário `test_codex_collector.py` |
| CA7 | Schema drift: campo usado ausente, de tipo errado ou `null` não permitido dá `failed`/`schema_drift` com os achados; campo novo dá aviso em `ok`; mudar o tipo de um campo não usado (ex.: `credits` como texto, `rateLimitUpsell` como lista) não gera achado; um segredo sintético como valor, chave de mapa ou nome de campo novo não aparece nos achados | unitário `test_codex_collector.py` |
| CA8 | Com um app-server falso, a sequência de mensagens enviadas é exatamente a da seção "Consulta", nesta ordem, e notificações, pedidos do servidor e linhas que não são JSON antes das respostas são ignorados | subprocesso `tests/test_codex_app_server.py` |
| CA9 | Cada linha da tabela de situações da consulta, com o app-server falso: saída antes de responder, stdout fechado, erro JSON-RPC na resposta 0 e na 1, resposta sem `result`, `result` não objeto, arquivo sem permissão de execução, script com interpretador inexistente, linha acima de 1 MiB e mais de 4 MiB no total | subprocesso `test_codex_app_server.py` |
| CA10 | Timeout: com o prazo trocado pelo teste (o padrão de 45 s é conferido no código), um falso que não responde e um que lê e trava resultam em `timeout`, e a chamada termina em menos do prazo mais 3 s; um falso que ignora `SIGTERM` e cria um filho que dorme termina sem deixar nenhum dos dois processos vivos, tanto no timeout quanto depois de uma resposta normal | subprocesso `test_codex_app_server.py` |
| CA11 | Ambiente: o falso grava o próprio ambiente; só as variáveis da lista chegam; `OPENAI_API_KEY`, `CODEX_API_KEY` e uma variável com segredo sintético não chegam; com `--codex`, o diretório dele está na frente do `PATH`; os argumentos são exatamente `[<codex>, "app-server", "--stdio"]` | subprocesso `test_codex_app_server.py` |
| CA12 | Localização: sem `--codex`, acha o `codex` só pelo `PATH`, e com `PATH` sem ele dá `absent`; `--codex` relativo é tornado absoluto; inexistente, diretório ou sem permissão de execução dão `absent`; nenhum argumento ou variável repassada cita `fnm` | unitário e subprocesso `test_codex_app_server.py` |
| CA13 | Comando: cada linha da tabela "Saída" produz o código e a mensagem descritos, sem nada em stdout; em `absent` e `failed` o snapshot é gravado | subprocesso `tests/test_codex_cli.py` |
| CA14 | Última leitura válida: `ok` seguido de `timeout`, `process_error`, `schema_drift` e `absent` mantém as séries com o valor e o `observed_at` anteriores como `unavailable`, `last_success_at` intacto, `last_attempt_at` novo e o motivo; o `ok` seguinte limpa o motivo; uma série que deixou de vir fica `unavailable` | subprocesso `test_codex_cli.py` |
| CA15 | Intervalo mínimo: com o relógio controlado pelo teste, 29 s depois de `ok` pula e 30 s coleta; 119 s depois de `failed` pula e 120 s coleta; `last_attempt_at` no futuro coleta; `--force` coleta dentro do intervalo; a consulta pulada não inicia processo nem altera `snapshot.json` | unitário `test_codex_cli.py` |
| CA16 | Travas: com `collect.lock` ocupada, sai em menos de 1 s sem iniciar processo nem gravar; com `snapshot.lock` ocupada além de 5 s, sai com 1 e não grava; duas coletas simultâneas iniciam no máximo um app-server | subprocesso `test_codex_cli.py` |
| CA17 | `snapshot.json` corrompido, de `schema_version` desconhecida e de outro harness é regravado; diretório `0o700` e arquivo `0o600` mesmo com `umask` aberta; temporário de execução morta é removido | unitário `test_codex_cli.py` |
| CA18 | Segredos: um segredo sintético no stderr do falso, em `error.message`, em `error.data`, num campo novo e em `OPENAI_API_KEY` não aparece em `snapshot.json`, nos arquivos de `codex_cli/`, no stderr nem no stdout do METREO | subprocesso `test_codex_cli.py` |
| CA19 | Isolamento: com `claude_code/` preenchido, uma coleta `ok`, `failed` e `absent` do Codex não muda os bytes nem os horários de modificação dos arquivos dele | unitário `test_codex_cli.py` |
| CA20 | Na máquina do usuário, na branch: (a) no shell dele, `metreo codex collect --force` sai com 0 e grava as séries `5h` e `7d` com valores iguais a `100 − usedPercent` do `codex-usage` da baseline, lido em seguida; (b) com `env -i HOME=$HOME PATH=/usr/bin:/bin`, o comando dá `absent`, e com `--codex` apontando para um `codex` instalado pelo `fnm` dá `ok`; (c) depois de cada execução, não há processo `codex app-server` iniciado pelo METREO | manual — executado pelo agente na worktree da branch, com o Codex logado do usuário |
| CA21 | Os testes usam `HOME`, `XDG_STATE_HOME` e `PATH` temporários e um app-server falso gerado no diretório temporário; nenhum teste executa o `codex` real; `make lint` e `make test` passam, a fronteira de camadas é respeitada e não há dependência de runtime nova | comandos + leitura de `pyproject.toml` |

## Fora de escopo
- Agendar a coleta, repetir em laço ou dispará-la a partir de uma leitura de exibição (#9 a #11).
- Snapshot compartilhado entre coletores, histórico e retenção (#9). Aqui, só o `snapshot.json` do próprio coletor.
- Exibir o resultado, `--json` e snippets (#10).
- Desabilitar o harness (sem issue).
- Separar contas (`accountId`, `account/read`), créditos, `individualLimit`, `spendControlReached`, `rateLimitReachedType` e o banner de upsell.
- Tokens, custos e qualquer fallback por OAuth ou pelos endpoints web do ChatGPT (PRD, anti-escopo).
- Manter um app-server residente ou usar o daemon `codex app-server daemon`.
- Alterar o Resource Monitor ou o `codex-usage` da baseline.

## Desenho técnico
**Arquivos e módulos:**
- `src/metreo/collectors/codex_cli.py` (novo): formato esperado, troca dos campos não usados por `null`, mapeamento e montagem do `CollectionResult`. Funções puras, sem processo nem disco.
- `src/metreo/collectors/codex_app_server.py` (novo): localização do executável, ambiente filtrado e cliente JSON-RPC por subprocesso, com prazo e encerramento do grupo. Não importa `storage`.
- `src/metreo/storage/snapshots.py` (novo): `load_snapshot(path)` e `save_snapshot(path, snapshot)` sobre `serialization.to_dict`/`from_dict` e `files.write_atomic`. A #9 pode reaproveitar ou substituir.
- `src/metreo/interfaces/cli/codex.py` (novo): orquestração do comando (travas, intervalo, gravação e mensagens).
- `src/metreo/interfaces/cli/main.py`: subcomando `codex collect` com `--codex` e `--force`.
- `src/metreo/core/staleness.py`: atualizar o comentário. Os 180 s ficam para o Codex na SPEC-6, ainda provisórios até haver uma coleta periódica (#9 a #11).
- `README.md`: seção "Coleta do Codex CLI", com o comando, `--codex` para quem usa `fnm` ou `nvm`, o que é gravado, os códigos de saída e o que não é repassado ao Codex.
- `tests/test_codex_collector.py`, `tests/test_codex_app_server.py` e `tests/test_codex_cli.py` (novos). O app-server falso é um script Python gerado em `tmp_path` com o interpretador de `sys.executable` no `#!` e o cenário embutido, porque o ambiente filtrado não deixa passar variáveis de controle.

Nenhum arquivo é substituído. O empacotamento (`hatchling`, `src/metreo`) já inclui os módulos novos, e não há recurso de runtime fora do código.

**Dados:** em `<estado>/codex_cli/`: `snapshot.json` (forma de `serialization.to_dict`, `schema_version` da SPEC-4), `collect.lock` e `snapshot.lock`. Nenhum dado do Codex além das séries é gravado.

**Interfaces:**
- `codex_cli.SHAPE` e `codex_cli.build_result(result: object, *, attempted_at, observed_at, generation) -> CollectionResult`, que aplica schema drift e mapeamento.
- `codex_cli.failure_result(status, reason?, *, attempted_at, generation) -> CollectionResult` para `absent` e `failed`.
- `codex_app_server.resolve_executable(explicit: str | None, path_env: str | None, cwd: str) -> str | None`.
- `codex_app_server.child_env(environ: Mapping[str, str], explicit_dir: str | None) -> dict[str, str]`.
- `codex_app_server.read_rate_limits(executable: str, *, cwd: Path, env: Mapping[str, str], deadline: float = 45.0) -> RateLimitsRead`. Devolve `result` e o instante da resposta, ou levanta `CodexAbsent` ou `CodexFailure(reason: FailureReason)`, sem texto da fonte.
- `storage.snapshots.load_snapshot(path, harness) -> CollectorSnapshot | None` e `save_snapshot(path, snapshot) -> None`.
- `interfaces.cli.codex.collect(codex: str | None, force: bool, now: Callable[[], datetime] = ...) -> int`.

**Decisões:**
- Resolver o `codex` pelo `PATH`, com `--codex` opcional e sem `fnm exec` nem versão de Node fixada (recomendação da triagem). Sem `codex`, `absent`. Esse é o requisito de F1, e o `MET-P02` §2 aponta o `fnm exec --using 24` como o ponto a endurecer. Alternativa descartada: procurar nos diretórios do `fnm`, `nvm` ou `volta`, o que voltaria a acoplar o METREO.
- Com `--codex`, pôr o diretório dele na frente do `PATH` do processo, porque o `codex` do npm começa com `#!/usr/bin/env node` e o `node` do `fnm` fica no mesmo diretório. Alternativa descartada: pedir também o caminho do `node`, mais um parâmetro para o mesmo fim.
- Coleta única por comando, sob trava single-flight, combinada com `merge_snapshot` e gravada com escrita atômica em `codex_cli/` (recomendação da triagem; ADR 0002). Alternativa descartada: laço de polling próprio, que pertence às interfaces e à #9.
- Gravar o snapshot do próprio coletor, diferente da SPEC-5, que deixou o snapshot para a #9. Num coletor ativo, sem o snapshot não há onde preservar a última leitura válida pedida pela issue. Alternativa descartada: esperar a #9.
- Intervalo mínimo de 30 s, a mesma mínima da baseline (`MET-P02` §6), e de 120 s depois de falha, como backoff simples (PRD, eficiência operacional; ADR 0002, TTL). Alternativa descartada: backoff exponencial, que exigiria guardar um contador de falhas fora do contrato da #4.
- Prazo total de 45 s, o da baseline (`codex-usage`) e o do ADR 0002. Alternativa descartada: 60 s, que só alonga a espera numa falha.
- Cliente JSON-RPC em `collectors`, porque o processo é o próprio mecanismo de coleta e a TUI e o indicador podem reutilizá-lo sem importar a CLI. O disco fica em `storage` e a união na CLI, como na SPEC-5. Alternativa descartada: subprocesso na CLI, que obrigaria cada interface a repetir o cliente.
- Grupo de processos próprio, com `SIGTERM` e depois `SIGKILL` ao grupo, porque o `codex` do npm é um `node` que inicia o binário nativo como filho. Alternativa descartada: `terminate()` só no processo, que pode deixar o filho órfão.
- Ambiente por lista de permissões, incluindo `DBUS_SESSION_BUS_ADDRESS` (o Codex pode guardar a credencial no keyring) e as variáveis de proxy e certificados, que a consulta de rede usa (PRD, F1 regra 2). Alternativa descartada: herdar o ambiente inteiro, como a baseline.
- `excludeResetCreditDetails: true`, porque o próprio protocolo diz que o parâmetro serve a consultas em segundo plano e evita uma consulta extra de créditos. Alternativa descartada: omitir o parâmetro, que pede o detalhe que o METREO não usa.
- Não passar `--analytics-default-enabled`, porque o analytics do app-server fica desligado por padrão e o METREO não deve ligá-lo (PRD, privacidade). Alternativa descartada: nenhuma.
- Mapeamento de grupos e janelas a partir da baseline (`fabrica-monitor.py`, `codex()`), com `limit_group` por chave de `rateLimitsByLimitId` (recomendação da triagem). Ajuste em relação à triagem: sem o mapa, o grupo vem do `limitId` de `rateLimits` (hoje `codex`) e só cai para `default` sem ele, para a série não mudar de nome quando o mapa faltar. Alternativa descartada: juntar os grupos, o que misturaria franquias.
- Janelas `fixed`, porque cada uma informa um único `resetsAt`, como decidido para o Claude Code na SPEC-5. Alternativa descartada: `rolling`, que deixaria a série sem ciclo.
- `usedPercent` aceito como `number`, embora o protocolo declare inteiro, para um decimal futuro não quebrar a coleta. Alternativa descartada: `integer`, que transformaria essa mudança em `schema_drift`.
- Trocar por `null` os campos conhecidos que não são usados antes do schema drift, para uma mudança neles não derrubar a coleta, sem perder o aviso de campo novo. Alternativa descartada: declarar só os campos usados, o que geraria aviso permanente a cada leitura.
- `ordinaryUsageAllowed` como bloqueio de todas as séries, como na baseline (`_codex_blocked`). O protocolo proíbe inferir recuperação a partir de percentuais. Alternativa descartada: usar `rateLimitReachedType` por limite, que não tem semântica documentada de bloqueio.
- `account` ausente, sem chamar `account/read` (recomendação da triagem; SPEC-5). Fato novo: a resposta já traz `accountId` opcional, sem chamada extra. Alternativa descartada: usar o `accountId` para separar históricos depois de um `codex login` com outra conta. Ela fica para o multi-conta, e o valor seria gravado no estado.
- Falhas com motivo fixo do METREO, sem texto da fonte (recomendação da triagem; PRD, F1 regra 3). Erro JSON-RPC vira `process_error`, porque o código observado sem login é o genérico -32600, que não distingue autenticação. Alternativa descartada: `auth_error` por palavra na mensagem, que dependeria do texto do servidor.
- `complete_listing` falso, para um limite que deixar de vir ficar `unavailable` em vez de sumir, preservando a última leitura (PRD, F1 regra 3). Alternativa descartada: verdadeiro, que apagaria a série numa resposta parcial.
- Resposta válida sem janelas como `waiting`, e não como falha, porque a fonte respondeu sem franquia a informar. Alternativa descartada: `failed`/`invalid_response`, que acusaria erro onde não há.
- Manter os 180 s provisórios da SPEC-4 para `codex_cli` (recomendação da triagem). Alternativa descartada: definir agora sem uma coleta periódica para medir.

**Fontes da documentação:**
- Codex CLI 0.174.0 (instalado nesta máquina) — doc local: `codex app-server --help` (`--stdio` equivale a `--listen stdio://`; analytics desligado por padrão) e `codex app-server generate-json-schema` (`v2/GetAccountRateLimitsResponse.json`, `ClientRequest.json`, `ClientNotification.json`, `JSONRPCErrorError.json`). Sonda em 2026-12-07, só com a forma da resposta: resposta em menos de 0,5 s, notificação `remoteControl/status/changed` antes da resposta, `rateLimitsByLimitId` com a chave `codex`, janelas de 300 e 10080 min, `accountId` presente; sem login (`CODEX_HOME` vazio), erro -32600.
- Baseline (somente leitura): `~/.local/bin/codex-usage` e `fabrica-monitor.py` (`codex()`), além do `MET-P02` §2.
- Python 3.14, só biblioteca padrão (`subprocess`, `selectors`, `signal`, `shutil`, `os`) — não verificada.
- gh — não citado no desenho técnico.

**ADR:** nenhum. Segue os ADRs 0001 a 0003.

## Testes
`pytest`, com relógio e prazo por parâmetro, diretórios temporários e um app-server falso gerado por teste em `tmp_path`. Nenhum teste executa o `codex` real nem lê o `~/.codex` do usuário. Os testes de processo conferem por PID que o falso e o filho dele não existem mais. Comandos: `make lint`, `make test`. O CA20 roda à mão na worktree, antes do PR.

## Passos de produção
nenhum

## Riscos e dúvidas
- `codex app-server` é protocolo interno e marcado como experimental na ajuda. Um upgrade pode renomear campos ou métodos, e o schema drift transforma isso em `failed`/`schema_drift`, com a última leitura preservada.
- Sem login, ou com login por chave de API, o resultado é `process_error` ou `waiting`, sem uma mensagem que diga "faça login".
- Quem chama o comando num ambiente sem o `node` do `fnm` (cron, serviço) precisa do `--codex`. Sem ele, o resultado é `absent`, mesmo com o Codex instalado.
- Variáveis fora da lista que o Codex use (ex.: uma configuração própria por variável de ambiente) deixam de chegar e podem mudar o comportamento dele. A lista pode precisar crescer.
- Cada consulta sobe um app-server completo (rede, `node` e o binário). O custo real frente à baseline fica para a medição de M1 (PRD, riscos).
- O analytics do app-server segue a configuração do usuário em `config.toml`. Se ele o ativou, a consulta do METREO também é contada.
- `ordinaryUsageAllowed` é por conta. Se o Codex passar a informar bloqueio por limite, o mapeamento atual marca todas as séries juntas.
- Sem coleta periódica (#9 a #11), as séries ficam `stale` 180 s depois da última execução do comando.

## Histórico
- 2026-12-07: criação.

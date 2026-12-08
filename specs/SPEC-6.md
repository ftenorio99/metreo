# SPEC-6: Coletor nativo do Codex CLI via `codex app-server --stdio`, sem acoplamento fixo ao `fnm`

**Issue:** #6 · **PRD:** F1 (usa o contrato de F2) · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-07

## Contexto
O item 4 do fatiamento (`docs/prd.md`, M1) é o segundo coletor sobre o contrato da #4 ([SPEC-4](SPEC-4.md)). A baseline consulta o Codex por `codex app-server --stdio` (JSON-RPC: `initialize` → `initialized` → `account/rateLimits/read`), mas fixa `fnm exec --using 24` e repassa a mensagem de erro do servidor (`MET-P02` §2). F1 pede o mesmo mecanismo sem acoplamento a gerenciador de versão, com falhas isoladas, última leitura válida preservada e testes de contrato.

## Objetivo
`metreo codex collect` consulta o Codex instalado e grava um snapshot do contrato da #4 que preserva a última leitura válida em qualquer falha. O comando não depende do `fnm`, não deixa processo para trás, não gera telemetria própria e não repassa ao Codex variáveis fora de uma lista de permissões. As de proxy, que podem conter usuário e senha, passam por necessidade.

## Comportamento esperado

### Comando
| Comando | Efeito |
|---|---|
| `metreo codex collect [--codex <caminho>] [--force]` | faz no máximo uma consulta ao Codex e grava `codex_cli/snapshot.json` no diretório de estado |

O diretório de estado é o de `files.state_dir()` (`$XDG_STATE_HOME/metreo`, ou `~/.local/state/metreo` sem caminho absoluto na variável). O subdiretório `codex_cli/` é criado como `0o700` com `ensure_private_dir`, e os arquivos ficam `0o600`.

Passos, nesta ordem:
0. **Validação de `--codex`:** o caminho dado é tornado absoluto a partir do diretório atual, sem resolver links. Se não for arquivo regular executável (`os.path.isfile` e `os.access(..., X_OK)`), ou se o diretório dele contiver `:` (quebraria o `PATH`), é erro de uso: sai com 2, sem travar, consultar nem gravar (tabela "Saída").
1. **Single-flight:** tenta a trava `codex_cli/collect.lock` sem esperar (prazo = agora). Ocupada: outra coleta está em andamento, e sai sem consultar nem gravar.
2. **Intervalo mínimo:** lê o snapshot sob a trava curta `codex_cli/snapshot.lock` (prazo de 5 s) e solta a trava antes do passo 3 (ADR 0002: nunca durante subprocessos). Trava ocupada além do prazo: sai com 1, sem consultar nem gravar. Sem `--force`, a consulta é pulada quando `0 ≤ agora − last_attempt_at < intervalo`. A diferença exatamente 0 pula. O intervalo é de 120 s depois de `failed` e de 30 s depois de qualquer outro estado. Exatamente no intervalo, coleta. `last_attempt_at` no futuro (relógio corrigido para trás) não pula. Sem snapshot, coleta. `--force` ignora o intervalo, mas não a trava do passo 1.
3. **Localização:** com `--codex`, usa o caminho validado no passo 0. Sem `--codex`, usa `shutil.which("codex")` com o `PATH` do processo. Sem resultado, `absent`. Nunca executa `fnm`, `nvm` nem `volta`, e não acrescenta diretórios deles ao `PATH` além do diretório de `--codex`.
4. **Consulta** (seção "Consulta ao app-server"), com prazo total de 45 s desde o início do processo.
5. **Resultado:** converte a resposta num `CollectionResult` (seções "Formato esperado", "Mapeamento" e "Conta").
6. **Gravação:** sob `snapshot.lock` (prazo de 5 s), remove os temporários com o prefixo de `files.TEMP_PREFIX` em `codex_cli/`, relê o snapshot anterior, aplica `merge_snapshot(anterior, resultado, agora)` e grava `snapshot.json` com `write_atomic`. Trava ocupada além do prazo: sai com 1 e não grava. `attempted_at` é o início do passo 3. `generation` é a do snapshot lido no passo 2, ou 0 sem snapshot.

Um `snapshot.json` ilegível, de versão desconhecida ou de outro harness é tratado como ausente e regravado. Um erro do sistema operacional ao criar o diretório, ler ou gravar (ex.: permissão) não é tratado como ausente: sai com 1, sem gravar.

**Sinais e erros inesperados:** do passo 1 ao fim do passo 5, `SIGTERM`, `SIGINT` e `SIGHUP` são tratados pelo METREO. Durante a consulta, o grupo do app-server é encerrado como em "Fim". Depois, o comando sai com 128 + número do sinal (143, 130 e 129), com uma linha fixa e sem gravar. As travas são soltas pelo fim do processo. No passo 6, os três sinais voltam ao padrão do sistema (`SIG_DFL`, inclusive o `SIGINT`, sem `KeyboardInterrupt`), e a escrita atômica garante o arquivo anterior ou o novo inteiro. Um temporário que sobrar é removido na próxima gravação. Uma exceção inesperada durante a consulta ou a conversão vira `failed`/`internal_error`, como na tabela de situações. Fora disso, sai com 1 e uma linha fixa, sem traceback.

### Consulta ao app-server
- **Processo:** argumentos exatamente `[<codex>, "app-server", "--stdio", "-c", "analytics.enabled=false", "-c", "otel.exporter=\"none\"", "-c", "otel.trace_exporter=\"none\"", "-c", "otel.metrics_exporter=\"none\""]` (seção "Política de telemetria"), sem shell. O processo roda com `start_new_session=True` (grupo próprio), `close_fds=True` e diretório atual `codex_cli/` do estado. stdin e stdout vão por pipe e stderr vai para `/dev/null`, sem nunca ser lido.
- **Ambiente:** só estas variáveis do processo do METREO, quando existem:
  - `PATH`, `HOME`, `USER`, `LOGNAME`, `LANG`, `LANGUAGE`, `LC_ALL`, `LC_CTYPE`, `TZ`, `TMPDIR`;
  - `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`;
  - `CODEX_HOME`, `CODEX_SQLITE_HOME`, `CODEX_CA_CERTIFICATE`, `SSL_CERT_FILE`, `SSL_CERT_DIR`;
  - `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` e `ALL_PROXY`, em maiúsculas e minúsculas.

  Com `--codex`, o diretório do caminho dado vai na frente do `PATH` (ou é o `PATH` inteiro, se ele faltar), para o `#!/usr/bin/env node` achar o `node` instalado junto. Nenhuma outra variável passa. Ficam de fora, entre outras, `OPENAI_API_KEY`, `CODEX_API_KEY`, `CODEX_ACCESS_TOKEN` e `NODE_EXTRA_CA_CERTS`, que não tem efeito no binário nativo.
- **Mensagens enviadas:** uma por linha, em JSON, nesta sequência:
  1. `{"method":"initialize","id":0,"params":{"clientInfo":{"name":"metreo","title":"METREO","version":<__version__>},"capabilities":{"optOutNotificationMethods":["remoteControl/status/changed"]}}}`, e espera a resposta 0;
  2. `{"method":"initialized"}`;
  3. `{"method":"account/rateLimits/read","id":1,"params":{"excludeResetCreditDetails":true}}`, e espera a resposta 1.
- **Leitura:** cada linha recebida é decodificada em UTF-8 e lida com `json.loads`. As constantes `NaN` e `Infinity` são aceitas na leitura e tratadas pelo schema drift.

| Linha recebida | Tratamento |
|---|---|
| não é UTF-8 válido, não é JSON ou estoura a recursão do leitor (`RecursionError`) | ignorada |
| JSON que não é objeto (ex.: `[1]`, `1`) | ignorada |
| objeto com `method` e sem `id` (notificação; ex.: `configWarning`) | ignorada |
| objeto com `method` e `id` inteiro ou texto (pedido do servidor), com qualquer valor de `id` | respondido com `{"id":<id recebido>,"error":{"code":-32601,"message":"metreo: método não suportado"}}` e nunca tomado como resposta |
| objeto com `method` e `id` de outro tipo | ignorada |
| objeto sem `method`, com `type(id) is int` e `id` igual ao esperado | resposta esperada (`true` e `1.0` não contam como 1) |
| qualquer outro objeto | ignorada |

- **Limites de tamanho:** uma linha tem no máximo 1 MiB (1.048.576 bytes) sem contar o `\n`. Uma linha final sem `\n` antes do fim do stdout conta igual. O total lido no stdout, com os `\n`, tem no máximo 4 MiB (4.194.304 bytes). Exatamente no limite, aceita. Um byte acima, `invalid_response`.
- **Fim:** depois da resposta 1, ou em qualquer falha ou sinal, o METREO:
  1. fecha o stdin;
  2. envia `SIGTERM` ao grupo;
  3. espera até 2 s a saída do líder **sem recolhê-lo** (`os.waitid` com `WNOWAIT`);
  4. envia `SIGKILL` ao grupo;
  5. só então recolhe o líder.

  `ProcessLookupError` no `killpg` não é falha, porque o processo pode já ter saído ao ver o stdin fechado. Recolher o líder só depois do `SIGKILL` impede que o PGID seja reaproveitado por outro processo antes do sinal. Nenhum processo do grupo sobra, inclusive filhos.

| Situação | Resultado |
|---|---|
| `FileNotFoundError` ao executar, e o executável não existe mais | `absent` |
| `FileNotFoundError` ao executar, e o executável ainda existe (interpretador do `#!` inexistente) | `failed`, `process_error`, com a mensagem de interpretador |
| processo sai com 127 antes da resposta esperada (`#!/usr/bin/env node` sem `node`) | `failed`, `process_error`, com a mensagem de interpretador |
| não executa (`PermissionError`, `ENOEXEC`, outro `OSError`) | `failed`, `process_error` |
| processo encerra (outro código) ou fecha o stdout antes da resposta esperada, ou o stdin quebra (`BrokenPipeError`) | `failed`, `process_error` |
| resposta 0 ou 1 com `error` (ex.: sem login, código -32600), mesmo com `result` junto | `failed`, `process_error` |
| resposta 0 sem `result` nem `error` | `failed`, `invalid_response` |
| resposta 1 sem `error`, e sem `result` ou com `result` que não é objeto | `failed`, `invalid_response` |
| linha ou total acima do limite de tamanho | `failed`, `invalid_response` |
| 45 s desde o início do processo sem a resposta 1 (no próprio limite, já é timeout) | `failed`, `timeout` |
| exceção inesperada do METREO durante a consulta ou a conversão | `failed`, `internal_error` |

O texto de `error.message`, `error.data`, stderr e da exceção nunca é guardado, impresso nem registrado. A mensagem de interpretador é um texto fixo do METREO.

### Política de telemetria
- **O que chega à OpenAI:** a chamada `account/rateLimits/read` faz o app-server consultar o backend com a credencial do Codex do usuário, que o METREO nunca lê. O `clientInfo` (`name` `metreo`, `title` `METREO`, versão) entra no user agent dessa chamada (campo `userAgent` da resposta do `initialize`). Assim a consulta se identifica como sendo do METREO.
- **Analytics e OpenTelemetry desligados para a consulta do METREO:** os quatro `-c` dos argumentos desligam o analytics da OpenAI e os exportadores OTEL de logs, traces e métricas. Eles têm precedência sobre o `config.toml` do usuário, valem só para esse processo e não alteram o arquivo. O METREO nunca passa `--analytics-default-enabled`.
- **Sem exposição a experimento:** `supportsLunaReserve` não é enviado. Enviado, ele autorizaria o backend a registrar participação num experimento.
- **Menos dados da máquina:** `optOutNotificationMethods` suprime a notificação `remoteControl/status/changed`, que traz o nome da máquina e o `installationId`.
- **O que o METREO guarda:** só as séries e o pseudônimo da conta (seção "Conta"). Nada do que o app-server envia é registrado em log.
- **Fora do controle do METREO:** a cada início, o app-server grava no `CODEX_HOME` (bancos sqlite, inclusive de logs locais) e sincroniza plugins pela rede (seção "Riscos").

### Formato esperado (schema drift)
O verificador da SPEC-4 (`check_shape`) roda sobre `result`. Antes dele, os campos conhecidos que o METREO não usa são trocados por `null`, para uma mudança neles não quebrar a coleta. Um campo novo continua aparecendo como `unknown_fields`.
- **Não usados, trocados por `null`:** na raiz, `rateLimitResetCredits` e `rateLimitUpsell`. Em cada limite, `limitName`, `normalModelSlug`, `credits`, `individualLimit`, `spendControlReached`, `planType` e `rateLimitReachedType`. Todos são declarados como opcionais e aceitam `null`.
- **Usados:**

| Caminho | Nó |
|---|---|
| `rateLimits` | limite, obrigatório |
| `rateLimitsByLimitId` | `MapOf(limite)`, opcional, aceita `null` |
| `ordinaryUsageAllowed` | `boolean`, opcional, aceita `null` |
| `accountId` | `string`, opcional, aceita `null` |
| limite → `limitId` | `string`, opcional, aceita `null` |
| limite → `primary`, `secondary` | janela, opcionais, aceitam `null` |
| janela → `usedPercent` | `number`, obrigatório |
| janela → `windowDurationMins`, `resetsAt` | `integer`, opcionais, aceitam `null` |

Com quebra, o resultado é `failed` com `schema_drift` e os achados. NaN e infinito (inclusive um número como `1e400`, que vira infinito na leitura) são quebra (`non_finite`), como diz a SPEC-4, e nunca chegam ao mapeamento. Sem quebra, os avisos vão no resultado só quando ele é `ok`. Em `waiting` e em `failed` com outro motivo, eles são descartados, e o `merge_snapshot` mantém os anteriores (`merge.py:69` só aceita achados em `ok` ou em `failed`/`schema_drift`).

### Mapeamento
- **Grupos:** com `rateLimitsByLimitId` objeto e não vazio, cada chave é um `limit_group` e `rateLimits` é ignorado, por ser espelho de um deles. Uma chave fora de `[A-Za-z0-9_.-]{1,64}` (64 caracteres aceitos, 65 não) descarta o limite dela. Com todas as chaves inválidas, não se volta para `rateLimits`. Um mapa com mais de 64 chaves resulta em `failed`/`invalid_response`, como teto contra respostas que acumulariam séries. Sem o mapa (ausente, `null` ou `{}`), vale `rateLimits`, com `limit_group` igual ao `limitId` dele quando esse valor é válido, ou `default`.
- **Janelas:** `primary` e `secondary` de cada limite. `null` ou ausente não gera série.

| `windowDurationMins` | `window` | `window_duration` | `window_kind` |
|---|---|---|---|
| inteiro positivo múltiplo de 1440 | `<n/1440>d` | minutos × 60 | `fixed` |
| inteiro positivo múltiplo de 60 (e não de 1440) | `<n/60>h` | minutos × 60 | `fixed` |
| outro inteiro positivo | `<n>m` | minutos × 60 | `fixed` |
| `null` ou ausente | `unknown` | ausente | `unknown` |
| zero ou negativo | série omitida | — | — |

  Exemplos: 300 → `5h`, 10080 → `7d`, 1440 → `1d`, 60 → `1h`, 90 → `90m`. Uma quantidade com mais de 9 dígitos na unidade final (ex.: 1000000000 → `1000000000m`) não cabe no contrato (`[1-9][0-9]{0,8}`) e a série é omitida.
- **Colisão:** se `primary` e `secondary` do mesmo limite dão a mesma `window`, elas usam os `limit_group` `<grupo>.primary` e `<grupo>.secondary`. Cada série com identidade inválida é omitida sozinha. Exemplos: um grupo de 54 caracteres gera as duas séries; um de 55 gera só a `.primary`, porque `.secondary` passa de 64; um de 57 não gera nenhuma das duas. Uma série que ainda se repita é omitida em todas as ocorrências.
- **`resets_at`:** `resetsAt` em segundos Unix, convertido para UTC. `null` ou ausente fica ausente. Zero, negativo ou fora do intervalo de `datetime` (`OverflowError`, `ValueError`, `OSError`) omite a série.
- **Valor:** `remaining_percent = 100 − usedPercent`, com `usedPercent` de 0 a 100, inclusive. Um decimal dentro da faixa vale (50.5 → 49.5). Fora da faixa, inclusive `100.0000001` e `-0.0000001`, a série vai sem valor (`availability` `unavailable`), conforme a regra de "valor fora do contrato" da SPEC-4. Não há tolerância de arredondamento: o protocolo declara inteiro, e uma fronteira fracionária é erro da fonte.
- **Bloqueio:** `ordinaryUsageAllowed` `false` → `blocked`; `true` → `free`; `null` ou ausente → `unknown`. Vale para todas as séries da resposta e nunca é inferido do percentual.
- **Demais campos:** `precision` `native`, `completeness` `complete`, `source` `codex_app_server`. Série com valor: `availability` `available` e `observed_at` igual ao instante em que a resposta 1 chegou. Série sem valor: `availability` `unavailable` e `observed_at` ausente (`snapshot.py:202`). `complete_listing` é sempre falso.

Avaliação do resultado, na ordem (a primeira linha que vale decide). "Janelas da fonte" conta `primary` e `secondary` não nulas de todos os limites considerados, inclusive os descartados por chave inválida:

| Resposta válida | Resultado |
|---|---|
| nenhuma janela da fonte (ex.: conta sem franquia informada) | `waiting` |
| há janelas da fonte, mas todas as séries foram omitidas (duração ≤ 0, `resetsAt` inválido, identidade inválida ou chaves todas inválidas) | `failed`, `invalid_response` |
| há séries, mas nenhuma com valor válido nem bloqueio informado | `failed`, `invalid_response` (SPEC-4) |
| demais casos | `ok` |

### Conta
O `accountId` da resposta só qualifica a identidade das séries. O METREO não gerencia contas.
- Com `accountId` texto não vazio, todas as séries da resposta recebem `account` = `acct-` seguido dos 16 primeiros dígitos hexadecimais do SHA-256 do `accountId` em UTF-8. É um pseudônimo estável, que sempre cabe em `[A-Za-z0-9_.@+-]{1,128}`.
- Com `accountId` `null`, ausente ou vazio, `account` fica ausente.
- O `accountId` em si nunca é gravado, impresso nem registrado.
- Depois de um `codex login` com outra conta, as séries novas têm outra identidade. As da conta anterior ficam `unavailable` com a última leitura dela (`complete_listing` falso), sem se misturar com as da conta atual. Ficam até a retenção da #9.
- O METREO não escolhe, configura, lista, alterna nem soma contas, e não chama `account/read`.

### Saída
Nada em stdout. Em stderr, no máximo uma linha, sempre de texto fixo do METREO:

| Situação | Código | stderr |
|---|---|---|
| `ok` | 0 | nada |
| `waiting` | 0 | `codex: a resposta não trouxe nenhuma janela de limite` |
| consulta pulada pelo intervalo mínimo | 0 | nada |
| outra coleta em andamento | 0 | `codex: outra coleta já está em andamento` |
| `absent` sem `--codex` | 1 | `codex: executável não encontrado no PATH; indique-o com --codex` |
| `absent` com `--codex` (o arquivo sumiu depois da validação) | 1 | `codex: o caminho de --codex deixou de existir` |
| `failed`, `process_error` por interpretador ausente | 1 | `codex: falha na coleta (process_error): o interpretador do codex (ex.: node) não foi encontrado` |
| demais `failed` | 1 | `codex: falha na coleta (<motivo>)`, com o valor de `FailureReason` |
| estado inacessível: `snapshot.lock` ocupada além do prazo no passo 2 ou 6, ou erro do sistema ao criar o diretório, ler ou gravar | 1 | `codex: não foi possível acessar o estado do METREO` (nada gravado) |
| erro inesperado fora da consulta e da conversão | 1 | `codex: erro interno do METREO` |
| `--codex` não é arquivo regular executável | 2 | `codex: o caminho de --codex não é um executável` |
| diretório de `--codex` com `:` | 2 | `codex: o diretório de --codex não pode conter ':'` |
| `SIGTERM`, `SIGINT` ou `SIGHUP` do passo 1 ao 5 | 143, 130, 129 | `codex: coleta interrompida` |

Nos casos `absent` e `failed`, o snapshot é gravado antes da mensagem. Opção desconhecida segue o erro padrão do `argparse` (código 2).

### Isolamento
A coleta do Codex só lê e grava em `codex_cli/` e não toca em `claude_code/` nem em arquivos de outro coletor. Uma falha dela não muda o estado dos outros.

## Telas
nenhuma (Interface: não)

## Critérios de aceite
| ID | Critério | Verificação |
|---|---|---|
| CA1 | Uma resposta com `rateLimitsByLimitId` de dois limites e janelas de 300 e 10080 min gera quatro séries `codex_cli`: `5h`/`7d`, `fixed`, `remaining_percent = 100 − usedPercent`, `resets_at` em UTC, `source` `codex_app_server` e `account` igual ao pseudônimo do `accountId`. Nesse caso `rateLimits` é ignorado | unitário `tests/test_codex_collector.py` |
| CA2 | Sem `rateLimitsByLimitId` (ausente, `null` ou `{}`), vale `rateLimits` com o `limitId` como grupo; `limitId` ausente, `null` ou inválido usa `default`. Chave de 64 caracteres é aceita e de 65 descarta só aquele limite. Mapa com todas as chaves inválidas e com janelas dá `failed`/`invalid_response`, sem voltar para `rateLimits`. Mapa de 64 chaves é aceito e de 65 dá `failed`/`invalid_response` | unitário `test_codex_collector.py` |
| CA3 | Cada linha da tabela de `windowDurationMins`: 1440 → `1d`, 60 → `1h`, 90 → `90m`, 0 e −5 omitem a série, `null` dá `unknown`. 999999999 → `999999999m` é aceito e 1000000000 omite a série. Na colisão, grupos de 54, 55 e 57 caracteres geram as duas séries, só `.primary` e nenhuma, e a série que ainda se repete é omitida | unitário `test_codex_collector.py` |
| CA4 | `usedPercent` 0 e 100 dão 100% e 0%; 50.5 dá 49.5. −1, 101, `100.0000001` e `-0.0000001` dão série sem valor, `unavailable` e sem `observed_at`. `resetsAt` `null` fica ausente; 0, negativo e fora do intervalo omitem a série | unitário `test_codex_collector.py` |
| CA5 | `ordinaryUsageAllowed` `false`, `true`, `null` e ausente dão `blocked`, `free`, `unknown` e `unknown` em todas as séries; `usedPercent` 100 com `null` continua `unknown` | unitário `test_codex_collector.py` |
| CA6 | Cada linha da tabela de avaliação, na ordem: sem janelas dá `waiting`; janelas presentes e todas omitidas (por duração ≤ 0, por `resetsAt` inválido e por chaves todas inválidas) dão `failed`/`invalid_response`; séries sem valor e sem bloqueio dão `failed`/`invalid_response`; com bloqueio informado e sem valor, `ok`. Com um campo novo, `waiting` e `failed`/`invalid_response` saem sem achados, e o snapshot combinado mantém os achados anteriores. Todo resultado é construído sem `SnapshotContractError` e aceito por `merge_snapshot` | unitário `test_codex_collector.py` |
| CA7 | Schema drift: campo usado ausente, de tipo errado ou `null` não permitido dá `failed`/`schema_drift` com os achados. `usedPercent` `NaN`, `Infinity` e `1e400` e `accountId` numérico também dão `schema_drift`. Campo novo dá aviso em `ok`. Mudar o tipo de um campo não usado (ex.: `credits` como texto, `rateLimitUpsell` como lista) não gera achado. Um segredo sintético como valor, chave de mapa ou nome de campo novo não aparece nos achados | unitário `test_codex_collector.py` |
| CA8 | Conta: o pseudônimo é `acct-` mais os 16 primeiros hexadecimais do SHA-256 do `accountId`. O mesmo `accountId` em duas coletas dá as mesmas séries. Um `accountId` diferente gera séries novas, e as anteriores ficam `unavailable` com o valor antigo. `null`, ausente e `""` deixam `account` ausente. O `accountId` sintético não aparece em nenhum arquivo de `codex_cli/` nem nas saídas | unitário `test_codex_collector.py` e subprocesso `tests/test_codex_cli.py` |
| CA9 | Com um app-server falso, as mensagens enviadas são exatamente as três da seção "Consulta", nesta ordem, com `capabilities` e sem `supportsLunaReserve`. Cada linha da tabela de leitura é tratada como descrito: notificação, linha que não é JSON, `[1]`, bytes inválidos em UTF-8 e JSON aninhado além da recursão são ignorados. Pedidos do servidor com `id` 0 e com `id` 1 antes das respostas recebem o erro -32601 e não são tomados como resposta. Respostas com `id` `true` e `1.0` não são a resposta 1 | subprocesso `tests/test_codex_app_server.py` |
| CA10 | Cada linha da tabela de situações da consulta, com o app-server falso: executável removido antes da execução (`absent`); `#!` absoluto para interpretador inexistente e `#!/usr/bin/env <inexistente>` (`process_error` com a indicação de interpretador); arquivo sem permissão de execução; saída com outro código antes de responder; stdout fechado; erro JSON-RPC na resposta 0 e na 1, inclusive com `result` junto; resposta 0 sem `result` nem `error`; resposta 1 sem `result` e com `result` não objeto | subprocesso `test_codex_app_server.py` |
| CA11 | Limites de tamanho: uma linha de exatamente 1.048.576 bytes sem o `\n` é aceita e uma de 1.048.577 dá `invalid_response`, também como linha final sem `\n`; um total de exatamente 4.194.304 bytes é aceito e um de 4.194.305 dá `invalid_response` | subprocesso `test_codex_app_server.py` |
| CA12 | Timeout: com relógio monotônico injetado, 44,999 s sem resposta continua esperando e 45 s dá `timeout`. Com prazo curto e relógio real, um falso que não responde e um que lê e trava dão `timeout` em menos do prazo mais 3 s. Um teste confere que o padrão de `timeout` é 45,0. Um falso que ignora `SIGTERM` e cria um filho que dorme termina sem deixar os dois vivos, no timeout e depois de uma resposta normal, conferido por `/proc/<pid>/stat` ausente ou fora do estado `Z`, com espera curta. Um falso que sai logo depois da resposta não gera erro no encerramento | subprocesso `test_codex_app_server.py` |
| CA13 | Sinais: `SIGTERM`, `SIGINT` e `SIGHUP` enviados ao METREO durante um falso que trava fazem o comando sair com 143, 130 e 129 e `codex: coleta interrompida`. O grupo do falso deixa de existir e `snapshot.json` não muda. Uma exceção forçada fora da consulta sai com 1 e `codex: erro interno do METREO`, sem traceback | subprocesso `test_codex_cli.py` |
| CA14 | Ambiente e argumentos: o falso grava o próprio ambiente, argumentos e diretório atual. Só as variáveis da lista chegam, inclusive `CODEX_CA_CERTIFICATE` e `CODEX_SQLITE_HOME`. `OPENAI_API_KEY`, `CODEX_API_KEY`, `CODEX_ACCESS_TOKEN`, `NODE_EXTRA_CA_CERTS` e uma variável com segredo sintético não chegam. Com `--codex`, o diretório dele está na frente do `PATH`. Os argumentos são exatamente os da seção "Consulta", com os quatro `-c`, e o diretório atual é `codex_cli/` | subprocesso `test_codex_app_server.py` |
| CA15 | Localização: sem `--codex`, acha o `codex` só pelo `PATH`, e com `PATH` sem ele dá `absent`. `--codex` relativo é tornado absoluto. `--codex` inexistente, diretório, sem permissão de execução ou em diretório com `:` sai com 2, sem iniciar processo, sem tocar `collect.lock` e sem gravar. O único processo iniciado é o executável localizado (nunca `fnm`, `nvm` nem `volta`), e o único diretório acrescentado ao `PATH` é o de `--codex` | unitário e subprocesso `test_codex_app_server.py` e `test_codex_cli.py` |
| CA16 | Comando: cada linha da tabela "Saída" produz o código e a mensagem descritos, sem nada em stdout; em `absent` e `failed` o snapshot é gravado | subprocesso `test_codex_cli.py` |
| CA17 | Última leitura válida: `ok` seguido de `timeout`, `process_error`, `schema_drift` e `absent` mantém as séries com o valor e o `observed_at` anteriores, como `unavailable`, com `last_success_at` intacto, `last_attempt_at` novo e o motivo. O `ok` seguinte limpa o motivo. Uma série que deixou de vir fica `unavailable` | subprocesso `test_codex_cli.py` |
| CA18 | Intervalo mínimo, com o relógio controlado pelo teste: diferença 0 pula; 29 s depois de `ok` pula e 30 s coleta; 119 s depois de `failed` pula e 120 s coleta; `last_attempt_at` no futuro coleta; `--force` coleta dentro do intervalo. A consulta pulada não inicia processo nem altera `snapshot.json` | unitário `test_codex_cli.py` |
| CA19 | Travas: com `collect.lock` ocupada, sai com 0 em menos de 1 s, sem iniciar processo nem gravar. Com `snapshot.lock` ocupada além de 5 s no passo 2, sai com 1 sem iniciar processo; no passo 6, sai com 1 e não grava. Duas coletas simultâneas iniciam no máximo um app-server. Durante a consulta, outro processo obtém `snapshot.lock` (a trava foi solta antes do passo 3). O falso lista os próprios descritores e nenhum aponta para `collect.lock` ou `snapshot.lock` | subprocesso `test_codex_cli.py` |
| CA20 | `snapshot.json` corrompido, de `schema_version` desconhecida e de outro harness é regravado. Sem permissão de leitura no arquivo, sai com 1 sem gravar. O diretório fica `0o700` e o arquivo `0o600`, mesmo com `umask` aberta. O temporário de uma execução morta é removido no passo 6 | unitário `test_codex_cli.py` |
| CA21 | Segredos: um segredo sintético no stderr do falso, em `error.message`, em `error.data`, num campo novo, no `accountId` e em `OPENAI_API_KEY` não aparece em `snapshot.json`, nos arquivos de `codex_cli/`, no stderr nem no stdout do METREO | subprocesso `test_codex_cli.py` |
| CA22 | Isolamento: com `claude_code/` preenchido, uma coleta `ok`, `failed` e `absent` do Codex não muda os bytes nem os horários de modificação dos arquivos dele | unitário `test_codex_cli.py` |
| CA23 | Obsolescência: `DEFAULT_POLICIES[Harness.CODEX_CLI]` é de 180 s, e o comentário de `staleness.py` o registra como decidido na SPEC-6, não como provisório | unitário `test_codex_collector.py` + leitura do diff |
| CA24 | Homologação na máquina do usuário, na branch, roteiro "Homologação" abaixo: (a) três rodadas no máximo, cada uma com baseline, METREO e baseline, até uma rodada em que, para `5h` e `7d`, o `resets_at` do METREO difere em até 60 s do das duas leituras da baseline e o `usedPercent` do METREO fica entre os dois da baseline, inclusive. Nessa rodada, `account` é igual ao pseudônimo do `accountId` da baseline e `drift_findings` está vazio. (b) Com o ambiente reduzido, sem `--codex` dá `absent` e saída 1; com `--codex` apontando para o `codex` do `fnm`, dá `ok` e saída 0. (c) Depois de cada execução, nenhum processo tem como diretório atual o `codex_cli/` do estado temporário | manual — executado pelo agente na worktree da branch, com o Codex logado do usuário, antes do PR |
| CA25 | Os testes usam `HOME`, `XDG_STATE_HOME` e `PATH` temporários e um app-server falso gerado no diretório temporário; nenhum teste executa o `codex` real nem lê o `~/.codex`; `make lint` e `make test` passam, a fronteira de camadas é respeitada e não há dependência de runtime nova | comandos + leitura de `pyproject.toml` |

### Homologação (CA24)
Na worktree `<wt>` = `/home/fernando/projetos/metreo/.worktrees/6`, depois de `make install`, num shell do usuário com o `codex` no `PATH`:
```bash
M="<wt>/.venv/bin/metreo"; S="$(mktemp -d)"; CX="$S/metreo/codex_cli"
lim() { jq -c '.limits.rateLimitsByLimitId.codex // .limits.rateLimitsByLimitId[] | {p: (.primary|{usedPercent,resetsAt}), s: (.secondary|{usedPercent,resetsAt})}'; }
acct() { jq -r '.limits.accountId' | tr -d '\n' | sha256sum | cut -c1-16 | sed 's/^/acct-/'; }
procs() { for p in /proc/[0-9]*; do [ "$(readlink "$p/cwd" 2>/dev/null)" = "$CX" ] && echo "${p#/proc/}"; done; }
# (a) uma rodada
codex-usage | lim                                    # B1
XDG_STATE_HOME="$S" "$M" codex collect --force; echo "saída $?"
jq -c '{drift_findings, m: [.metrics[] | {account, limit_group, window, remaining_percent, resets_at}]}' "$CX/snapshot.json"
codex-usage | lim                                    # B2
codex-usage | acct                                   # pseudônimo esperado, sem imprimir o accountId
procs                                                # (c): vazio
# (b)
env -i HOME="$HOME" XDG_STATE_HOME="$S" PATH=/usr/bin:/bin "$M" codex collect --force; echo "saída $?"; procs
env -i HOME="$HOME" XDG_STATE_HOME="$S" PATH=/usr/bin:/bin "$M" codex collect --force --codex "$(command -v codex)"; echo "saída $?"; procs
```
- **Consumo simultâneo:** outra sessão do Codex ativa durante a rodada pode consumir franquia entre as leituras. Por isso o critério é o intervalo `B1 ≤ METREO ≤ B2` no `usedPercent` (em `remaining_percent`, `100 − B2 ≤ METREO ≤ 100 − B1`), e não a igualdade. Com `B1 = B2`, ele exige igualdade.
- **Renovação no meio da rodada:** um `resets_at` que muda mais de 60 s entre as leituras invalida a rodada, que é repetida.
- **Registro:** são registrados só percentuais, horários de renovação, códigos de saída, o resultado da comparação do pseudônimo (igual ou diferente) e a lista de processos. O `accountId` e a saída completa do `codex-usage` não são exibidos.
- **Estado:** o estado temporário `$S` é apagado no fim. O estado real `~/.local/state/metreo` não é tocado.

## Fora de escopo
- Agendar a coleta, repetir em laço ou dispará-la a partir de uma leitura de exibição (#9 a #11).
- Snapshot compartilhado entre coletores, histórico e retenção (#9). Aqui, só o `snapshot.json` do próprio coletor.
- Exibir o resultado e o pseudônimo da conta, `--json` e snippets (#10).
- Desabilitar o harness (sem issue).
- Gerenciar várias contas: escolher, configurar, listar, alternar ou somar contas, e chamar `account/read`. Aqui o `accountId` só qualifica as séries.
- Créditos, `individualLimit`, `spendControlReached`, `rateLimitReachedType` e o banner de upsell.
- Tokens, custos e qualquer fallback por OAuth ou pelos endpoints web do ChatGPT (PRD, anti-escopo).
- Manter um app-server residente ou usar o daemon `codex app-server daemon`.
- Alterar o `config.toml` do usuário, o Resource Monitor ou o `codex-usage` da baseline.

## Desenho técnico
**Arquivos e módulos:**
- `src/metreo/collectors/codex_cli.py` (novo): formato esperado, troca dos campos não usados por `null`, mapeamento, pseudônimo da conta e montagem do `CollectionResult`. Funções puras, sem processo nem disco.
- `src/metreo/collectors/codex_app_server.py` (novo): validação e localização do executável, ambiente filtrado, argumentos fixos e cliente JSON-RPC por subprocesso, com limites, prazo e encerramento do grupo. Não importa `storage`.
- `src/metreo/storage/snapshots.py` (novo): `load_snapshot(path, harness)` e `save_snapshot(path, snapshot)` sobre `serialization.to_dict`/`from_dict` e `files.write_atomic`. A #9 pode reaproveitar ou substituir.
- `src/metreo/interfaces/cli/codex.py` (novo): orquestração do comando (validação, travas, intervalo, sinais, gravação e mensagens).
- `src/metreo/interfaces/cli/main.py`: subcomando `codex collect` com `--codex` e `--force`.
- `src/metreo/core/staleness.py`: atualizar o comentário. Os 180 s do Codex passam a ser os decididos na SPEC-6, e os 180 s dos coletores restantes (#7 e #8) seguem provisórios.
- `README.md`: seção "Coleta do Codex CLI", com:
  - o comando e o `--codex` para quem usa `fnm` ou `nvm`;
  - o que é gravado, inclusive o pseudônimo da conta;
  - os códigos de saída;
  - o que não é repassado ao Codex;
  - a política de telemetria.
- `tests/test_codex_collector.py`, `tests/test_codex_app_server.py` e `tests/test_codex_cli.py` (novos). O app-server falso é um script Python gerado em `tmp_path`, com o cenário embutido e o interpretador de `sys.executable` no `#!`, porque o ambiente filtrado não deixa passar variáveis de controle.

Nenhum arquivo é substituído. O empacotamento (`hatchling`, `src/metreo`) já inclui os módulos novos, e não há recurso de runtime fora do código.

**Dados:** em `<estado>/codex_cli/` ficam `snapshot.json` (forma de `serialization.to_dict`, `schema_version` da SPEC-4), `collect.lock` e `snapshot.lock`. Do Codex, só as séries e o pseudônimo da conta são gravados.

**Interfaces:**
- `codex_cli.SHAPE` e `codex_cli.build_result(result: object, *, attempted_at, observed_at, generation) -> CollectionResult`, que aplica schema drift, mapeamento e conta.
- `codex_cli.account_pseudonym(account_id: str) -> str`.
- `codex_cli.failure_result(status, reason?, *, attempted_at, generation) -> CollectionResult` para `absent` e `failed`.
- `codex_app_server.CODEX_ARGS`: os argumentos fixos depois do executável.
- `codex_app_server.validate_explicit(path: str, cwd: str) -> str`, que devolve o caminho absoluto ou levanta `InvalidCodexPath(kind)`, com `kind` `not_executable` ou `colon_in_dir`.
- `codex_app_server.find_on_path(path_env: str | None) -> str | None`.
- `codex_app_server.child_env(environ: Mapping[str, str], explicit_dir: str | None) -> dict[str, str]`.
- `codex_app_server.read_rate_limits(executable: str, *, cwd: Path, env: Mapping[str, str], timeout: float = 45.0, monotonic: Callable[[], float] = time.monotonic) -> RateLimitsRead`. Devolve `result` e o instante da resposta 1. Levanta `CodexAbsent` ou `CodexFailure(reason: FailureReason, interpreter_missing: bool)`, sem texto da fonte.
- `storage.snapshots.load_snapshot(path, harness) -> CollectorSnapshot | None` e `save_snapshot(path, snapshot) -> None`.
- `interfaces.cli.codex.collect(codex: str | None, force: bool, now: Callable[[], datetime] = ...) -> int`.

**Decisões:**
- Resolver o `codex` pelo `PATH`, com `--codex` opcional e sem `fnm exec` nem versão de Node fixada (recomendação da triagem). Sem `codex`, `absent`. Esse é o requisito de F1, e o `MET-P02` §2 aponta o `fnm exec --using 24` como o ponto a endurecer. Alternativa descartada: procurar nos diretórios do `fnm`, `nvm` ou `volta`, o que voltaria a acoplar o METREO.
- `--codex` inválido como erro de uso (código 2, sem gravar), porque um erro de digitação não diz nada sobre o Codex instalado. Alternativa descartada: `absent`, que gravaria o harness como não instalado e marcaria as séries anteriores como `unavailable`.
- Com `--codex`, pôr o diretório dele na frente do `PATH` do processo, porque o `codex` do npm começa com `#!/usr/bin/env node` e o `node` do `fnm` fica no mesmo diretório. Alternativa descartada: pedir também o caminho do `node`, mais um parâmetro para o mesmo fim.
- Coleta única por comando, sob trava single-flight, combinada com `merge_snapshot` e gravada com escrita atômica em `codex_cli/` (recomendação da triagem; ADR 0002). Alternativa descartada: laço de polling próprio, que pertence às interfaces e à #9.
- Gravar o snapshot do próprio coletor, diferente da SPEC-5, que deixou o snapshot para a #9. Num coletor ativo, sem o snapshot não há onde preservar a última leitura válida pedida pela issue. Alternativa descartada: esperar a #9.
- "Outra coleta em andamento" sai com 0, porque a coleta que está rodando grava o resultado e quem chamou não perde nada. Alternativa descartada: código 1, que transformaria concorrência normal em erro. `absent` sai com 1, porque nenhuma leitura foi obtida, e um script precisa distinguir isso. Alternativa descartada: código 0.
- Intervalo mínimo de 30 s, a mesma mínima da baseline (`MET-P02` §6), e de 120 s depois de falha, como backoff simples (PRD, eficiência operacional; ADR 0002, TTL). Alternativa descartada: backoff exponencial, que exigiria guardar um contador de falhas fora do contrato da #4.
- Prazo total de 45 s, o da baseline (`codex-usage`) e o do ADR 0002. Alternativa descartada: 60 s, que só alonga a espera numa falha.
- Espera de 2 s entre `SIGTERM` e `SIGKILL`, porque o app-server sai em cerca de 0,01 s quando o stdin fecha (medido na revisão) e 2 s é folga ampla sem alongar uma falha. Alternativa descartada: 5 s, como a baseline.
- Limites de 1 MiB por linha e 4 MiB no total, porque a resposta real tem poucos KiB. Os limites deixam folga de centenas de vezes e ainda limitam a memória diante de uma saída descontrolada. Alternativa descartada: sem limite.
- Teto de 64 limites por resposta, porque a resposta real traz um e, com `complete_listing` falso, cada grupo visto fica no snapshot. Alternativa descartada: sem teto, em que uma resposta de 4 MiB poderia criar milhares de séries permanentes.
- Diretório atual `codex_cli/` para o app-server, porque o Codex carrega configuração do projeto a partir do diretório atual e o METREO não deve depender de onde foi chamado. Alternativa descartada: herdar o diretório atual.
- Cliente JSON-RPC em `collectors`, porque o processo é o próprio mecanismo de coleta e a TUI e o indicador podem reutilizá-lo sem importar a CLI. O disco fica em `storage` e a união na CLI, como na SPEC-5. Alternativa descartada: subprocesso na CLI, que obrigaria cada interface a repetir o cliente.
- Grupo de processos próprio, com `SIGTERM` e `SIGKILL` ao grupo e o líder recolhido só depois do `SIGKILL`. No Node 24 o `codex.js` troca o `node` pelo binário nativo (`execve`). O grupo é a defesa para Node anterior (que inicia o binário como filho) e para filhos do próprio binário. Alternativa descartada: `terminate()` só no processo, que pode deixar filhos órfãos.
- Tratar `SIGTERM`, `SIGINT` e `SIGHUP` do passo 1 ao 5, encerrando o grupo e saindo sem gravar, porque com `start_new_session` esses sinais não chegam mais ao app-server, e hoje só a saída dele ao ver o stdin fechado evita um órfão, comportamento sem garantia. Alternativa descartada: não tratar sinais.
- Ambiente por lista de permissões, incluindo:
  - `DBUS_SESSION_BUS_ADDRESS`, porque o Codex pode guardar a credencial no keyring;
  - `CODEX_CA_CERTIFICATE`, `SSL_CERT_FILE` e `SSL_CERT_DIR`, para CAs corporativos;
  - `CODEX_SQLITE_HOME`, que o binário lê;
  - as variáveis de proxy, que a consulta de rede usa (PRD, F1 regra 2).

  `NODE_EXTRA_CA_CERTS` sai, porque a rede é feita pelo binário nativo. Alternativa descartada: herdar o ambiente inteiro, como a baseline.
- Responder pedidos do servidor com erro -32601, porque um pedido sem resposta pode segurar a resposta 1 até o timeout. Alternativa descartada: só ignorar.
- Política de telemetria: desligar, só para o processo do METREO, o analytics da OpenAI e os exportadores OTEL. Também não enviar `supportsLunaReserve` e suprimir a notificação com o nome da máquina. Uma consulta em segundo plano a cada 30 s não deve gerar eventos nem métricas, nem participar de experimentos (PRD, privacidade e *local-first*). O `config.toml` do usuário não é alterado. Alternativa descartada: seguir o `config.toml`, que contaria cada coleta na telemetria de quem ativou o analytics ou um exportador.
- `clientInfo.name` `metreo`, que vai no user agent da consulta, para a chamada se identificar honestamente. Alternativa descartada: usar o nome do Codex ou da baseline, que se passaria por outro cliente.
- `excludeResetCreditDetails: true`, porque o próprio protocolo diz que o parâmetro serve a consultas em segundo plano e evita uma consulta extra de créditos. Alternativa descartada: omitir o parâmetro, que pede o detalhe que o METREO não usa.
- Mapeamento de grupos e janelas a partir da baseline (`fabrica-monitor.py`, `codex()`), com `limit_group` por chave de `rateLimitsByLimitId` (recomendação da triagem). Ajuste em relação à triagem: sem o mapa, o grupo vem do `limitId` de `rateLimits` (hoje `codex`) e só cai para `default` sem ele, para a série não mudar de nome quando o mapa faltar. Alternativa descartada: juntar os grupos, o que misturaria franquias.
- Janelas `fixed`, porque o comportamento observado é o de renovação única no `resetsAt`:
  - **Protocolo:** cada janela informa um único `resetsAt`, "quando a janela renova".
  - **Histórico local:** os eventos `token_count` das sessões do Codex nesta máquina somam 4.582 leituras, 27 ciclos de 5 h e 4 de 7 dias, e só os números foram lidos.
    - Dentro de uma mesma sessão, o percentual nunca caiu antes do `resetsAt`, e todo ciclo novo começou em 0%.
    - O `resetsAt` oscilou até 49 s dentro do ciclo, o que cabe na tolerância de 60 s da SPEC-4.
    - Quedas de até 5 pontos só apareceram entre sessões simultâneas, que trazem leituras defasadas.
    - Renovações antecipadas pelo backend (um `resetsAt` novo antes do fim, com o uso indo a 0) viram ciclo novo na combinação, porque a diferença passa de 60 s.
  - **Nome no código:** o protocolo interno do Codex chama a duração de "rolling window" (`window_minutes` em `codex-rs/protocol`). A leitura provável é a de uma janela que começa no primeiro uso, não a de renovação gradual. Isso é interpretação, não documentação.

  Alternativa descartada: `rolling`, que tiraria o `cycle_key` sem que a fonte mostre renovação parcial. O CA24 confere de novo a estabilidade do `resetsAt`.
- `usedPercent` aceito como `number`, embora o protocolo declare inteiro, para um decimal futuro não quebrar a coleta. Sem tolerância de arredondamento: um valor fora de 0 a 100, por menor que seja a diferença, fica sem valor. Alternativas descartadas: `integer`, que transformaria essa mudança em `schema_drift`; limitar a 0 e 100, que esconderia um erro da fonte.
- NaN e infinito como `schema_drift`, como a SPEC-4 já define, em vez de valor fora do contrato. Alternativa descartada: rejeitá-los na leitura do JSON, que os trataria como linha inválida e levaria a um timeout.
- Trocar por `null` os campos conhecidos que não são usados antes do schema drift, para uma mudança neles não derrubar a coleta, sem perder o aviso de campo novo. Alternativa descartada: declarar só os campos usados, o que geraria aviso permanente a cada leitura.
- Avisos de drift só em `ok`, como exige o contrato (`merge.py:69`). Alternativa descartada: levar os avisos em `waiting`, que o `CollectionResult` rejeita.
- `ordinaryUsageAllowed` como bloqueio de todas as séries, como na baseline (`_codex_blocked`). O protocolo proíbe inferir recuperação a partir de percentuais. Alternativa descartada: usar `rateLimitReachedType` por limite, que não tem semântica documentada de bloqueio.
- Conta como pseudônimo `acct-<16 hex do SHA-256 do accountId>`, sem chamar `account/read` e sem gerenciar contas. A resposta já traz o `accountId`, e qualificar as séries com ele impede que a última leitura de uma conta seja mostrada como da outra depois de um `codex login`. O pseudônimo é um identificador derivado da fonte, não um token, e sempre cabe na regra de `account` da SPEC-4. Isso muda a recomendação da triagem (`account` ausente), conforme o ajuste pedido. Alternativas descartadas:
  - gravar o `accountId` puro, que levaria um identificador pessoal ao estado e às saídas futuras (#10) e nem sempre caberia na regra de `account`;
  - ignorá-lo, que misturaria as contas na mesma série.
- Falhas com motivo fixo do METREO, sem texto da fonte (recomendação da triagem; PRD, F1 regra 3). Erro JSON-RPC vira `process_error`, porque o código observado sem login é o genérico -32600, que não distingue autenticação. Alternativa descartada: `auth_error` por palavra na mensagem, que dependeria do texto do servidor.
- Interpretador ausente como `process_error` com mensagem fixa própria, porque o Codex está instalado e só falta o `node`, como a triagem pediu distinguir. Alternativa descartada: `absent`, que diria "não instalado".
- `complete_listing` falso, para um limite que deixar de vir ficar `unavailable` em vez de sumir, preservando a última leitura (PRD, F1 regra 3). Alternativa descartada: verdadeiro, que apagaria a série numa resposta parcial.
- Resposta válida sem janelas como `waiting`, e não como falha, porque a fonte respondeu sem franquia a informar. Alternativa descartada: `failed`/`invalid_response`, que acusaria erro onde não há.
- Obsolescência de 180 s para `codex_cli`, agora decidida, não mais provisória, como o ADR 0003 exige da spec de cada coletor. Uma falha já marca as séries `unavailable` na hora, então a idade máxima só sinaliza a falta de coleta. Com o intervalo mínimo de 30 s, 180 s tolera várias coletas perdidas, inclusive uma que vá até o timeout de 45 s, antes de mostrar a leitura como antiga. O valor é também o do Claude Code (SPEC-5). A triagem pedia validar na homologação, mas a homologação não mede uma coleta periódica, que ainda não existe. Alternativa descartada: 90 s, que deixaria `stale` uma leitura recente com uma única coleta perdida ou no timeout.

**Fontes da documentação:**
- Codex CLI 0.174.0, instalado nesta máquina:
  - doc local: `codex app-server --help` (`--stdio` equivale a `--listen stdio://`, `-c key=value` sobrepõe o `config.toml` e o analytics vem desligado por padrão);
  - schema gerado por `codex app-server generate-json-schema`: `v2/GetAccountRateLimitsResponse.json`, `v2/NullableGetAccountRateLimitsParams.json` (`supportsLunaReserve` e `excludeResetCreditDetails`), `v1/InitializeParams.json` (`optOutNotificationMethods`), `ServerRequest.json`, `RequestId.json`, `JSONRPCErrorError.json`;
  - sonda de 2026-12-07, só com a forma da resposta: resposta em menos de 0,5 s, notificação antes da resposta, `rateLimitsByLimitId` com a chave `codex`, janelas de 300 e 10080 min e `accountId` presente;
  - sonda com `CODEX_HOME` vazio: erro -32600 sem login; os quatro `-c` são aceitos; o opt-out suprime `remoteControl/status/changed`; um valor inválido em `-c` faz o processo sair com 1; uma chave desconhecida só gera a notificação `configWarning`.
- Repositório `openai/codex` via Context7 (`/openai/codex`), versão não confirmada:
  - `codex-rs/config/src/types.rs`: `analytics.enabled` e `otel.exporter`, `otel.trace_exporter` e `otel.metrics_exporter` com `none`;
  - `codex-rs/cli/src/main.rs`: `--analytics-default-enabled`;
  - `codex-rs/app-server-protocol/src/protocol/v2/account.rs`: `accountId` "quando fornecido pelo backend"; `ordinaryUsageAllowed` sem inferência;
  - `codex-rs/protocol/src/protocol.rs`: "rolling window duration" e `resets_at` "quando a janela renova".
  - Limitação: o efeito dos `-c` de telemetria na rede não foi medido, só a aceitação pelo app-server.
- Histórico local de sessões do Codex (`~/.codex/sessions`, eventos `token_count`), lido em 2026-12-07 por um script que extraiu só `used_percent`, `resets_at`, `window_minutes` e horários.
- Baseline (somente leitura): `~/.local/bin/codex-usage` e `fabrica-monitor.py` (`codex()`), além do `MET-P02` §2.
- Python 3.14, só biblioteca padrão (`subprocess`, `selectors`, `signal`, `shutil`, `os`, `hashlib`), não verificada.
- gh: não citado no desenho técnico.

**ADR:** nenhum. Segue os ADRs 0001 a 0003. O pseudônimo de conta vale só para este coletor. Os próximos coletores decidem na própria spec.

## Testes
`pytest`, com relógio, relógio monotônico e prazo por parâmetro, diretórios temporários e um app-server falso gerado por teste em `tmp_path`. Nenhum teste executa o `codex` real nem lê o `~/.codex` do usuário. Os testes de processo conferem por `/proc/<pid>/stat`, com espera curta, que o falso e o filho dele não existem mais ou não estão vivos. Comandos: `make lint`, `make test`. O CA24 roda à mão na worktree, antes do PR.

## Passos de produção
nenhum

## Riscos e dúvidas
- `codex app-server` é protocolo interno e marcado como experimental na ajuda. Um upgrade pode renomear campos ou métodos, e o schema drift transforma isso em `failed`/`schema_drift`, com a última leitura preservada.
- Um upgrade que renomeie as chaves de telemetria faz os `-c` virarem só um `configWarning`, ignorado pelo METREO, e a telemetria pode voltar sem aviso. Uma chave mantida com valor recusado faz o processo sair, e a coleta dá `process_error`.
- Sem login, ou com login só por variável de ambiente (`CODEX_API_KEY`, `CODEX_ACCESS_TOKEN`, que não são repassadas), o resultado é `process_error` ou `waiting`, sem uma mensagem que diga "faça login".
- Quem chama o comando num ambiente sem o `node` do `fnm` (cron, serviço) precisa do `--codex`. Sem ele, o resultado é `absent`, mesmo com o Codex instalado.
- Variáveis fora da lista que o Codex use (ex.: uma configuração própria por variável de ambiente) deixam de chegar e podem mudar o comportamento dele. A lista pode precisar crescer.
- Cada consulta sobe um app-server completo, com rede, `node` e o binário. Ela também grava no `CODEX_HOME` do usuário (bancos sqlite, inclusive `logs_2.sqlite`) e sincroniza plugins pela rede. Num intervalo de 30 s isso pesa, e o custo real frente à baseline fica para a medição de M1 (PRD, riscos).
- Um filho do app-server que chame `setsid` sai do grupo e escapa do encerramento.
- Com `complete_listing` falso, todo grupo já visto, inclusive os de colisão e os de uma conta anterior, fica no `snapshot.json` como `unavailable` até a retenção da #9. O teto de 64 limites por resposta limita o crescimento por coleta, mas não o acumulado.
- Se o backend omitir o `accountId` em algumas respostas, as mesmas franquias alternam entre séries com e sem `account`.
- O pseudônimo é um hash sem segredo: quem conhece um `accountId` candidato consegue confirmar se é aquele.
- `ordinaryUsageAllowed` é por conta. Se o Codex passar a informar bloqueio por limite, o mapeamento atual marca todas as séries juntas.
- Sem coleta periódica (#9 a #11), as séries ficam `stale` 180 s depois da última execução do comando.

## Histórico
- 2026-12-07: criação.
- 2026-12-07: ajuste após a revisão independente e o pedido do usuário no chat ("aplique B1, I1–I10 e todas as sugestões; revise o aproveitamento do `accountId` sem gerenciamento multi-conta, a fundamentação das janelas fixas e a política de telemetria; considere consumo simultâneo no CA20").
  - Contrato e formato: avisos de drift só em `ok`; `observed_at` só em série com valor; NaN e infinito como `schema_drift`.
  - Protocolo: regras de leitura (pedidos do servidor respondidos com -32601, `type(id) is int`, JSON que não é objeto, UTF-8 inválido, recursão, resposta 0 sem `result`); interpretador ausente como `process_error` com mensagem própria.
  - Processo: sinais tratados; encerramento com `WNOWAIT` e `ProcessLookupError` ignorado; limites de bytes exatos; relógio monotônico injetável e `deadline` renomeado para `timeout`.
  - Avaliação do resultado: linha "janelas presentes e todas omitidas"; teto de 64 limites.
  - Comando: `--codex` inválido como erro de uso (código 2); `snapshot.lock` no passo 2.
  - Ambiente: `CODEX_CA_CERTIFICATE` e `CODEX_SQLITE_HOME` entram, `NODE_EXTRA_CA_CERTS` sai e `CODEX_ACCESS_TOKEN` é citado entre as excluídas.
  - Seções novas: política de telemetria (`-c` de analytics e OTEL, sem `supportsLunaReserve`, opt-out da notificação) e conta (pseudônimo do `accountId`).
  - Janelas fixas fundamentadas no histórico local; 180 s decididos; homologação reescrita com comandos exatos, estado temporário e comparação por intervalo diante de consumo simultâneo.
  - CAs: CA1–CA7 alterados; CA8 novo (conta); antigos CA8–CA9 viram CA9–CA10, alterados; CA11 novo (limites de tamanho); antigo CA10 vira CA12, alterado; CA13 novo (sinais); antigos CA11–CA19 viram CA14–CA22, alterados; CA23 novo (180 s); antigos CA20–CA21 viram CA24–CA25, alterados.

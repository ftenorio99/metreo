# SPEC-8: Coletor nativo do OpenCode Go via API bearer, com cofre de segredos do sistema e adaptador de rota

**Issue:** #8 · **PRD:** F1, regras 2 a 5 (usa o contrato de F2) · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-08

## Contexto
O item 5 do fatiamento (`docs/prd.md`, M1) é o terceiro coletor sobre o contrato da #4 ([SPEC-4](SPEC-4.md)). A baseline consulta `https://opencode.ai/inference/go/v1/usage` com `Authorization: Bearer`, lê `usage.{rolling,weekly,monthly}` e busca a chave no GNOME Keyring pelo `secret-tool`, ou num prompt sem eco (`MET-P02` §§2.1 e 2.2). F1 regra 2 proíbe a chave em texto plano nos arquivos do METREO e qualquer exposição em `argv`, logs, snapshots, históricos, JSON ou subprocessos. Ela prioriza o cofre de segredos do sistema, com uma variável de ambiente configurada de propósito para sessões headless/SSH. O risco "sem SLA, três rotas observadas" (PRD, Riscos) pede a rota atrás de um adaptador.

## Objetivo
`metreo opencode-go collect` consulta a API de uso do OpenCode Go com a chave do cofre ou da variável `METREO_OPENCODE_GO_API_KEY`. O resultado vai para um snapshot do contrato da #4, que preserva a última leitura válida em qualquer falha. `metreo opencode-go key` grava, remove e informa a chave sem nunca mostrá-la. A chave não aparece em arquivo do METREO, `argv`, stdout, stderr, snapshot nem no ambiente de subprocessos.

## Comportamento esperado

### Comandos
| Comando | Efeito |
|---|---|
| `metreo opencode-go collect [--force]` | faz no máximo uma consulta e grava `opencode_go/snapshot.json` no diretório de estado |
| `metreo opencode-go key set` | lê a chave sem eco e a grava no cofre |
| `metreo opencode-go key clear` | remove do cofre a chave do METREO |
| `metreo opencode-go key status` | informa de onde a chave viria, sem mostrá-la |

Nenhum comando recebe a chave por argumento ou opção. O diretório de estado é o de `files.state_dir()`. O subdiretório `opencode_go/` é criado como `0o700` com `ensure_private_dir`, e os arquivos ficam `0o600`.

### Chave: validação e origem
- **Chave válida:** de 1 a 4.096 caracteres, todos ASCII visíveis (`0x21` a `0x7E`). Isso exclui espaço, tabulação, `\r`, `\n` e qualquer caractere de controle, que permitiriam injetar cabeçalho HTTP. A chave nunca é aparada nem modificada, exceto no `key set` (abaixo).
- **Ordem de resolução** (função `resolve_key`), parando na primeira que decide:

| Situação | Origem | Resultado |
|---|---|---|
| `METREO_OPENCODE_GO_API_KEY` definida e não vazia, e válida | variável | usa a variável, sem consultar o cofre |
| `METREO_OPENCODE_GO_API_KEY` definida e não vazia, mas inválida | variável | problema `invalid`, sem consultar o cofre |
| variável ausente ou vazia, `secret-tool` fora do `PATH` | cofre | problema `store_unavailable` |
| variável ausente ou vazia, `lookup` estoura o prazo de 5 s | cofre | problema `store_unavailable` |
| variável ausente ou vazia, `lookup` sai com código 1 sem stdout nem stderr, e a sonda confirma a ausência | cofre | problema `missing` |
| variável ausente ou vazia, `lookup` sai com código 0 e stdout vazio ou só `\n` (sem chamar a sonda) | cofre | problema `missing` |
| variável ausente ou vazia, `lookup` sai com código 1 com stdout ou stderr, com outro código diferente de 0, com stderr acima de 65.536 bytes, ou em silêncio com a sonda dizendo que o item existe (ex.: bloqueado), falhando ou estourando o prazo | cofre | problema `store_unavailable` |
| variável ausente ou vazia, `lookup` devolve chave inválida | cofre | problema `invalid` |
| variável ausente ou vazia, `lookup` devolve chave válida | cofre | usa a chave do cofre |

  Uma variável definida mas vazia equivale a ausente. A variável `OPENCODE_API_KEY` da baseline não é lida.
- **Cofre:** entrada com os atributos exatos `application metreo provider opencode-go`. O `secret-tool` é achado com `shutil.which` sobre o `PATH` do processo. Ele roda sem shell, com `close_fds=True`, e recebe só estas variáveis, quando existem: `PATH`, `HOME`, `DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`, `LANG` e `LC_ALL`. Nenhuma outra passa, nem `METREO_OPENCODE_GO_API_KEY`.
  - `lookup`: argumentos exatamente `[<secret-tool>, "lookup", "application", "metreo", "provider", "opencode-go"]`, stdin em `/dev/null`, stdout e stderr por pipe, com no máximo 65.536 bytes lidos de cada um e prazo de 5 s. O stderr serve só para saber se está vazio, e o conteúdo é descartado (no `store` e no `clear`, ele vai para `/dev/null`). Um único `\n` final é removido, e o resto é validado como chave. Stdout maior que o limite conta como chave inválida.
  - `store`: argumentos exatamente `[<secret-tool>, "store", "--label=METREO — OpenCode Go", "application", "metreo", "provider", "opencode-go"]`, com a chave no stdin, sem `\n` final (o `secret-tool` guardaria o `\n`), e prazo de 30 s, porque o chaveiro pode pedir desbloqueio.
  - `clear`: argumentos exatamente `[<secret-tool>, "clear", "application", "metreo", "provider", "opencode-go"]`, stdin em `/dev/null` e prazo de 30 s.
  - Num prazo estourado, o `secret-tool` é morto (`subprocess.run` com `timeout`), e o resultado é `store_unavailable`.
  - **Sonda:** processo Python do próprio METREO (`python -P -m metreo.secret_store probe <atributos>`), que busca os itens pela libsecret sem ler nenhum segredo, com o mesmo ambiente reduzido e prazo de 5 s. Ela confirma a ausência depois de um `lookup` em silêncio e, a partir da CLI, depois de um `store` ou `clear` que falhou.

### `key set`, `key clear` e `key status`
- **`key set`:** com stdin em terminal, lê com `getpass.getpass("Chave de API do OpenCode Go: ")`, sem eco. Fora de terminal, lê o stdin até o EOF, no máximo 65.536 bytes, e remove um único `\n` final (ou `\r\n`), para aceitar `secret-tool lookup … | metreo opencode-go key set` e `echo`. O valor é validado antes de chamar o `store`.
- **`key clear`:** chama o `clear`. Só o código 0 do `secret-tool` vale como sucesso. Sem chave gravada, o `secret-tool clear` sai com código diferente de 0, a sonda confirma a ausência e o `key clear` responde que não há chave, com código 1: o comando não é idempotente.
- **`key status`:** roda a resolução sem chamar a API e imprime uma linha em stdout.

| Comando e situação | Código | Saída (stdout) |
|---|---|---|
| `key set`, gravada, variável não definida | 0 | `opencode-go: chave gravada no cofre de segredos` |
| `key set`, gravada, variável definida e não vazia | 0 | `opencode-go: chave gravada no cofre de segredos; METREO_OPENCODE_GO_API_KEY continua prevalecendo` |
| `key set`, valor inválido ou vazio | 2 | `opencode-go: chave inválida` (stderr), sem chamar o `secret-tool` |
| `key set` ou `key clear`, cofre indisponível (`secret-tool` ausente, prazo estourado, ou falha com a sonda também falhando) | 1 | `opencode-go: cofre de segredos indisponível; sem cofre, use METREO_OPENCODE_GO_API_KEY` (stderr) |
| `key set`, o cofre responde, mas recusa a gravação | 1 | `opencode-go: não foi possível gravar no cofre de segredos` (stderr) |
| `key set`, EOF no prompt | 2 | `opencode-go: operação cancelada` (stderr), sem chamar o `secret-tool` |
| `key set`, `key clear` ou `key status`, `Ctrl+C` em qualquer ponto | 130 | `opencode-go: operação cancelada` (stderr), sem traceback e sem deixar o `secret-tool` ou a sonda vivos |
| `key clear`, código 0 | 0 | `opencode-go: chave removida do cofre de segredos` |
| `key clear`, sem chave gravada | 1 | `opencode-go: nenhuma chave do METREO no cofre` (stderr) |
| `key clear`, a chave existe (inclusive bloqueada), mas a remoção falha | 1 | `opencode-go: não foi possível remover a chave do cofre de segredos` (stderr) |
| `key status`, chave válida na variável | 0 | `opencode-go: chave na variável METREO_OPENCODE_GO_API_KEY` |
| `key status`, chave válida no cofre | 0 | `opencode-go: chave no cofre de segredos` |
| `key status`, problema `invalid` | 1 | `opencode-go: a chave configurada é inválida (<origem>)`, com `variável` ou `cofre` |
| `key status`, problema `missing` | 1 | `opencode-go: nenhuma chave configurada` |
| `key status`, problema `store_unavailable` | 1 | `opencode-go: cofre de segredos indisponível e METREO_OPENCODE_GO_API_KEY não definida` |

### Coleta
Passos de `collect`, nesta ordem, como na SPEC-6:
1. **Diretório e single-flight:** cria `opencode_go/` com `ensure_private_dir` e tenta a trava `opencode_go/collect.lock` sem esperar. Ocupada: sai sem consultar nem gravar. Erro do sistema ao criar o diretório: sai com 1 (estado inacessível).
2. **Intervalo mínimo:** lê o snapshot sob `opencode_go/snapshot.lock` (prazo de 5 s) e solta a trava antes do passo 3. Sem `--force`, a consulta é pulada quando `0 ≤ agora − last_attempt_at < intervalo`, com intervalo de 120 s depois de `failed` e de 30 s depois de qualquer outro estado. Diferença exatamente 0 pula, exatamente no intervalo coleta, `last_attempt_at` no futuro coleta, e sem snapshot coleta. `--force` ignora o intervalo, mas não a trava do passo 1. Trava ocupada além do prazo: sai com 1. O pulo depois de `ok` ou `waiting` sai com 0 e sem saída; depois de `failed`, sai com 1 e uma linha fixa em stderr (tabela de saída). Uma chave configurada depois da falha (cofre ou variável) não fura o intervalo.
3. **Chave:** `resolve_key` (seção anterior). Um problema vira `failed`/`auth_error`, sem chamar a API.
4. **Consulta** (seção "Consulta HTTP"), pela primeira rota de `ROUTES`.
5. **Resultado:** converte a resposta num `CollectionResult` (seções "Formato esperado" e "Mapeamento").
6. **Gravação:** sob `snapshot.lock` (prazo de 5 s), remove os temporários de `files.TEMP_PREFIX`, relê o snapshot, aplica `merge_snapshot(anterior, resultado, agora)` e grava com `write_atomic`, sem regravar quando o merge devolve o próprio anterior. `attempted_at` é o início do passo 3. `generation` é a lida no passo 2, ou 0. Trava ocupada além do prazo: sai com 1 e não grava.

Um `snapshot.json` corrompido, de versão desconhecida ou de outro harness é preservado byte a byte: o comando sai com 1 e avisa como na tabela "Saída de `collect`", sem consultar a fonte (se a corrupção surgir durante a consulta, sem gravar). Um erro do sistema ao ler ou gravar sai com 1, sem gravar. O coletor nunca produz `absent`: o OpenCode Go é consultado pela rede e não depende de executável local. Quem não usa o OpenCode Go não chama o comando. A desativação (`disabled`) fica fora desta issue, como na SPEC-6.

**Sinais e erros inesperados:** `SIGTERM`, `SIGINT` e `SIGHUP` recebidos do passo 1 ao 5 interrompem o comando na hora, sem gravar, com saída 128 + número do sinal (143, 130 e 129) e uma linha fixa. Um `secret-tool` em execução é morto pelo próprio `subprocess.run` ao sair pela exceção. No passo 6, os sinais voltam ao padrão. Uma exceção inesperada na consulta ou na conversão vira `failed`/`internal_error`. Fora delas, sai com 1 e uma linha fixa, sem traceback.

### Consulta HTTP
- **Adaptador de rota:** `Route` reúne a URL, o modo de autenticação e a função de conversão da resposta. `ROUTES` é a lista ordenada das rotas habilitadas, e nesta entrega tem uma só: `https://opencode.ai/inference/go/v1/usage`, com bearer e a conversão desta spec. A coleta usa a primeira rota da lista e não tenta outra em caso de falha. As rotas `zen/go/v1/usage` e `console/api/go/status` ficam registradas como candidatas num comentário do módulo, sem implementação (seção "Decisões").
- **Requisição:** `GET` pelo `urllib.request`, com:
  - `Authorization: Bearer <chave>` incluído por `add_unredirected_header`;
  - `Accept: application/json`;
  - `User-Agent: metreo/<versão>`.

  Sem cookies e sem corpo. TLS com o contexto padrão (`ssl.create_default_context()`), com verificação de certificado e de nome. As variáveis de proxy do ambiente valem, como no `urllib` padrão.
- **Redirecionamento:** nunca é seguido. Um `HTTPRedirectHandler` próprio devolve `None` em `redirect_request`, e o 3xx vira `failed`/`http_error`. Nenhuma requisição sai para o destino do redirecionamento.
- **Prazos:** 10 s por operação de socket (`timeout` do `urlopen`) e 30 s no total desde o início do passo 4, conferidos pelo relógio monotônico injetável antes de cada leitura do corpo, em blocos de 65.536 bytes. Pior caso: 40 s.
- **Corpo:** no máximo 1.048.576 bytes. Um byte a mais dá `invalid_response`, mesmo que o servidor não informe `Content-Length`. O corpo é decodificado em UTF-8 estrito e lido com `json.loads`. Bytes inválidos, JSON inválido, `RecursionError` ou raiz que não é objeto dão `invalid_response`. O `Content-Type` não é conferido. `NaN` e `Infinity` são aceitos na leitura e viram quebra `non_finite` no drift.
- **Resultado da consulta:**

| Situação | Resultado |
|---|---|
| 200 com corpo válido | segue para o formato esperado |
| 401 ou 403 | `failed`, `auth_error` |
| 3xx, 429, outro 4xx, 5xx, ou 2xx diferente de 200 | `failed`, `http_error` |
| prazo de socket ou prazo total estourado | `failed`, `timeout` |
| falha de DNS, conexão, TLS, `http.client.HTTPException` ou outro `OSError` | `failed`, `network_error` |
| corpo acima do limite, UTF-8 inválido, JSON inválido ou raiz não objeto | `failed`, `invalid_response` |

  `observed_at` das séries é o instante, lido do relógio de parede injetável (`now`), em que os cabeçalhos da resposta 200 chegaram.
- **Higiene da chave:** a chave só existe na memória do processo, no cabeçalho da requisição e no stdin do `store`. As exceções de rede são capturadas sem guardar `str(exc)`, `repr` da requisição ou cabeçalhos. Nenhuma mensagem, motivo, achado de drift ou campo do snapshot é montado com texto da fonte.

### Formato esperado (schema drift)
O verificador da SPEC-4 (`check_shape`) roda sobre o corpo inteiro. Antes, o campo conhecido que o METREO não usa (`status` de cada janela) é trocado por `null`, para uma mudança nele não quebrar a coleta.

| Caminho | Nó |
|---|---|
| raiz | objeto |
| `usage` | objeto, obrigatório |
| `usage` → `rolling`, `weekly`, `monthly` | janela, opcionais, aceitam `null` |
| janela → `percent` | `number`, obrigatório |
| janela → `resetsAt` | `string`, opcional, aceita `null` |
| janela → `status` | não usado, opcional (trocado por `null`) |

Com quebra, o resultado é `failed`/`schema_drift` com os achados. Um campo novo na raiz, em `usage` (ex.: uma janela `daily`) ou numa janela gera aviso `unknown_fields` e nenhuma série. Os avisos só vão no resultado quando ele é `ok`, como na SPEC-6 (`merge.py:69`).

### Mapeamento
| Chave | `window` | `window_kind` | `window_duration` |
|---|---|---|---|
| `rolling` | `5h` | `rolling` | 18.000 s |
| `weekly` | `7d` | `fixed` | 604.800 s |
| `monthly` | `monthly` | `fixed` | ausente |

- **Identidade:** `harness` `opencode_go`, `limit_group` `default`, `account` ausente. A resposta não traz identificador de conta, e a chave nunca é usada para derivar um (SPEC-4: `account` só recebe identificador fornecido pela fonte).
- **Valor:** `remaining_percent = 100 − percent`, com `percent` de 0 a 100, inclusive (96 → 4; 50.5 → 49.5). Fora da faixa, inclusive `100.0000001` e `-0.0000001`, a série vai sem valor (`unavailable`), pela regra de "valor fora do contrato" da SPEC-4.
- **`resets_at`:** `resetsAt` lido com `datetime.fromisoformat`, que aceita o `Z` e os milissegundos observados (`2026-12-04T20:00:01.000Z`), convertido para UTC e truncado para segundos pelo contrato. `null` ou ausente fica ausente. Texto inválido, sem fuso ou fora do intervalo de `datetime` omite a série.
- **Bloqueio:** sempre `unknown`. O `status` só foi observado com o valor `ok`, e não há documentação dos demais valores (SPEC-4: bloqueio nunca inferido).
- **Demais campos:** `precision` `native`, `completeness` `complete`, `source` `opencode_go_api`, `complete_listing` falso. Série com valor: `available` e `observed_at` da resposta. Série sem valor: `unavailable`, sem `observed_at`.

Avaliação do resultado de uma resposta sem quebra, na ordem:

| Resposta válida | Resultado |
|---|---|
| nenhuma das três janelas presente e não nula (ex.: `usage: {}`) | `waiting` |
| há janelas, mas todas foram omitidas por `resetsAt` inválido | `failed`, `invalid_response` |
| há séries, mas nenhuma com valor válido | `failed`, `invalid_response` (SPEC-4) |
| demais casos | `ok` |

### Saída de `collect`
Nada em stdout. Em stderr, no máximo uma linha de texto fixo:

| Situação | Código | stderr |
|---|---|---|
| `ok` | 0 | nada |
| `waiting` | 0 | `opencode-go: a resposta não trouxe nenhuma janela de limite` |
| consulta pulada pelo intervalo mínimo depois de `ok` ou `waiting` | 0 | nada |
| consulta pulada pelo intervalo mínimo depois de `failed` | 1 | `opencode-go: coleta pulada: a última tentativa falhou (<motivo>); use --force para tentar de novo` (`<motivo>` é o `failure_reason` do snapshot) |
| outra coleta em andamento | 0 | `opencode-go: outra coleta já está em andamento` |
| `auth_error`, problema `missing` | 1 | `opencode-go: falha na coleta (auth_error): nenhuma chave configurada; use 'metreo opencode-go key set' ou METREO_OPENCODE_GO_API_KEY` |
| `auth_error`, problema `invalid` | 1 | `opencode-go: falha na coleta (auth_error): a chave configurada é inválida` |
| `auth_error`, problema `store_unavailable` | 1 | `opencode-go: falha na coleta (auth_error): cofre de segredos indisponível; sem cofre, use METREO_OPENCODE_GO_API_KEY` |
| `auth_error` por 401 ou 403 | 1 | `opencode-go: falha na coleta (auth_error): a chave foi recusada pelo OpenCode Go` |
| demais `failed` | 1 | `opencode-go: falha na coleta (<motivo>)`, com o valor de `FailureReason` |
| estado inacessível (trava curta além do prazo ou erro do sistema) | 1 | `opencode-go: não foi possível acessar o estado do METREO` (nada gravado) |
| `snapshot.json` corrompido, de versão desconhecida ou de outro harness, no passo 2 ou 6 | 1 | `opencode-go: opencode_go/snapshot.json está corrompido ou é de outra versão e foi preservado; veja "Recuperação de estado local" no README` (nada gravado) |
| erro inesperado fora da consulta e da conversão | 1 | `opencode-go: erro interno do METREO` |
| `SIGTERM`, `SIGINT` ou `SIGHUP` do passo 1 ao 5 | 143, 130, 129 | `opencode-go: coleta interrompida` |

Em `failed`, o snapshot é gravado antes da mensagem. Opção desconhecida e os demais erros de uso saem com o erro de uso em português, sem repetir o valor digitado (código 2).

### Isolamento
A coleta só lê e grava em `opencode_go/` e não toca em `claude_code/`, `codex_cli/` nem em arquivos de outro coletor. Os comandos `key` não tocam no diretório de estado.

## Telas
nenhuma (Interface: não)

## Critérios de aceite
| ID | Critério | Verificação |
|---|---|---|
| CA1 | A resposta da amostra da baseline (`rolling` 96%, `weekly` 95%, `monthly` 66%, `resetsAt` com `.000Z`) gera três séries `opencode_go`/`default` sem conta: `5h`/`rolling`/18000 com 4%, `7d`/`fixed`/604800 com 5% e `monthly`/`fixed` sem duração com 34%, `resets_at` em UTC truncado para segundos, `source` `opencode_go_api`, bloqueio `unknown`, `complete_listing` falso e `observed_at` igual ao `now` injetado | unitário `tests/test_opencode_go_collector.py` |
| CA2 | `percent` 0 e 100 dão 100% e 0%; 50.5 dá 49.5. −1, 101, `100.0000001` e `-0.0000001` dão série sem valor, `unavailable` e sem `observed_at`. `resetsAt` `null` ou ausente fica ausente; `"amanhã"`, sem fuso (`2026-12-04T20:00:01`) e fora do intervalo (`9999-12-31T23:59:59-23:59`) omitem a série | unitário `test_opencode_go_collector.py` |
| CA3 | Cada linha da tabela de avaliação: `usage: {}` e as três janelas `null` dão `waiting`; janelas todas com `resetsAt` inválido dão `failed`/`invalid_response`; todas fora da faixa dão `failed`/`invalid_response`; uma válida e duas fora da faixa dão `ok`. Todo resultado é construído sem `SnapshotContractError` e aceito por `merge_snapshot` | unitário `test_opencode_go_collector.py` |
| CA4 | Schema drift: sem `usage`, `usage` não objeto, `percent` ausente, texto ou `null`, `resetsAt` numérico e `percent` `NaN`, `Infinity` e `1e400` dão `failed`/`schema_drift` com os achados. Campo novo na raiz, em `usage` e numa janela dá aviso em `ok`, sem série nova. `status` com qualquer tipo não gera achado. Com aviso, `waiting` sai sem achados e o snapshot mantém os anteriores | unitário `test_opencode_go_collector.py` |
| CA5 | Resolução da chave, cada linha da tabela com um `secret-tool` falso: variável válida ganha do cofre, e o falso não é executado; variável inválida (com espaço, `\n`, 4.097 caracteres) dá `invalid` sem consultar o cofre; variável vazia consulta o cofre; `secret-tool` fora do `PATH` e um falso que dorme 10 s dão `store_unavailable`, o segundo em menos de 7 s; código 1 em silêncio, com a sonda confirmando a ausência, dá `missing`, e código 1 com stderr ou stdout, outro código diferente de 0 ou a sonda falhando dão `store_unavailable`; chave com `\n` final é aceita sem ele; chave com espaço ou acima de 65.536 bytes dá `invalid`. Chaves de 1 e de 4.096 caracteres são válidas. `OPENCODE_API_KEY` definida sozinha dá `missing` | unitário `tests/test_secret_store.py` e `test_opencode_go_collector.py` |
| CA6 | O `secret-tool` falso grava os próprios argumentos, ambiente e stdin. `lookup`, `store` e `clear` recebem exatamente os argumentos da seção "Cofre". Só as seis variáveis da lista chegam, e `METREO_OPENCODE_GO_API_KEY`, `OPENCODE_API_KEY` e uma variável com segredo sintético não chegam. O stdin do `store` é a chave exata, sem `\n`, e os do `lookup` e do `clear` estão vazios | unitário `test_secret_store.py` |
| CA7 | `key set` com stdin fora de terminal grava a chave lida (com `\n` e com `\r\n` finais removidos), imprime a mensagem da tabela e sai com 0; com a variável definida, imprime a variante "continua prevalecendo". Valor vazio, com espaço ou acima de 4.096 caracteres sai com 2 sem executar o `secret-tool`. `secret-tool` ausente, falso com código 1 e falso que dorme além do prazo saem com 1, com a mensagem de cofre indisponível ou de gravação recusada conforme a tabela. Com terminal simulado, o `getpass` é chamado com o prompt da tabela, e `KeyboardInterrupt` e `EOFError` saem com 130 e 2 sem executar o `secret-tool`. O parser não aceita argumento posicional nem opção com a chave | unitário `tests/test_opencode_go_cli.py` |
| CA8 | `key clear` e `key status`: cada linha da tabela produz o código e a saída descritos, com o `secret-tool` falso, com a sonda substituída, e o código diferente de 0 com a ausência confirmada representa o `clear` sem chave gravada; `Ctrl+C` durante o `secret-tool` ou a sonda sai com 130; `key status` nunca faz requisição HTTP | unitário `test_opencode_go_cli.py` |
| CA9 | Com um servidor HTTP falso local (`http.server` em `127.0.0.1`, numa rota de teste injetada), a requisição é um `GET` no caminho da rota, com `Authorization: Bearer <chave>`, `Accept: application/json` e `User-Agent: metreo/<versão>`, sem `Cookie` e sem corpo. A rota de produção em `ROUTES` é exatamente `https://opencode.ai/inference/go/v1/usage`, e `ROUTES` tem um só item | unitário `tests/test_opencode_go_http.py` |
| CA10 | Cada linha da tabela de resultado da consulta: 401 e 403 dão `auth_error`; 302, 429, 404, 500 e 204 dão `http_error`; porta fechada dá `network_error`; JSON inválido, UTF-8 inválido, `[1]`, JSON aninhado além da recursão e corpo de 1.048.577 bytes (com e sem `Content-Length`) dão `invalid_response`. Corpo de exatamente 1.048.576 bytes com JSON válido é aceito | unitário `test_opencode_go_http.py` |
| CA11 | Redirecionamento: um 302 para um segundo servidor falso dá `http_error`, e o segundo servidor não recebe nenhuma requisição | unitário `test_opencode_go_http.py` |
| CA12 | Prazos: um servidor que não responde dá `timeout` em menos de 10 s mais 2 s, com o prazo de socket padrão conferido como 10,0. Um servidor que envia um byte por segundo dá `timeout` quando o relógio monotônico injetado passa de 30 s, e 29,999 s continua lendo. O prazo total padrão é conferido como 30,0 | unitário `test_opencode_go_http.py` |
| CA13 | Comando `collect`: cada linha da tabela "Saída de `collect`" produz o código e a mensagem descritos, sem nada em stdout, com a rota de teste injetada e o `secret-tool` falso. Em `failed` o snapshot é gravado. Uma exceção forçada fora da consulta sai com 1 e `opencode-go: erro interno do METREO`, sem traceback | unitário `test_opencode_go_cli.py` |
| CA14 | Última leitura válida: `ok` seguido de `timeout`, `auth_error`, `schema_drift` e `http_error` mantém as séries com o valor e o `observed_at` anteriores, como `unavailable`, com `last_success_at` intacto, `last_attempt_at` novo e o motivo. O `ok` seguinte limpa o motivo. Uma janela que deixou de vir fica `unavailable` | unitário `test_opencode_go_cli.py` |
| CA15 | Intervalo mínimo, com relógio controlado: diferença 0 pula; 29 s depois de `ok` e de `waiting` pula e 30 s coleta; 119 s depois de `failed` pula e 120 s coleta; `last_attempt_at` no futuro coleta; `--force` coleta dentro do intervalo. A consulta pulada não executa o `secret-tool`, não faz requisição e não altera `snapshot.json` | unitário `test_opencode_go_cli.py` |
| CA16 | Travas: com `collect.lock` ocupada, sai com 0 em menos de 1 s, sem requisição nem gravação. Com `snapshot.lock` ocupada além de 5 s no passo 2, sai com 1 sem requisição; no passo 6, sai com 1 sem gravar. Durante a consulta (servidor falso que espera um evento do teste), outro processo obtém `snapshot.lock` | unitário `test_opencode_go_cli.py` |
| CA17 | `snapshot.json` corrompido, de versão desconhecida e de outro harness é preservado, e o comando sai com 1 e a mensagem de estado corrompido. Sem permissão de leitura, sai com 1 sem gravar (teste pulado como root). O diretório fica `0o700` e o arquivo `0o600`, mesmo com `umask` aberta. O temporário de uma execução morta é removido no passo 6 | unitário `test_opencode_go_cli.py` |
| CA18 | Sinais: `SIGTERM`, `SIGINT` e `SIGHUP` enviados ao METREO num subprocesso durante uma consulta a um servidor falso que trava saem com 143, 130 e 129 e `opencode-go: coleta interrompida`, sem traceback, e `snapshot.json` não muda. Um sinal durante um `lookup` de um `secret-tool` falso que dorme não deixa o falso vivo (`/proc/<pid>/stat` ausente ou no estado `Z`) | subprocesso `test_opencode_go_cli.py` |
| CA19 | Segredos: com uma chave-sentinela sintética, depois de coletas `ok`, `auth_error` (401 com a sentinela ecoada no corpo e num cabeçalho da resposta), `http_error`, `network_error` e `schema_drift` (com a sentinela como valor e como nome de campo novo), e dos três comandos `key`, a sentinela não aparece em nenhum arquivo de `opencode_go/`, no stdout, no stderr nem nos argumentos e no ambiente do `secret-tool` falso. Durante uma consulta que trava, ela não aparece em `/proc/<pid>/cmdline` nem em `/proc/<pid>/environ` de nenhum filho do METREO | unitário e subprocesso `test_opencode_go_cli.py` |
| CA20 | Isolamento: com `claude_code/` e `codex_cli/` preenchidos, coletas `ok` e `failed` do OpenCode Go e os comandos `key` não mudam os bytes nem os horários de modificação dos arquivos deles | unitário `test_opencode_go_cli.py` |
| CA21 | Obsolescência: `DEFAULT_POLICIES[Harness.OPENCODE_GO]` é de 180 s, e o comentário de `staleness.py` o registra como decidido na SPEC-8 (só o Antigravity segue provisório) | unitário `test_opencode_go_collector.py` + leitura do diff |
| CA22 | Homologação na máquina do usuário, na branch, roteiro "Homologação" abaixo: (a) com a chave gravada pelo próprio usuário, uma coleta com estado temporário dá `ok`; para `7d` e `monthly`, o `resets_at` difere em até 60 s do da leitura da baseline mais próxima, e o `remaining_percent` fica entre o das leituras da baseline imediatamente antes e depois, inclusive; o `drift_findings` está vazio ou só traz avisos, que são listados no PR. (b) Com a variável definida e sem `DBUS_SESSION_BUS_ADDRESS`, a coleta dá `ok`. (c) Sem variável e sem `DBUS_SESSION_BUS_ADDRESS`, dá `auth_error` com uma das mensagens da tabela e código 1. (d) `key clear` seguido de `key status` dá `nenhuma chave configurada`. Em nenhum passo a chave aparece no terminal | manual — passos com a chave executados pelo usuário (prefixo `!` na sessão), conferência pelo agente na worktree, antes do PR |
| CA23 | Os testes usam `HOME`, `XDG_STATE_HOME` e `PATH` temporários, um `secret-tool` falso em `tmp_path` e servidores HTTP em `127.0.0.1`; nenhum teste usa o cofre real nem acessa a rede externa; `make lint` e `make test` passam, a fronteira de camadas é respeitada e não há dependência de runtime nova | comandos + leitura de `pyproject.toml` |

### Homologação (CA22)
O agente não lê, não grava e não imprime a chave. Os passos marcados como **usuário** são digitados por ele na sessão com o prefixo `!`. `ESTADO` é um diretório temporário novo (`mktemp -d`).

1. **Usuário:** `secret-tool lookup application fabrica-monitor provider opencode-go | uv run metreo opencode-go key set`, que copia a chave da baseline para a entrada do METREO sem mostrá-la. Depois, `uv run metreo opencode-go key status` deve dizer `chave no cofre de segredos`.
2. **Agente:** com o Resource Monitor aberto (ciclo de 60 s), anota o horário da última linha `go` de `~/.local/state/fabrica/usage/monitor.jsonl`. Roda `XDG_STATE_HOME=$ESTADO uv run metreo opencode-go collect --force` e espera a próxima linha `go`. Imprime com `jq` só `window`, `remaining_percent`, `resets_at`, `status` e os caminhos de `drift_findings` do snapshot, e os `remaining`/`reset` das duas linhas da baseline. A comparação do item (a) do CA22 é feita no shell, que imprime só os vereditos. Para `5h`, o `resets_at` desliza com o uso, e a conferência é só a de percentual.
3. **Usuário:** `METREO_OPENCODE_GO_API_KEY="$(secret-tool lookup application metreo provider opencode-go)" env -u DBUS_SESSION_BUS_ADDRESS XDG_STATE_HOME=$ESTADO uv run metreo opencode-go collect --force; echo "saida=$?"` → `saida=0`.
4. **Agente:** `env -u DBUS_SESSION_BUS_ADDRESS -u METREO_OPENCODE_GO_API_KEY XDG_STATE_HOME=$ESTADO uv run metreo opencode-go collect --force` → código 1 e mensagem `auth_error`.
5. **Agente:** `uv run metreo opencode-go key clear` e `uv run metreo opencode-go key status` → `nenhuma chave configurada`. A entrada `application fabrica-monitor` da baseline não é tocada.

Se o Resource Monitor não estiver aberto, o passo 2 usa duas execuções de `~/.local/bin/opencode-usage` feitas pelo **usuário**, antes e depois da coleta do METREO, com a variável `OPENCODE_API_KEY` definida por ele.

## Fora de escopo
- Agendar a coleta, repetir em laço ou dispará-la a partir de uma leitura de exibição (#9 a #11).
- Snapshot compartilhado, histórico e retenção (#9). Aqui, só o `snapshot.json` do próprio coletor.
- Exibir o resultado, `--json` e snippets (#10).
- Desabilitar o harness (sem issue).
- Implementar as rotas `zen/go/v1/usage` e `console/api/go/status`, ou ler `auth.json`, `credential.json` e qualquer credencial do OpenCode ou de outra ferramenta (PRD, anti-escopo).
- Leitura do `opencode.db`, tokens e custos (M3).
- Gerenciar contas ou várias chaves.
- Alterar o Resource Monitor, os scripts da baseline ou a entrada `application fabrica-monitor` do cofre.

## Desenho técnico
**Arquivos e módulos:**
- `src/metreo/collectors/secret_store.py` (novo): `lookup`, `store` e `clear` pelo `secret-tool`, com ambiente reduzido, prazos e limite de leitura. Genérico por atributos, sem nada do OpenCode Go.
- `src/metreo/collectors/opencode_go.py` (novo): validação e resolução da chave, `Route` e `ROUTES`, cliente HTTP, formato esperado, mapeamento e montagem do `CollectionResult`. Não importa `storage`.
- `src/metreo/interfaces/cli/opencode_go.py` (novo): orquestração de `collect` (travas, intervalo, sinais, gravação e mensagens) e dos comandos `key`.
- `src/metreo/interfaces/cli/main.py`: subcomando `opencode-go` com `collect [--force]` e `key {set,clear,status}`.
- `src/metreo/core/staleness.py`: comentário com os 180 s do OpenCode Go decididos na SPEC-8.
- `README.md`: seção "Coleta do OpenCode Go", com a gravação da chave (`key set`, inclusive pelo pipe a partir da entrada da baseline), a variável para headless/SSH e a precedência dela, o que é gravado, os códigos de saída e o que nunca é exposto.
- `tests/test_secret_store.py`, `tests/test_opencode_go_collector.py`, `tests/test_opencode_go_http.py` e `tests/test_opencode_go_cli.py` (novos). O `secret-tool` falso é um script Python gerado em `tmp_path`, com `#!` para `sys.executable` e o cenário embutido, porque o ambiente reduzido não deixa passar variáveis de controle.

Nenhum arquivo é substituído. O módulo do Codex não muda. O empacotamento (`hatchling`, `src/metreo`) já inclui os módulos novos.

**Dados:** em `<estado>/opencode_go/` ficam `snapshot.json` (forma de `serialization.to_dict`), `collect.lock` e `snapshot.lock`. A chave fica só no cofre, na entrada `application metreo provider opencode-go`, ou na variável definida pelo usuário.

**Interfaces:**
- `secret_store.lookup(attributes: Sequence[str], *, environ: Mapping[str, str], timeout: float = 5.0) -> str | None`. Devolve o segredo sem o `\n` final, ou `None` só com a ausência certa (código 0 e stdout vazio, ou código 1 em silêncio confirmado pela sonda). Levanta `SecretStoreUnavailable` sem `secret-tool` ou com prazo estourado, `SecretStoreError` nas demais falhas do cofre e `SecretTooLarge` com stdout acima de 65.536 bytes.
- `secret_store.is_absent(attributes, *, environ) -> bool`, pela sonda; levanta `SecretStoreError` quando ela não responde.
- `secret_store.store(attributes, label: str, secret: str, *, environ, timeout: float = 30.0) -> None` e `secret_store.clear(attributes, *, environ, timeout: float = 30.0) -> None`, que levantam `SecretStoreError` em qualquer falha.
- `secret_store.child_env(environ: Mapping[str, str]) -> dict[str, str]`.
- `opencode_go.ENV_VAR`, `opencode_go.ATTRIBUTES` e `opencode_go.LABEL`.
- `opencode_go.valid_key(value: str) -> bool`.
- `opencode_go.resolve_key(environ, *, lookup=secret_store.lookup) -> KeyResolution`, com `key: str | None`, `source` (`variable` ou `store`) e `problem` (`None`, `invalid`, `missing` ou `store_unavailable`). O `repr` de `KeyResolution` não mostra a chave.
- `opencode_go.Route` e `opencode_go.ROUTES`.
- `opencode_go.fetch_usage(key: str, route: Route, *, socket_timeout: float = 10.0, total_timeout: float = 30.0, monotonic=time.monotonic, now=...) -> UsageRead`, com o corpo já lido como JSON e o instante da resposta. Levanta `OpenCodeGoFailure(reason: FailureReason, rejected: bool)`, sem texto da fonte (`rejected` marca 401/403).
- `opencode_go.SHAPE`, `opencode_go.build_result(body: object, *, attempted_at, observed_at, generation) -> CollectionResult` e `opencode_go.failure_result(reason, *, attempted_at, generation) -> CollectionResult`.
- `interfaces.cli.opencode_go.collect(force: bool, now=..., route: Route | None = None) -> int`, `key_set() -> int`, `key_clear() -> int` e `key_status() -> int`. O parâmetro `route` só existe para os testes; a CLI sempre usa `ROUTES[0]`.

**Decisões:**
- **Acesso ao cofre pelo `secret-tool`** (recomendação da triagem), com o segredo pelo stdout em pipe no `lookup` e pelo stdin no `store`, nunca em `argv`. É a via da baseline (`MET-P02` §2.1; `fabrica-monitor-launch:5-8`) e não acrescenta dependência Python (`pyproject.toml` sem dependências de runtime; ADR 0001). Alternativa descartada: `secretstorage` ou `keyring`, que trariam `jeepney` e `cryptography`.
- **Entrada própria do METREO** (`application metreo provider opencode-go`) e comandos `key set`, `key clear` e `key status` (recomendação da triagem), pela independência da Fábrica Next (PRD, Resumo e Restrições) e para manter o Resource Monitor intocado. A cópia a partir da baseline é um pipe feito pelo usuário (README e homologação). Alternativa descartada: ler a entrada `application fabrica-monitor`, que acoplaria o METREO à Fábrica.
- **`key set` sem argumento com a chave**, lendo do `getpass` ou do stdin, porque um argumento iria para `/proc/<pid>/cmdline` e para o histórico do shell (PRD, F1 regra 2). Alternativa descartada: `--key <valor>`.
- **Variável `METREO_OPENCODE_GO_API_KEY` com precedência sobre o cofre** (recomendação da triagem). O nome próprio torna a configuração explícita ("variável de ambiente explicitamente configurada", F1 regra 2), e a precedência segue a baseline (`fabrica-monitor-launch:4-11`). Variável inválida não cai para o cofre, porque uma configuração explícita errada deve aparecer, não ser contornada. Alternativa descartada: `OPENCODE_API_KEY`, que outras ferramentas também leem.
- **Ambiente do `secret-tool` por lista de permissões**, com só o necessário para achar o D-Bus da sessão, para a chave da variável e outros segredos do ambiente não chegarem ao subprocesso (F1 regra 2: sem propagação desnecessária). Alternativa descartada: herdar o ambiente.
- **Prazo de 5 s no `lookup` e de 30 s no `store` e no `clear`**. Na coleta, um chaveiro bloqueado não pode segurar a `collect.lock`, e nos comandos `key` o usuário pode precisar desbloquear o chaveiro. Alternativa descartada: sem prazo, que travaria a coleta diante de um prompt de desbloqueio sem ninguém para responder.
- **Validação da chave por ASCII visível, de 1 a 4.096 caracteres**, porque a chave vai num cabeçalho HTTP e `\r`/`\n` permitiriam injetar outro cabeçalho. O formato exato das chaves do OpenCode não está documentado, e a regra aceita qualquer token opaco comum. Alternativa descartada: validar um prefixo específico, sem fonte para ele.
- **Credencial ausente, inválida, cofre indisponível ou chave recusada como `failed`/`auth_error`** (recomendação da triagem), com o motivo que já existe em `FailureReason` (`core/snapshot.py:95-103`) e mensagens fixas que dizem o que fazer. A baseline trata "chave ausente" como erro (`fabrica-monitor.py:60`). Alternativa descartada: `absent`, que pela SPEC-4 é "harness não instalado".
- **Adaptador de rota com uma rota habilitada** (recomendação da triagem). Só `inference/go/v1/usage` foi verificada com o token de API (`fabrica-monitor.py:36`; `MET-P02` §2.2). As outras duas usam `credential.json` e `auth.json` do OpenCode (`MET-P02` §§3.2 e 3.3), e lê-los esbarra na exclusão de credenciais de terceiros (PRD, Fora de escopo). Sem fallback automático entre rotas, uma falha da rota não manda a chave a outro endpoint. Alternativa descartada: tentar as três rotas em sequência com o mesmo token, sem evidência de que as outras o aceitam.
- **`urllib.request` da biblioteca padrão, sem seguir redirecionamentos** (recomendação da triagem), com o cabeçalho incluído por `add_unredirected_header`. O `HTTPRedirectHandler` padrão copia `req.headers` para a nova requisição, e um 3xx levaria a chave a outro host. A dupla defesa (sem redirect e cabeçalho fora de `req.headers`) protege a chave mesmo se o handler for trocado por engano. Alternativa descartada: `curl` por subprocesso, que expõe o token em `/proc/<pid>/cmdline` (`MET-P02` §2.3).
- **Proxy do ambiente respeitado**, porque redes corporativas exigem proxy e a requisição HTTPS passa por túnel `CONNECT`, sem expor o cabeçalho ao proxy. Alternativa descartada: ignorar proxies, que impediria a coleta nessas redes.
- **Prazos de 10 s por operação e 30 s no total, corpo até 1 MiB**. A baseline usa 15 s no total e uma resposta real tem menos de 1 KiB. O prazo total impede que um servidor lento segure a `collect.lock`. Alternativa descartada: só o `timeout` do `urlopen`, que vale por operação e deixaria um gotejamento durar indefinidamente.
- **Janelas** (ajuste da recomendação 7 da triagem):
  - `rolling` como `5h`/`rolling`: a fonte chama a janela de `rolling`, e nas 4.805 leituras da baseline (04 a 08/12/2026, sem uso de 5 h no período) o `resetsAt` ficou a cerca de 5 h do instante da leitura (mediana de 17.997 s) e mudou em 4.495 delas, o que é o comportamento de janela móvel. Com `rolling`, não há `cycle_key` (SPEC-4).
  - `weekly` como `7d`/`fixed`: só dois `resetsAt` distintos no período, ambos segunda-feira 00:00 UTC (07/12 e 14/12).
  - `monthly` como `monthly`/`fixed` sem duração: um único `resetsAt` (17/12, 18:13:31 UTC), com cara de aniversário da assinatura. O mês tem de 28 a 31 dias, e a SPEC-4 reserva o nome `monthly` para esse caso. A triagem sugeria `30d`, rótulo da baseline. Alternativa descartada: `30d`, que afirmaria uma duração que a fonte não garante.
- **`percent` como uso, `remaining = 100 − percent`**, como na baseline (`fabrica-monitor.py:37`), sem tolerância de arredondamento, como na SPEC-6. Alternativa descartada: limitar a 0 e 100, que esconderia um erro da fonte.
- **`resetsAt` como texto ISO 8601**, o formato observado (`2026-12-04T20:00:01.000Z`). Um número passa a ser `schema_drift`. Alternativa descartada: aceitar número e texto, como a baseline, sem evidência de que a API manda número.
- **`status` não usado e bloqueio sempre `unknown`**, porque só o valor `ok` foi observado e a SPEC-4 proíbe inferir bloqueio. Alternativa descartada: `status != "ok"` como `blocked`, sem documentação dos outros valores.
- **Conta ausente**, porque a resposta não identifica a conta e derivar um pseudônimo da chave levaria uma informação da credencial ao snapshot (SPEC-4). Alternativa descartada: hash da chave, que mudaria a série a cada rotação da chave e criaria um vínculo com o segredo.
- **`complete_listing` falso**, para uma janela que deixar de vir ficar `unavailable` com a última leitura, como na SPEC-6. Alternativa descartada: verdadeiro, que a apagaria numa resposta parcial.
- **Coleta única por comando, com single-flight, intervalo de 30 s (120 s depois de falha), `merge_snapshot` e escrita atômica**, como na SPEC-6 e no ADR 0002 (recomendação 8 da triagem). Alternativa descartada: laço de polling próprio, que pertence às interfaces e à #9.
- **Obsolescência de 180 s para `opencode_go`, agora decidida** (recomendação 8 da triagem). Com intervalo de 30 s e prazo de 40 s, 180 s tolera várias coletas perdidas antes de mostrar a leitura como antiga, e uma falha já marca as séries `unavailable`. É o valor do Claude Code e do Codex. Alternativa descartada: 120 s, que marcaria como antiga a leitura depois de uma só coleta lenta seguida de backoff.
- **Sinais tratados com interrupção imediata**, sem o modo diferido do Codex, porque aqui não há grupo de processos longo para encerrar: os únicos filhos são o `secret-tool` e a sonda, ambos encerrados na interrupção. Alternativa descartada: copiar a classe `_Signals` do Codex, com uma complexidade sem uso.
- **Orquestração própria, sem extrair código comum do comando do Codex**, para não mexer num coletor já homologado nesta issue. A extração fica para quando o terceiro coletor ativo (#7) mostrar o que é de fato comum. Alternativa descartada: extrair agora, com risco de regressão no Codex fora do escopo.
- **Cofre e cliente HTTP em `collectors`**, porque fazem parte do mecanismo de coleta, e a TUI e o indicador poderão reutilizá-los sem importar a CLI. Alternativa descartada: `storage`, que é a persistência do METREO, não credenciais de terceiros.

**Fontes da documentação:**
- `secret-tool` (libsecret-tools 0.21.7, instalado nesta máquina): `man secret-tool` (o `store` lê o segredo do stdin até o EOF e guarda um `\n` enviado; o `lookup` só acrescenta `\n` quando o stdout é terminal; código diferente de 0 em falha, sem distinguir "não encontrado" de erro) e `secret-tool` sem argumentos (uso de `store`, `lookup` e `clear`). O código de saída do `clear` sem chave gravada não está documentado; a homologação de 2026-12-08, nesta versão, observou código diferente de 0.
- Python 3.14.4 (`uv run python`): `inspect.getsource(urllib.request.HTTPRedirectHandler.redirect_request)` (copia `req.headers`, exceto os de conteúdo, e não os `unredirected_hdrs`). `getpass`, `ssl.create_default_context`, `datetime.fromisoformat` com `Z` e `json.loads` com `NaN`: biblioteca padrão, não verificada além disso.
- Resposta real da API: `~/.local/state/fabrica/usage/opencode-go.jsonl` (1 linha, 04/12/2026), lida só quanto à forma (`usage.{rolling,weekly,monthly}.{status,percent,resetsAt}`, `percent` número, `resetsAt` texto ISO com milissegundos, `status` `ok`). Os campos da raiz além de `usage` não foram guardados pela baseline. O CA22 confere se há outros.
- Histórico da baseline: `~/.local/state/fabrica/usage/monitor.jsonl`, 4.805 leituras `go` de 04 a 08/12/2026, das quais só `label`, `remaining`, `reset` e horários foram lidos por script.
- Baseline (somente leitura): `fabrica-monitor.py` (`go()`), `~/.local/bin/fabrica-monitor-launch`, `~/.local/bin/opencode-usage` e `opencode-usage-snapshot`, além do `MET-P02` §§2 a 4.
- gh: não citado no desenho técnico.

**ADR:** nenhum. Segue os ADRs 0001 a 0003. O padrão de chave (cofre próprio com `secret-tool`, variável própria com precedência, sem argumento) vale para este coletor, e uma credencial futura de outro coletor decide na própria spec.

## Testes
`pytest`, com relógio de parede, relógio monotônico e prazos por parâmetro, diretórios temporários, um `secret-tool` falso gerado em `tmp_path` e servidores `http.server` em `127.0.0.1` numa thread, com a rota injetada por parâmetro. Os testes de sinais e de `/proc` rodam o METREO num subprocesso (`sys.executable -m metreo`) contra um servidor falso, com a rota injetada por um módulo de teste carregado antes do `main`. Nenhum teste usa o cofre real nem acessa `opencode.ai`. Comandos: `make lint`, `make test`. O CA22 roda à mão na worktree, antes do PR.

## Passos de produção
nenhum

## Riscos e dúvidas
- A API não tem SLA nem versão pública. Uma mudança de rota ou de formato vira `http_error` ou `schema_drift`, com a última leitura preservada, e a correção é trocar a rota ou o formato num ponto só.
- Os campos da raiz além de `usage` são desconhecidos: se existirem, geram avisos `unknown_fields` em toda coleta até serem declarados. O CA22 lista o que aparecer, e o PR declara como não usados os campos encontrados.
- O `secret-tool` não distingue "chave não encontrada" de "cofre com erro" pelo código de saída. O METREO distingue pelo código 1 em silêncio, confirmado pela sonda. Uma ausência em que o `secret-tool` também escreva um aviso no stderr, ou uma máquina sem as bibliotecas da sonda, aparece como cofre indisponível.
- Um chaveiro bloqueado faz o `lookup` estourar os 5 s numa coleta em segundo plano, e o resultado é `auth_error` com "cofre indisponível" até alguém desbloqueá-lo.
- O Python não apaga strings da memória: a chave fica no heap do processo até ele sair. Um core dump poderia contê-la. A coleta é curta e o processo termina logo depois.
- Quem define `METREO_OPENCODE_GO_API_KEY` num arquivo de shell (`.bashrc`) a deixa em texto plano fora dos arquivos do METREO. O README recomenda defini-la só na sessão headless, a partir do cofre ou de outra fonte segura.
- A janela de 5 h foi classificada como `rolling` sem nenhuma leitura com uso no período observado. Se o uso mostrar renovação única no `resetsAt`, a classificação muda para `fixed` num ajuste futuro, e a série muda de `window_kind`.
- O `monthly` sem duração não permite ritmo por hora no ICS (M2) até a SPEC de F6 decidir como tratar janelas nomeadas.
- Com `complete_listing` falso, uma janela que a API deixar de enviar fica no snapshot como `unavailable` até a retenção da #9.
- Sem coleta periódica (#9 a #11), as séries ficam `stale` 180 s depois da última execução do comando.

## Histórico
- 2026-12-08: criação.
- 2026-12-08: mudança (alterar) — a regra do `key clear` sem chave gravada supunha código 0 do `secret-tool`; a homologação mostrou o contrário, e o usuário aceitou o código 1. CAs: incluídos nenhum; removidos nenhum; alterados CA8.
- 2026-12-21: mudança (alterar, #39) — cofre indisponível passa a ser distinguido de chave ausente pelo código 1 em silêncio confirmado pela sonda (o stderr do `lookup` é lido e descartado); `key set` e `key clear` ganham a mensagem de cofre indisponível; `key clear` sem chave mantém o código 1, agora com a mensagem `nenhuma chave do METREO no cofre`; `Ctrl+C` nos comandos `key` sai com 130, sem traceback. CAs: incluídos nenhum; removidos nenhum; alterados CA5, CA7, CA8.
- 2026-12-21: mudança (alterar, #41) — snapshot corrompido é preservado e avisado; erro de uso em português; a sonda entra na decisão sobre sinais. CAs: incluídos nenhum; removidos nenhum; alterados CA17.

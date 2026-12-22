# SPEC-7: Coletor nativo do Google Antigravity via `agy usage --json`

**Issue:** #7 · **PRD:** F1 (usa o contrato de F2) · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-09

## Contexto

O item 21 do fatiamento de M1 (`docs/prd.md`) adiciona o coletor de franquias do Google Antigravity, dependente do contrato da #4 ([SPEC-4](SPEC-4.md)). A baseline do Resource Monitor já consulta a CLI nativa `agy usage --json`, que entrega grupos e buckets de limites; a documentação do Antigravity informa que o comando funciona sem iniciar sessão interativa e, desde a versão 1.5.22, aceita JSON. O acesso continua usando a autenticação própria do Antigravity CLI.

## Objetivo

`metreo antigravity collect` consulta uma vez o `agy` instalado, converte as franquias ao contrato de snapshot e preserva a última leitura válida em falhas, sem afetar os outros coletores.

## Comportamento esperado

### Comando e execução

| Comando | Efeito |
|---|---|
| `metreo antigravity collect [--agy <caminho>] [--force]` | consulta uma vez as franquias e grava `antigravity/snapshot.json` no diretório de estado |

- Sem `--agy`, localiza `agy` somente pelo `PATH` do processo METREO. Sem executável, registra `absent`.
- Com `--agy`, torna o caminho absoluto a partir do diretório atual sem resolver links. Precisa ser arquivo regular executável; caso contrário, erro de uso (saída 2), sem criar estado, iniciar processo ou gravar snapshot.
- A invocação é exatamente `[agy, "usage", "--json"]`, sem shell e sem entrada. O `agy` decide a autenticação por sua configuração normal; METREO não lê nem altera arquivos de credenciais, não extrai tokens e não passa credenciais por argumentos.
- O processo roda com diretório atual `antigravity/` dentro do diretório de estado, `close_fds=True`, novo grupo de processos e ambiente limitado a `PATH`, `HOME`, `USER`, `LOGNAME`, variáveis de idioma/localidade e fuso, `TMPDIR`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`, variáveis de proxy em maiúsculas/minúsculas e `SSL_CERT_FILE`/`SSL_CERT_DIR`, quando presentes. Outras variáveis não são herdadas.
- O timeout total é 30 s desde o início do subprocesso. O stdout tem limite de 1 MiB; até esse limite, o JSON é lido em UTF-8. Um byte acima é `invalid_response`. O stderr não é capturado nem exibido; conteúdo bruto, mensagens e exceções do `agy` nunca são persistidos ou impressos.
- Em timeout, sinal, falha ou após uma resposta normal, fecha pipes, envia `SIGTERM` ao grupo, espera até 2 s, envia `SIGKILL` ao grupo e recolhe o processo líder. Assim, filhos do `agy` não ficam ativos. A instalação dos handlers de `SIGTERM`, `SIGINT` e `SIGHUP` vale da entrada do comando ao fim da consulta; um sinal recebido interrompe com saída `128 + sinal`, mensagem fixa e sem gravação.

### Estado compartilhado e concorrência

- Diretório: `files.state_dir() / "antigravity"` (`$XDG_STATE_HOME/metreo/antigravity`, ou `~/.local/state/metreo/antigravity`). Diretório `0o700`; arquivos `0o600`.
- A trava `collect.lock` é não bloqueante e impede chamadas simultâneas. Ocupada, a execução sai com 0 sem consultar nem gravar.
- Sob `snapshot.lock` com espera máxima de 5 s, carrega o snapshot e solta a trava antes de iniciar o subprocesso. Depois de `ok`, `waiting` ou `absent`, sem `--force`, pula nova consulta se a tentativa anterior tiver menos de 30 s. Depois de `failed`, usa 120 s. A diferença zero pula; exatamente 30/120 s coleta; horário anterior no futuro não pula. `--force` ignora apenas o intervalo, nunca a trava de coleta. Não há configuração para desabilitar harnesses nesta issue; `disabled` fica fora do escopo, como nas SPEC-6 e SPEC-8. O pulo depois de `ok` ou `waiting` sai com 0 e sem saída; depois de `failed` ou `absent`, sai com 1 e uma linha fixa em stderr (tabela de situações). Um `--agy` válido na chamada não fura o intervalo.
- Na gravação, remove temporários antigos, relê sob `snapshot.lock`, aplica `merge_snapshot` e grava atomicamente. `attempted_at` é o início da consulta; `generation` é a lida antes dela (ou 0 sem snapshot). Não mantém trava durante o subprocesso.
- Erro de sistema operacional ao criar, ler ou gravar estado sai com 1 e mensagem fixa. Snapshot corrompido, de versão desconhecida ou de outro harness é preservado byte a byte: a execução sai com 1 e avisa como na tabela de situações, sem consultar (se a corrupção surgir durante a consulta, sem gravar).

### Formato de entrada e schema drift

A entrada é um objeto JSON UTF-8. O schema declara: `status` como texto; `command.data.groups` como lista de grupos; cada grupo tem `name` texto e `buckets` como lista; cada bucket tem `id` e `window` texto, `remaining_fraction` número e `reset_time` texto opcional que aceita `null`. `description` no grupo é opcional, texto ou `null`, e não participa do mapeamento. Campos adicionais não declarados viram avisos de schema drift.

- JSON inválido, raiz que não é objeto, campos obrigatórios ausentes, tipos incompatíveis, status ausente/não textual, grupos não lista ou limite acima de 64 grupos ou 64 buckets por grupo resultam em `failed/invalid_response` ou `failed/schema_drift`, conforme o contrato da SPEC-4. O objeto raiz e cada entrada desconhecida são tratados pelo `check_shape`; nenhum valor, nome de campo desconhecido ou dado bruto da fonte entra em mensagem/achado.
- Se `status` é texto, mas diferente de `SUCCESS`, registra `failed/process_error` com mensagem fixa. Isso cobre, por exemplo, a conta não autenticada ou o uso de uma chave Gemini API, cenário em que a documentação oficial informa que `agy usage` não está disponível.
- Um campo novo é aviso não bloqueante; campo obrigatório ausente, tipo errado, valor não finito ou `null` proibido é quebra e resulta em `failed/schema_drift`. Chaves JSON repetidas resultam em `invalid_response`.

### Mapeamento

- Cada grupo da fonte gera métricas para seus buckets com identidade `Harness.ANTIGRAVITY`, `Source.AGY_USAGE`, `account=None`, `precision=native`, `completeness=complete` e `blocking=unknown`. A CLI não fornece pseudônimo de conta usado pela linha de comando; METREO não deriva conta de credencial.
- O `limit_group` preserva o nome do grupo para não fundir grupos diferentes: recebe `gemini-<slug>` se algum `bucket.id` começa com `gemini-`; caso contrário `claude-agy-<slug>` se algum começa com `3p-`; caso contrário `agy-<slug>`, onde o nome do grupo vira minúsculas e cada sequência fora de `[a-z0-9_.-]` vira `-`. O slug deve ser não vazio e o resultado respeita o limite de 64 caracteres. Colisão após normalização ou bucket duplicado em `limit_group + window` resulta em `invalid_response` em vez de sobrescrever uma franquia. A precedência `gemini` antes de `claude-agy` preserva a classificação da baseline e acrescenta o grupo de origem à identidade.
- `window`: `5h` é `5h/fixed/18000`; `weekly` é `7d/fixed/604800`; duração explícita canônica `<n>m`, `<n>h` ou `<n>d` usa a duração correspondente em segundos, conforme SPEC-4; outro rótulo estável usa `unknown/unknown` sem duração. Cada `limit_group` pode conter no máximo uma métrica por janela; durações inválidas são rejeitadas como `invalid_response`.
- `remaining_percent = remaining_fraction × 100`. O valor é aceito como disponível somente se for número finito (booleano não conta) entre 0 e 1, inclusive; fora do intervalo a série é registrada sem valor, com disponibilidade `unavailable`, e as outras séries válidas continuam. NaN e infinito são `schema_drift`.
- `reset_time` com data/hora ISO 8601 e fuso é convertido para UTC e truncado a segundos. Ausente, `null` ou o sentinela `1970-01-01T00:00:00Z` significa sem reset conhecido. Data inválida, sem fuso ou fora do intervalo aceito omite aquela série; se todas forem omitidas, a coleta é `failed/invalid_response`.
- `observed_at` é o instante em que o processo termina com sucesso, lido do relógio injetável. `complete_listing=false`: se um bucket deixar de aparecer, a série anterior continua no snapshot como indisponível, em vez de ser removida. Sem buckets, resultado `waiting`; com uma ou mais métricas, resultado `ok`, mesmo que todas estejam sem valor por percentual fora do contrato. Se não restar nenhuma métrica após validar grupos, janelas e resets, resultado `failed/invalid_response`.
- Falha após sucesso mantém o valor, `observed_at` e `last_success_at` anteriores, marca as métricas como indisponíveis e atualiza `last_attempt_at`, estado e motivo. A próxima coleta `ok` limpa o motivo, conforme merge da SPEC-4.

### Situações e saída

| Situação | Resultado e saída |
|---|---|
| `agy` não encontrado no `PATH` | `absent`, grava snapshot e sai 1: `antigravity: agy não encontrado no PATH; indique-o com --agy` |
| Caminho explícito inválido | erro de uso, sai 2; sem consulta ou gravação |
| Processo termina com código diferente de zero, status não `SUCCESS`, ou não inicia | `failed/process_error`, mensagem fixa `antigravity: falha na coleta (process_error)`; sai 1 |
| Limite de 30 s excedido | `failed/timeout`, mensagem fixa; sai 1 |
| JSON ou conteúdo excede/viola o formato | `failed/invalid_response` ou `failed/schema_drift`, mensagem `antigravity: falha na coleta (<motivo>)`; sai 1 |
| Erro inesperado do METREO durante consulta/conversão | `failed/internal_error`, mensagem `antigravity: erro interno do METREO`; sai 1 |
| Nenhum bucket na resposta válida | `waiting`; sai 0 |
| Resposta válida com métricas | `ok`; sai 0 |
| Falha ao acessar o diretório de estado ou as travas | sai 1 com mensagem fixa, sem traceback |
| `snapshot.json` corrompido, de versão desconhecida ou de outro harness | preservado, sai 1: `antigravity: antigravity/snapshot.json está corrompido ou é de outra versão e foi preservado; veja "Recuperação de estado local" no README` |
| Trava de coleta ocupada | sai 0 sem consultar nem mudar o snapshot |
| Coleta pulada pelo intervalo depois de `ok` ou `waiting` | sai 0, sem saída, sem consultar nem mudar o snapshot |
| Coleta pulada pelo intervalo depois de `failed` | sai 1 sem consultar nem mudar o snapshot: `antigravity: coleta pulada: a última tentativa falhou (<motivo>); use --force para tentar de novo` (`<motivo>` é o `failure_reason` do snapshot) |
| Coleta pulada pelo intervalo depois de `absent` | sai 1 sem consultar nem mudar o snapshot: `antigravity: coleta pulada: o harness não foi encontrado na última tentativa; use --force para tentar de novo` |
| `SIGTERM`, `SIGINT` ou `SIGHUP` durante consulta | sai 143, 130 ou 129, sem gravar; mensagem fixa `antigravity: coleta interrompida` |

`DEFAULT_POLICIES[Harness.ANTIGRAVITY]` fica com idade máxima de 180 s, medida de `observed_at`; idade 180 s ainda é atual e acima disso é antiga. A obsolescência não substitui o estado de falha, que já marca imediatamente a última leitura como indisponível.

## Telas

nenhuma (Interface: não)

## Critérios de aceite

| ID | Critério | Verificação |
|---|---|---|
| CA1 | `metreo antigravity collect` e `--force` são reconhecidos; `--agy` valida caminho antes de criar estado, e ausência de executável resulta em `absent`. O parser não aceita argumentos extras nem shell commands | unitário `tests/test_cli.py` e `tests/test_antigravity_cli.py` |
| CA2 | Amostra baseada no contrato da baseline converte todos os grupos e buckets em métricas Antigravity com `source=agy_usage`, `account=None`, `precision=native`, `completeness=complete`, `blocking=unknown`, valores percentuais, janela e reset corretos | unitário `tests/test_antigravity_collector.py` |
| CA3 | A classificação preserva grupos distintos como `gemini-<slug>`, `claude-agy-<slug>` e `agy-<slug>`; precedência quando há IDs dos dois prefixos é determinística; grupos/buckets até 64 são aceitos e o 65º é rejeitado; slugs vazios, longos e colidentes, buckets repetidos e nomes de janelas inválidos não sobrescrevem séries | unitário `tests/test_antigravity_collector.py` |
| CA4 | `remaining_fraction` aceita 0 e 1, rejeita booleanos como número e converte exatamente em 0% e 100%; valores negativos ou acima de 1 geram série `unavailable` sem valor, e somente métricas nessas condições ainda formam resultado `ok`; decimal válido mantém precisão; NaN e infinitos geram `schema_drift` | unitário `tests/test_antigravity_collector.py` |
| CA5 | Datas com fuso são normalizadas para UTC e truncadas a segundos; ausente, `null` e o sentinela de 1970 não produzem reset; datas sem fuso, malformadas ou fora do intervalo omitem somente a série afetada; se nenhuma série restar, o resultado é `invalid_response` | unitário `tests/test_antigravity_collector.py` |
| CA6 | Campo novo produz aviso sem quebrar a coleta, sem criar métrica extra; campos/tipos obrigatórios ausentes, tipos incompatíveis e valores não finitos geram quebra de drift sem valores ou nomes da entrada nos achados | unitário `tests/test_antigravity_collector.py`, cobrindo a raiz, grupo e bucket |
| CA7 | Saída não-zero, status textual diferente de `SUCCESS`, JSON malformado, UTF-8 inválido, duplicação de chave e limites de grupos/buckets excedidos produzem falha sanitizada; stdout de exatamente 1 MiB é aceito e um byte acima resulta em `invalid_response`; sem conteúdo do stdout/stderr ou segredo sintético em snapshot, logs, stdout ou stderr do METREO | subprocesso `tests/test_antigravity_cli.py` |
| CA8 | O comando é exatamente `[agy, "usage", "--json"]`, `shell=False`, stdin fechado, stdout limitado a 1 MiB, stderr em `DEVNULL`, ambiente contendo apenas a lista especificada, diretório de trabalho do coletor e grupo de processos dedicado | subprocesso `tests/test_antigravity_cli.py` |
| CA9 | Processo que não responde resulta em `timeout` no limite inclusivo de 30 s; no timeout, em sinal e após resposta bem-sucedida, o grupo do processo e seus filhos terminam e a trava é liberada | subprocesso `tests/test_antigravity_cli.py`, com relógio monotônico controlado e fakes |
| CA10 | `SIGTERM`, `SIGINT` e `SIGHUP` durante a coleta saem com 143, 130 e 129, respectivamente, imprimem apenas a mensagem fixa e não alteram `snapshot.json` | subprocesso `tests/test_antigravity_cli.py` |
| CA11 | Intervalo: diferença zero e 29 s pulam após resultado não falho, 30 s coleta; 119 s pula após falha, 120 s coleta; tentativa no futuro coleta; `--force` ignora intervalo. Pulos não iniciam processo nem alteram snapshot | unitário `tests/test_antigravity_cli.py` com relógio injetável |
| CA12 | Trava `collect.lock` ocupada sai com 0 sem executar; `snapshot.lock` espera no máximo 5 s (no próprio prazo, encerra com erro) em leitura/gravação; a trava curta fica livre durante subprocesso e duas coletas concorrentes iniciam no máximo um `agy` | subprocesso `tests/test_antigravity_cli.py` |
| CA13 | Sucesso seguido de timeout, ausência, erro de processo, resposta inválida ou drift mantém valor, `observed_at` e `last_success_at`, marca a série indisponível, registra tentativa/motivo; sucesso posterior atualiza valor e limpa motivo; série que sumiu da listagem fica indisponível | unitário `tests/test_antigravity_cli.py`, com merge e leitura de snapshot |
| CA14 | Diretório `0o700`, arquivo `0o600`, escrita atômica e temporários órfãos removidos na gravação; estado de outros harnesses não muda em coleta `ok`, `failed` ou `absent` | unitário `tests/test_antigravity_cli.py` |
| CA15 | Política de `Harness.ANTIGRAVITY` é 180 s: exatamente 180 s é atual, acima disso é antiga; alterar a política não muda as dos demais harnesses | unitário `tests/core/test_staleness.py` |
| CA16 | `make lint` e `make test` passam, fronteiras de camadas são respeitadas e nenhuma dependência de runtime é adicionada | comandos e leitura de `pyproject.toml` |
| CA17 | Homologação na máquina do usuário: com uma conta Antigravity compatível e `agy` 1.5.22 ou superior, executar a coleta em estado temporário; confirmar que os grupos/janelas e percentuais correspondem ao JSON nativo coletado em duas leituras antes/depois (sem mudança de reset), que não há processo restante e que o estado temporário contém só o snapshot esperado | manual — executado pelo agente na worktree antes do PR, com saída e dados de conta mantidos fora do Git |

## Fora de escopo

- Extrair, renovar, armazenar ou alterar credenciais OAuth do Antigravity, acessar banco SQLite, protocolo protobuf ou porta do language server.
- Coletar tokens, custos, sessões, telemetria ou prompts.
- Gerenciar múltiplas contas/perfis; ativar, desativar ou instalar o Antigravity CLI.
- Alterar o Resource Monitor, executar o `agy` de forma residente ou implantar coleta automática em background.

## Desenho técnico

**Arquivos e módulos:**
- Criar `src/metreo/collectors/antigravity.py`: schema esperado, conversão de JSON e erro de consulta sanitizado.
- Criar `src/metreo/interfaces/cli/antigravity.py`: `collect`, resolução/validação de executável, estado, travas, timeout, encerramento do grupo, sinais e mensagens.
- Alterar `src/metreo/interfaces/cli/main.py`: registrar `antigravity collect`; manter os comandos existentes.
- Alterar `src/metreo/core/staleness.py`: fixar em 180 s a política Antigravity que hoje está provisória.
- Alterar `tests/test_cli.py` e `tests/core/test_staleness.py`; criar `tests/agy_fake.py`, `tests/test_antigravity_collector.py` e `tests/test_antigravity_cli.py`.
- Não remover ou substituir módulos existentes; o contrato de snapshot, persistência e restantes coletores continuam sendo os consumidores neutros.

**Dados:** snapshot JSON no contrato da SPEC-4 em `antigravity/snapshot.json`; sem mudança de schema, dependência ou segredo persistido.

**Interfaces:** comando público `metreo antigravity collect [--agy <caminho>] [--force]`; entrada privada `build_result(body, attempted_at, observed_at, generation)` e leitor de uso que aceita JSON já parseado e devolve resultado/falha sem mensagens do upstream.

**Decisões:**
- Chamar a CLI oficial em sequência de argumentos com `shell=False`, sem credenciais em argv, e delegar ao Antigravity a autenticação/configuração. É o mecanismo nativo pedido no PRD e usado pela baseline. Alternativa descartada: API privada, leitura de banco de credenciais, protobuf ou PTY.
- Aplicar timeout total de 30 s e encerrar o grupo completo do processo; esse prazo vem do ADR 0002 e da baseline, enquanto grupo dedicado evita filhos órfãos. Alternativa descartada: espera ilimitada ou matar apenas o líder.
- Limitar a resposta a 1 MiB, a 64 grupos e a 64 buckets por grupo, e declarar listagem incompleta; protege memória e mantém séries ausentes indisponíveis pela regra de preservação de última leitura válida do PRD e da SPEC-4. Alternativa descartada: resposta sem teto ou remoção automática de séries ausentes.
- Reusar diretório, travas, intervalos de 30/120 s e tratamento de sinais já usado pelos coletores Codex/OpenCode, alterando apenas identidade do harness e duração específica de 30 s. Alternativa descartada: política isolada que permita coletas concorrentes ou polling mais agressivo.
- Isolar falhas por coletor, limitar o timeout, persistir com permissões privadas e manter a última leitura válida em falha (recomendação da triagem, baseada no PRD e no ADR 0002). Alternativa descartada: deixar timeout/falha do `agy` interromper outros coletores ou apagar valor válido anterior.
- Fixar idade máxima em 180 s, alinhada ao Codex e Claude, tolerando coletas perdidas e uma coleta que chegue ao timeout. Alternativa descartada: tornar antiga após apenas uma tentativa perdida.
- Tratar `status != "SUCCESS"` como falha sanitizada `process_error`; a API documenta o status textual e a baseline só mapeia saída bem-sucedida. Alternativa descartada: interpretar mensagens arbitrárias de erro como dado de franquia.

**Fontes da documentação:**
- Antigravity CLI — [Model quotas (/usage)](https://antigravity.google/docs/cli/commands/usage/): informa `agy usage`, formato JSON, versão mínima 1.5.22 e indisponibilidade para login via Gemini API key; não publica o schema JSON detalhado. A conversão segue o contrato usado pela baseline local `resource-monitor-baseline/antigravity-usage`.
- Python 3.14 — [`subprocess`](https://docs.python.org/3.14/library/subprocess.html): execução sem shell, timeout e gestão de grupo via `Popen`; `run(timeout=...)` mata somente o processo filho, por isso a decisão usa grupo de processo para tratar descendentes.
- `gh 2.106.0` — `gh issue comment --help`, `gh issue edit --help`, `gh api --help`; flags consultadas: `--body-file`, `--add-label`, `--remove-label`, `-R/--repo`. Não há campo `--json` citado pela spec.

**ADR:** nenhum

## Testes

Os testes unitários exercitam amostras de JSON sem credenciais nem rede e cobrem schema drift, conversão, percentuais, identidade, datas e colisões. Os subprocessos falsos cobrem argv/env, limites, timeout, sinais, isolamento de falhas, travas, armazenamento, mensagens e saída CLI. A suíte final roda `make lint` e `make test`; a homologação CA17 depende de uma conta Antigravity da máquina local e não usa dados reais nos artefatos versionados.

## Passos de produção

nenhum

## Riscos e dúvidas

- O Antigravity CLI documenta a disponibilidade do comando e os campos visíveis na tabela, mas não publica o schema completo; fixtures da baseline e testes de contrato detectarão mudanças sem incorporar valores de conta.
- A chamada nativa pode consultar o backend Google e atualizar configuração/cache próprios do Antigravity; METREO não envia prompts/código nem contorna essa operação autorizada pelo comando.
- Sessões autenticadas só com Gemini API key não são suportadas por `agy usage`; o comando registra erro sanitizado e conserva a última leitura.
- A identidade por prefixos `gemini-`/`3p-` segue a baseline; novas famílias recebem grupos `agy:<slug>`, sujeitos ao teto e a colisões definidos acima.

## Histórico

- 2026-12-09: criação.
- 2026-12-21: mudança (alterar, #41) — snapshot corrompido é preservado e avisado; a mensagem de `agy` ausente orienta `--agy`. CAs: incluídos nenhum; removidos nenhum; alterados nenhum.

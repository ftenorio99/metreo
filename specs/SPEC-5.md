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
| `metreo claude install` | usuário | passa a entrada da `statusLine` pelo METREO |
| `metreo claude uninstall` | usuário | devolve a `statusLine` anterior |
| `metreo claude statusline --config-dir <dir> --state-dir <dir>` | Claude Code | repassa o stdin e captura |

`install` e `uninstall` saem com 0 quando fazem ou quando não há o que fazer, e com 1 quando recusam. Toda recusa explica o motivo em stderr e não altera arquivo nenhum. Nenhuma mensagem reproduz o comando anterior nem outro valor do `settings.json`. Os dois rodam sob uma trava própria; sem obtê-la em 5 s, recusam.

O diretório de configuração é `$CLAUDE_CONFIG_DIR`; sem a variável (ou vazia), `~/.claude`. O arquivo é o `settings.json` dele. Configurações de projeto e gerenciadas não são lidas nem alteradas.

### Formato do comando instalado
O comando anterior **não é copiado para nenhum arquivo do METREO**: ele continua dentro do próprio `statusLine.command`, e o METREO só entra antes dele num pipe.

Com comando anterior (`<ANTERIOR>` byte a byte, sem escape):

```sh
{ '<python>' -I -m metreo claude statusline --config-dir '<config>' --state-dir '<estado>' 2>/dev/null || cat; } | (
:
<ANTERIOR>
)
```

Sem comando anterior:

```sh
'<python>' -I -m metreo claude statusline --config-dir '<config>' --state-dir '<estado>' >/dev/null 2>&1 || :
```

- O shell que o Claude Code já usa executa o comando anterior, que recebe os mesmos bytes e o mesmo ambiente e define a saída e o código de saída.
- Se o METREO não existir ou falhar antes de ler o stdin, o `cat` o repassa e a statusline anterior continua.
- `<python>` é `sys.executable`, sem resolver links. `<estado>` é o diretório de estado do METREO resolvido na instalação, para o ambiente do Claude Code não mudar o destino. Os três caminhos vão sempre entre aspas simples, com cada apóstrofo escrito como `'\''`.
- **Reconhecimento:** é do METREO só o comando que, depois de extraídos os caminhos e o `<ANTERIOR>`, é reproduzido byte a byte por um dos dois formatos. Um comando que contenha `metreo claude statusline` e não seja reconhecido é **estranho**: `install` e `uninstall` recusam.
- Editar o `<ANTERIOR>` dentro dos parênteses mantém o reconhecimento, e `uninstall` devolve a versão editada.
- O METREO nunca localiza nem executa o comando anterior; por isso reinstalar não cria recursão.

### Um perfil por vez
Nesta etapa, só um diretório de configuração pode ter a captura instalada.
- `install.json` guarda só a versão e o caminho do `settings.json` instalado.
- `install` em outro perfil recusa se o arquivo registrado ainda tem comando do METREO (reconhecido ou estranho) ou não pode ser lido como JSON. Se o arquivo não existe mais ou não tem esse comando, o registro é substituído.
- `install.json` corrompido ou de versão desconhecida: `install` recusa e explica que ele pode ser apagado depois de confirmar que nenhum outro perfil usa o METREO.
- `statusline` só captura quando o diretório de configuração do seu ambiente é o mesmo de `--config-dir` (caminhos resolvidos). Senão, só repassa: um `settings.json` copiado para outro perfil não mistura contas.

### Instalação
| Situação | Resultado |
|---|---|
| diretório de configuração inexistente | recusa |
| `settings.json` inexistente | cria só com `statusLine` |
| JSON inválido ou raiz que não é objeto | recusa |
| `statusLine` que não é `{"type": "command", "command": <texto não vazio>}`, com ou sem outros campos | recusa |
| sem `statusLine` | adiciona `type` e `command` (formato sem anterior) |
| com `statusLine` de outro comando | troca **só** `command` (formato com anterior) |
| comando anterior que contém `<<` ou termina em número ímpar de `\` | recusa: não dá para envolvê-lo sem mudar o sentido |
| já instalado, mesmos caminhos | nada muda no `settings.json`; recria o registro se faltar |
| já instalado, caminhos diferentes | regrava com os caminhos novos e o mesmo `<ANTERIOR>` |
| comando estranho | recusa |
| caminho do Python, da configuração ou do estado com caractere de controle | recusa |
| `<python> -I -m metreo --version` falha | recusa |
| arquivo mudou entre a leitura e a troca | recusa |
| `disableAllHooks` verdadeiro | instala e avisa que a statusline não vai rodar |

### Desinstalação
A desinstalação depende só do `settings.json`.

| Situação | Resultado |
|---|---|
| `settings.json` inexistente, sem `statusLine` ou com comando sem relação com o METREO | não altera o `settings.json`, sai 0 |
| JSON inválido ou raiz que não é objeto | recusa |
| comando reconhecido com anterior | `command` volta a ser o `<ANTERIOR>`; os outros campos ficam como estão hoje |
| comando reconhecido sem anterior | remove a chave `statusLine` |
| comando estranho | recusa e avisa que o comando anterior continua legível no próprio arquivo |
| arquivo mudou entre a leitura e a troca | recusa |

Quando sai com 0, apaga o registro e o `capture.json` se o registro aponta para este `settings.json`, inclusive como sobra de uma desinstalação interrompida. Registro ilegível é mantido, com aviso. O diretório de estado usado é o do comando instalado; sem comando, o do ambiente atual.

### Escrita do `settings.json`
- Atômica: arquivo temporário `0o600` com prefixo `.metreo-tmp-` no mesmo diretório do destino, depois renomeado. Falha apaga o temporário; sobras com o prefixo são removidas na execução seguinte de `install` ou `uninstall`.
- Mantém as permissões do arquivo (novo: `0o600`). Se for link simbólico, grava no destino sem trocar o link.
- Os dados são preservados; a formatação passa a ser JSON com 2 espaços, sem escapar acentos e com quebra de linha final. Um arquivo criado pelo `install` fica como `{}` depois do `uninstall`.
- Nenhuma cópia do `settings.json` é guardada.
- A ordem é: conferir que o arquivo não mudou, gravar o registro, renomear. Um registro sem comando correspondente é inofensivo.

### Execução da statusline
1. Lê todo o stdin em bytes.
2. Escreve os mesmos bytes em stdout e fecha a saída. Erro de escrita (comando anterior que não lê) é ignorado.
3. Tenta capturar. Qualquer falha é engolida.
4. Sai com 0.

Nada é interpretado nem importado da captura antes do passo 2. A espera pela trava de captura é de no máximo 200 ms; passado o prazo, aquela captura é descartada.

### Captura
`capture.json` guarda:
- por janela: `used_percentage`, `resets_at`, horário da captura e se a última leitura foi inválida;
- os achados de drift e o motivo de falha;
- por sessão: SHA-256 do `session_id`, último `cost.total_api_duration_ms` e os últimos valores das janelas enviados por ela.

Nenhum outro campo do stdin é guardado. `capture.json` corrompido ou de versão desconhecida é tratado como vazio e regravado.

**Avaliação do stdin, nesta ordem** (vale a primeira linha que se aplica):

| Stdin | Efeito |
|---|---|
| não é JSON, ou a raiz não é objeto | registra a falha `invalid_response` |
| sem a chave `rate_limits`, ou `rate_limits` objeto vazio depois de retirar `spend_limit` | só atualiza o registro da sessão |
| quebra de formato | registra a falha `schema_drift` com os achados |
| `rate_limits` com chaves, mas sem `five_hour` nem `seven_day` | registra a falha `schema_drift` com o achado de campos desconhecidos |
| leitura que não é nova | só atualiza o registro da sessão |
| leitura nova | aplica as janelas, troca os avisos de drift e limpa a falha, mesmo que todas as janelas sejam ignoradas |

Uma falha registrada só é limpa por uma leitura nova.

**Formato verificado.** `check_shape` recebe uma projeção do stdin com apenas `rate_limits` (já sem `spend_limit`), `session_id` e `cost.total_api_duration_ms`, de modo que os caminhos dos achados começam por esses nomes e os demais campos não viram aviso. `session_id` (texto) e `cost.total_api_duration_ms` (número) são obrigatórios; `five_hour` e `seven_day` são opcionais, cada um com `used_percentage` (número, obrigatório) e `resets_at` (inteiro ou número, opcional).

**Leitura nova.** O Claude Code reexecuta a statusline sem resposta da API, e uma sessão parada reenvia valores antigos.
- A leitura é nova só quando a sessão **já é conhecida** e (a) `total_api_duration_ms` aumentou, ou (b) alguma janela que ela já tinha enviado mudou de `used_percentage` ou `resets_at`.
- A primeira vez que uma sessão é vista só registra a base, com ou sem `rate_limits`. Isso vale também logo depois de instalar.
- Duração menor, com os mesmos valores, só substitui a base.
- Toda execução que identifica a sessão renova a posição dela na lista, inclusive repetida. São lembradas 32 sessões; a 33ª descarta a vista há mais tempo, que volta a ser "primeira vez".

**Aplicação de cada janela da leitura nova, nesta ordem:**
1. `resets_at` menor ou igual a 0, ou posterior à captura em mais que a duração da janela somada a 24 h, é tratado como ausente.
2. `resets_at` menor ou igual ao horário da captura: ciclo encerrado, a janela é ignorada.
3. `used_percentage` de -0,001 a 0 vira 0, e de 100 a 100,001 vira 100, inclusive nos extremos. Fora disso, a janela é marcada como inválida e **mantém o último valor, `resets_at` e horário válidos**.
4. Valor válido substitui o guardado e limpa a marca. Sem `resets_at` na leitura, fica o guardado se ainda for futuro; senão, nenhum.

Um `resets_at` anterior ao guardado é aceito (por exemplo, depois de trocar de conta com `/login`). A tolerância de 60 s entre ciclos continua sendo a de `merge_snapshot`. Janela ausente na leitura fica como está.

### Resultado da coleta
| Situação, nesta ordem | `status` |
|---|---|
| sem `claude` no `PATH` e sem diretório de configuração | `absent` |
| sem arquivo de captura | `waiting` |
| arquivo ilegível por permissão ou erro de E/S | `failed`, `internal_error` |
| arquivo corrompido ou de versão desconhecida | `failed`, `invalid_response` |
| falha registrada | `failed`, com o motivo; achados só em `schema_drift` |
| nenhuma janela com valor nem marcada como inválida | `waiting` |
| nenhuma janela utilizável (todas as existentes marcadas como inválidas) | `failed`, `invalid_response` |
| demais | `ok`, com os avisos de drift |

Só `ok` leva métricas.

| Campo da métrica | `five_hour` | `seven_day` |
|---|---|---|
| `window` / duração | `5h` / 18000 s | `7d` / 604800 s |
| `window_kind` | `fixed` | `fixed` |
| `limit_group`, `account` | `default`, ausente | `default`, ausente |
| `remaining_percent` | `100 - used_percentage`, com 6 casas | idem |
| precisão, completude, bloqueio, procedência | `native`, `complete`, `unknown`, `claude_statusline` | idem |

- `observed_at` é o horário da captura da janela; `attempted_at`, o da coleta.
- `complete_listing` é sempre falso: a fonte omite janelas.
- Janela marcada como inválida sai como `unavailable`, sem valor e sem `observed_at`; `merge_snapshot` preserva o valor anterior do snapshot.
- A idade máxima de 180 s é **mantida**. Como repetição não renova o horário, uma sessão aberta e parada fica `stale` depois de 180 s, com ou sem `refreshInterval`.

## Telas
nenhuma (Interface: não)

## Critérios de aceite
| ID | Critério | Verificação |
|---|---|---|
| CA1 | Cada linha da tabela "Instalação" produz o resultado descrito; nas recusas, os bytes de `settings.json` e do registro não mudam | unitário `tests/test_claude_install.py` |
| CA2 | Cada linha da tabela "Desinstalação" produz o resultado descrito; instalar e desinstalar devolve o mesmo conteúdo JSON e o mesmo `command` byte a byte; um `refreshInterval` alterado no meio é mantido; uma segunda desinstalação limpa as sobras de uma interrompida | unitário `test_claude_install.py` |
| CA3 | Reconhecimento: comandos com aspas, espaços, várias linhas, comentário no fim e só comentário fazem a ida e volta; `2>/dev/null` acrescentado, `algo \|` na frente e o comando do METREO dentro de outro são estranhos; um `<ANTERIOR>` editado continua reconhecido; instalar duas vezes não aninha | unitário `test_claude_install.py` |
| CA4 | Um perfil por vez: cada regra de "Um perfil por vez", inclusive `CLAUDE_CONFIG_DIR` vazia e `XDG_STATE_HOME` ausente ou relativa | unitário `test_claude_install.py` |
| CA5 | Permissões, link simbólico, formatação e escrita atômica seguem as regras; falha injetada antes da troca deixa o original intacto e sem temporário; sobra com o prefixo é removida; a trava ocupada por mais de 5 s causa recusa | unitário `test_claude_install.py` |
| CA6 | Com um segredo sintético no comando anterior e em `env`, ele não aparece em nenhum arquivo sob o estado do METREO, nas saídas de `install` e `uninstall` (sucesso, recusas e erros) nem nos argumentos do processo do METREO | unitário e subprocesso `test_claude_install.py` |
| CA7 | O comando instalado, executado por `/bin/sh -c`, entrega ao anterior os mesmos bytes e `COLUMNS` e devolve a saída e o código dele, inclusive: anterior que não lê um stdin de 1 MB, `yes \| head -n1` sem erro, caminho do Python com espaço e apóstrofo, e um diretório atual com um pacote `metreo/` falso | subprocesso `tests/test_claude_statusline.py` |
| CA8 | Com o Python do comando inexistente, o pacote não importável, stdin inválido, estado sem permissão de escrita, trava ocupada além de 200 ms ou outro diretório de configuração, o anterior ainda recebe os bytes; sem anterior, saída vazia e código 0 | subprocesso `test_claude_statusline.py` |
| CA9 | Cada linha de "Avaliação do stdin" e a ordem entre elas, inclusive `rate_limits` `null` e `[]`, chave renomeada, `spend_limit` com `null` sem afetar as janelas e os caminhos dos achados | unitário `tests/test_claude_collector.py` |
| CA10 | Cada regra de "Leitura nova", inclusive primeira vez depois de instalar, duração maior, igual e menor, valores alterados com a mesma duração e a 33ª sessão | unitário `test_claude_collector.py` |
| CA11 | Cada passo de "Aplicação de cada janela", nos limites e logo fora deles, inclusive valor inválido preservando o último válido | unitário `test_claude_collector.py` |
| CA12 | Cada linha de "Resultado da coleta" e o mapeamento das métricas; todo resultado é construído sem `SnapshotContractError` e aceito por `merge_snapshot` | unitário `test_claude_collector.py` |
| CA13 | `capture.json` não contém `session_id`, `cwd`, caminho da conversa nem outro campo do stdin (testado com segredos sintéticos); diretórios ficam `0o700` e arquivos `0o600`, mesmo com `umask` aberta; arquivo corrompido é regravado | unitário `tests/test_claude_state.py` |
| CA14 | Capturas simultâneas de processos diferentes, cada uma obtendo a trava dentro do prazo, não perdem a janela uma da outra nem deixam JSON parcial | integração `test_claude_state.py` |
| CA15 | Os testes usam `HOME`, `CLAUDE_CONFIG_DIR` e `XDG_STATE_HOME` temporários; `make lint` e `make test` passam, a fronteira de camadas é respeitada e não há dependência de runtime | comandos + leitura de `pyproject.toml` |
| CA16 | Numa sessão real do Claude Code: a statusline anterior continua igual; depois de uma resposta, `capture.json` tem as janelas; com a sessão parada o horário não avança; outra resposta o avança | depois do merge — depende de uma sessão interativa do usuário e de ele decidir instalar nas configurações reais |

## Fora de escopo
- Mais de um perfil do Claude Code ao mesmo tempo.
- Snapshot compartilhado, histórico, retenção e a trava de coleta (#9).
- Exibir o resultado, `--json` e snippets (#10 a #12).
- Desabilitar o harness (sem issue; ver riscos da SPEC-4).
- `spend_limit` de gateway, tokens, custos e qualquer fallback por OAuth.
- Alterar o Resource Monitor ou a statusline da Fábrica.

## Desenho técnico
**Arquivos e módulos:**
- `src/metreo/collectors/claude_code.py` (novo): formato esperado, avaliação do stdin, regras de captura e montagem do `CollectionResult`. Funções puras.
- `src/metreo/collectors/claude_settings.py` (novo): formato do comando e transformação do `settings.json`. Funções puras.
- `src/metreo/storage/files.py` (novo): diretório de estado, escrita atômica e trava curta com `fcntl.flock` e prazo; a #9 reutiliza.
- `src/metreo/interfaces/cli/claude.py` (novo): disco, orquestração e repasse do stdin.
- `src/metreo/interfaces/cli/main.py`: subcomandos `claude install|uninstall|statusline`.
- `src/metreo/core/staleness.py`: atualizar o comentário (180 s validado para o Claude Code).
- `README.md`: instalar, desinstalar, o limite de um perfil e como restaurar o comando à mão.
- `tests/test_claude_{collector,install,statusline,state}.py` (novos).

**Dados:** o diretório de estado é `$XDG_STATE_HOME/metreo/` (sem a variável, ou se for caminho relativo, `~/.local/state/metreo/`). Em `claude_code/`: `capture.json` e `install.json`, ambos com `version: 1`, e os arquivos de trava.

**Interfaces:**
- `apply_capture(state?, raw_stdin, now) -> state?` (ausente = nada muda).
- `build_result(state?, harness_present, now, generation) -> CollectionResult`; leitura impossível ou corrompida é informada por quem lê.
- `render_command(python, config_dir, state_dir, previous?) -> str` e `parse_command(command)`: devolvem o texto e os campos reconhecidos.
- `plan_install(settings?, python, config_dir, state_dir)` e `plan_uninstall(settings?)`: devolvem o novo conteúdo ou a recusa.

**Decisões:**
- Encadear o comando anterior, trocando só `command` (recomendação da triagem). Alternativa descartada: substituir a statusline.
- Deixar o comando anterior dentro do próprio `statusLine.command`, ligado ao METREO por um pipe. Assim nenhum arquivo do METREO o recebe (ADR 0002 intacto, sem detectar credenciais), os argumentos do processo do METREO não o contêm e desfazer é devolver o mesmo texto. O shell iniciado pelo Claude Code continua recebendo o comando inteiro nos argumentos, como já recebia. Alternativas descartadas: copiá-lo para `install.json` (viola o ADR 0002); guardá-lo numa chave extra do `settings.json` (o Claude Code pode rejeitar ou apagar chaves desconhecidas, não verificado); gravá-lo num script (nova cópia em disco).
- Um perfil por vez, a pedido do usuário. Alternativa descartada: registro e captura por perfil.
- `-I` em vez de `-P`, para `PYTHONPATH`, diretório atual e pacotes do usuário não substituírem o METREO. Alternativa descartada: `-P`.
- Só uma resposta nova numa sessão já conhecida renova o horário. Alternativas descartadas: aceitar a primeira leitura de uma sessão (mostraria valor parado como atual) e usar o horário de toda execução.
- Instalar só nas configurações de usuário (recomendação da triagem), respeitando `CLAUDE_CONFIG_DIR`. Alternativa descartada: instalar por projeto.
- Gravar só o arquivo de entrada do Claude Code; o snapshot fica na #9 (recomendação da triagem). Alternativa descartada: esperar a #9.
- Só `five_hour` e `seven_day`, `complete_listing` falso (recomendação da triagem). Alternativa descartada: incluir `spend_limit`.
- Janelas `fixed`, porque cada uma renova num `resets_at` único (recomendação da triagem). A documentação usa "rolling" para a de 5 horas sem descrever renovação parcial. Alternativa descartada: `rolling`, que deixaria a série sem ciclo.
- Manter 180 s e não mexer no `refreshInterval` (recomendação da triagem). Alternativa descartada: aumentar o prazo.
- Testes só em ambiente temporário (recomendação da triagem). Alternativa descartada: instalar durante a implementação.
- Regras puras em `collectors`, disco em `storage` e união na CLI, porque o ADR 0001 impede `collectors` de importar `storage`.

**Fontes da documentação:**
- Claude Code (instalado: 2.1.337) — Context7 `/websites/code_claude` (páginas `statusline`, `settings-reference`, `env-vars`, `hooks`); versão não confirmada. A página `statusline` diz que `command` roda num shell; `sh -c` no Linux é afirmado na de `hooks`, não na de `statusline`.
- Formato do pipe: testado em `/bin/sh` (dash) e `bash` nesta máquina em 2026-12-07.
- Python 3.14, só biblioteca padrão (`fcntl`, `os`, `tempfile`) — não verificada.

**ADR:** nenhum. Segue os ADRs 0001 a 0003; a proibição de segredos do ADR 0002 é mantida sem exceção.

## Testes
`pytest` com relógio por parâmetro nas funções puras e diretórios temporários nos testes de disco e de subprocesso; nenhum toca nas configurações reais. Comandos: `make lint`, `make test`.

## Passos de produção
nenhum

## Riscos e dúvidas
- Um comando de várias linhas numa sessão real do Claude Code e o cancelamento de um pipe em andamento não foram verificados (CA16).
- Se o Python, o ambiente virtual ou o pacote sumirem (inclusive uma instalação editável numa branch sem o subcomando, ou numa worktree removida), a statusline anterior continua, mas a captura para sem aviso; o dado aparece como `stale`.
- Remover o METREO sem `uninstall` deixa o trecho dele no comando, inofensivo e removível à mão.
- Instalação com `pip install --user` não é suportada, por causa do `-I`.
- Uma `statusLine` de projeto ou `allowManagedHooksOnly` impedem a captura sem aviso.
- Quem ler o estado com outro `XDG_STATE_HOME` não encontra a captura.
- A primeira leitura de uma sessão não conta; se a execução inicial dela se perder, o dado chega só na resposta seguinte.
- Se uma resposta aumentar `total_api_duration_ms` sem atualizar `rate_limits`, o valor antigo ganha horário novo.
- Se `rate_limits` mudar de nome, não há como distinguir de "ainda sem leitura": a coleta fica `waiting` ou `stale`.
- Se a janela de 5 horas tiver renovação parcial na prática, tratá-la como `fixed` afetará o ICS (#13).
- Consumo feito fora desta máquina só aparece na próxima resposta de uma sessão local.

## Histórico
- 2026-12-07: criação.
- 2026-12-07: ajuste após revisão independente. O comando anterior deixa de ser copiado e passa a ficar no próprio `settings.json`, encadeado por pipe; um perfil por vez; reconhecimento exato do comando; regras de leitura nova, ciclos, valores inválidos, drift, travas, arquivos corrompidos e operações interrompidas; CAs renumerados.

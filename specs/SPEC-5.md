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
| `metreo claude statusline --config-dir <dir> --state-dir <dir>` | Claude Code | lê uma cópia do stdin e captura |

`install` e `uninstall` saem com 0 quando fazem ou quando não há o que fazer, e com 1 quando recusam. Toda recusa explica o motivo em stderr e não altera arquivo nenhum. Nenhuma mensagem reproduz o comando anterior nem outro valor do `settings.json`. Os dois rodam sob as travas descritas em "Travas".

O diretório de configuração é `$CLAUDE_CONFIG_DIR`; sem a variável (ou vazia), `~/.claude`. O caminho é sempre tornado absoluto e resolvido (`os.path.realpath`) antes de ir para o comando ou o registro e antes de qualquer comparação; um valor relativo parte do diretório atual. O arquivo é o `settings.json` dele. Configurações de projeto e gerenciadas não são lidas nem alteradas.

### Formato do comando instalado
O comando anterior **não é copiado para nenhum arquivo do METREO**: ele continua dentro do próprio `statusLine.command`. **O METREO fica fora do caminho da entrada:** o `tee` do sistema entrega o stdin ao comando anterior e manda uma cópia ao METREO.

Com comando anterior (`<ANTERIOR>` byte a byte, sem escape):

```sh
{ { /usr/bin/tee -p /dev/fd/3 || cat; } 3>&1 >&4 4>&- | /usr/bin/timeout -s KILL 1 <METREO> >/dev/null 2>&1 4>&-; } 4>&1 2>/dev/null | (
:
<ANTERIOR>
)
```

Sem comando anterior:

```sh
{ /usr/bin/timeout -s KILL 1 <METREO> >/dev/null 2>&1; } 2>/dev/null || :
```

`<METREO>` é `'<python>' -I -m metreo claude statusline --config-dir '<config>' --state-dir '<estado>'`.

**Garantia da entrada:** o comando anterior recebe exatamente os bytes que o Claude Code enviou, mesmo quando o METREO:
- não existe, não importa ou sai sem ler;
- lê só uma parte e morre, ou é morto por sinal;
- trava, lendo ou não, até o `timeout` matá-lo.

`tee -p` continua copiando quando um dos destinos fecha. Se o `tee` não puder rodar, o `cat` entrega a entrada.

**Exceções à garantia:**
- o próprio shell ou o `tee` é encerrado pelo sistema ou pelo Claude Code no meio da entrada;
- no `bash`, um processo em segundo plano do comando anterior que não redirecione o próprio stdin passa a disputar a entrada com o primeiro plano (no `dash` não ocorre). Isso independe do METREO.

**Tempo:** o comando anterior só vê o fim da entrada quando o METREO termina. O limite rígido é de 1 s (`SIGKILL`), e só a captura daquela execução se perde. A captura recebe a entrada inteira quando o comando anterior a lê, termina sem ler ou quando ela cabe no buffer do pipe. Com o anterior vivo, sem ler uma entrada maior que o buffer, o `tee` bloqueia e o METREO é cortado em 1 s.

- O shell que o Claude Code já usa executa o comando anterior, com o mesmo ambiente, e ele define a saída e o código de saída.
- `<python>` é `sys.executable`, sem resolver links. `<estado>` é o diretório de estado do METREO resolvido na instalação, para o ambiente do Claude Code não mudar o destino. Os três caminhos vão sempre entre aspas simples, com cada apóstrofo escrito como `'\''`.
- **Comando anterior válido:** não é vazio nem só espaços, não contém `metreo claude statusline`, é codificável em UTF-8 sem NUL e é um comando completo sozinho, aprovado por `/bin/sh -n`. O texto vai a esse processo **só por stdin**, nunca por argumento ou arquivo, e a saída e os erros dele são descartados. Se `/bin/sh -n` não puder rodar, o comando não é válido.
- **Reconhecimento:** é do METREO só o comando que, depois de extraídos os caminhos e o `<ANTERIOR>`, é reproduzido byte a byte por um dos dois formatos e, no formato com anterior, tem um `<ANTERIOR>` válido. Um comando que contenha `metreo claude statusline` e não seja reconhecido é **estranho**: `install` e `uninstall` recusam.
- Editar o `<ANTERIOR>` dentro dos parênteses mantém o reconhecimento enquanto ele continuar válido, e `uninstall` devolve a versão editada. Um estágio acrescentado depois dos parênteses, como `| (cat)`, torna o comando estranho.
- O METREO nunca localiza nem executa o comando anterior; por isso reinstalar não cria recursão.

### Um perfil por vez
Nesta etapa, só um diretório de configuração pode ter a captura instalada.
- `install.json` guarda só a versão e o diretório de configuração instalado.
- **Primeira verificação do `install`,** antes de qualquer linha da tabela "Instalação" que altere arquivo: o registro do diretório de estado de destino. Se ele aponta para outro perfil, `install` recusa quando o `settings.json` daquele perfil ainda tem comando do METREO (reconhecido ou estranho) ou não pode ser lido como JSON. Se o arquivo não existe mais ou não tem esse comando, o perfil está liberado: o registro é substituído e **o `capture.json` é apagado**. Isso vale também quando este perfil já tem o comando do METREO.
- `install.json` corrompido ou de versão desconhecida: `install` recusa e explica que ele pode ser apagado depois de confirmar que nenhum outro perfil usa o METREO.
- `statusline` só grava quando (a) o diretório de configuração do seu ambiente é o de `--config-dir` e (b) o registro existe e aponta para ele, conferido já com a trava de captura. Um `settings.json` copiado para outro perfil, ou um comando que sobrou depois de `uninstall`, não grava nada.
- `capture.json` guarda o diretório de configuração de origem. Se divergir do registro, é tratado como vazio.
- `install` e `uninstall` só apagam o registro e a captura de um diretório de estado quando aquele registro aponta para o perfil em que rodam. A única exceção é a substituição de um perfil liberado, descrita acima.
- O limite vale por diretório de estado: instalações com `XDG_STATE_HOME` diferentes não se enxergam, mas também não misturam dados.

### Instalação
| Situação | Resultado |
|---|---|
| diretório de configuração inexistente | recusa |
| registro de destino ocupado por outro perfil, corrompido ou de versão desconhecida | recusa (ver "Um perfil por vez") |
| `settings.json` inexistente | cria só com `statusLine` |
| JSON inválido ou raiz que não é objeto | recusa |
| `statusLine` que não é `{"type": "command", "command": <texto não vazio>}`, com ou sem outros campos | recusa |
| sem `statusLine` | adiciona `type` e `command` (formato sem anterior) |
| com `statusLine` de outro comando | troca **só** `command` (formato com anterior) |
| comando anterior inválido, ou que contém `<<` ou termina em número ímpar de `\` | recusa: não dá para envolvê-lo sem mudar o sentido |
| já instalado, mesmos caminhos | nada muda no `settings.json`; grava o registro se faltar ou apontar para um perfil liberado |
| já instalado, caminhos diferentes (inclusive `--config-dir` de outro perfil, num arquivo copiado) | regrava com os caminhos novos e o mesmo `<ANTERIOR>` e grava o registro; se o diretório de estado mudou, apaga o registro e a captura do antigo **só se aquele registro apontar para este perfil** |
| comando estranho | recusa |
| caminho do Python, da configuração ou do estado com caractere de controle ou não codificável em UTF-8 | recusa |
| `<python> -I -m metreo --version`, `/usr/bin/tee -p` ou `/usr/bin/timeout` falham | recusa |
| arquivo mudou entre a leitura e a troca | recusa |
| `disableAllHooks` verdadeiro | instala e avisa que a statusline não vai rodar |

### Desinstalação
A desinstalação depende só do `settings.json`.

| Situação | Resultado |
|---|---|
| `settings.json` inexistente, sem `statusLine` ou com comando sem relação com o METREO | não altera o `settings.json`, sai 0 |
| JSON inválido ou raiz que não é objeto | recusa |
| comando reconhecido com anterior | `command` volta a ser o `<ANTERIOR>`; os outros campos ficam como estão hoje |
| comando reconhecido sem anterior | remove a chave `statusLine` inteira, inclusive campos acrescentados depois, como `padding` ou `refreshInterval` |
| comando estranho | recusa e avisa que o comando anterior continua legível no próprio arquivo |
| arquivo mudou entre a leitura e a troca | recusa |

Quando sai com 0, apaga o registro e o `capture.json` se o registro aponta para este perfil, inclusive como sobra de uma desinstalação interrompida. Se havia registro e o comando atual não é do METREO, avisa em stderr que ele pode estar encadeado em outro lugar (um wrapper, por exemplo); sem o registro, esse resto não grava mais nada. Registro ilegível é mantido, com aviso. O diretório de estado usado é o do comando instalado; sem comando, o do ambiente atual.

Se o `--config-dir` do comando removido não é o perfil atual (arquivo copiado ou compartilhado por link), o comando é removido, o registro e a captura do outro perfil ficam, e um aviso em stderr diz que ele pode ter perdido a captura e que `uninstall` nele limpa as sobras. O aviso não reproduz caminhos do comando.

A frase final em stdout depende de ter havido mudança:

- comando removido ou registro deste perfil apagado: `Captura da statusline do Claude Code desinstalada.`
- nem o `settings.json` alterado nem o registro apagado (inclusive diretório de configuração ausente, statusline alheia, registro de outro perfil ou registro ilegível): `Não havia captura da statusline do Claude Code para desinstalar neste perfil.`

As duas saem com 0.

### Erros de sistema

Em `install` e `uninstall`, um erro de sistema sai com 1, sem nada em stdout e com uma única linha em stderr, sem nome de exceção, texto do sistema, caminho nem conteúdo do `settings.json`:

| Caso | stderr |
|---|---|
| sem permissão | `metreo: sem permissão para acessar a configuração do Claude Code ou o estado do METREO; confira as permissões e tente de novo` |
| arquivo ou diretório inexistente (ex.: `settings.json` como link para um diretório inexistente) | `metreo: um arquivo ou diretório necessário não existe; confira se o settings.json é um link simbólico quebrado` |
| diretório no lugar de um arquivo | `metreo: há um diretório no lugar do settings.json ou de um arquivo de estado do METREO; corrija-o e tente de novo` |
| outro erro de sistema (ex.: link em ciclo, disco cheio) | `metreo: erro do sistema de arquivos; confira o espaço em disco e o acesso à configuração do Claude Code e ao estado do METREO` |
| erro que não é do sistema | `metreo: erro interno do METREO` |

### Travas
`install` e `uninstall` obtêm todas as travas **antes de qualquer escrita**, com um prazo total de 5 s; sem todas, recusam sem alterar nada. A ordem é:
1. o próprio diretório de configuração (`flock` no diretório, sem criar arquivo), para execuções com `XDG_STATE_HOME` diferentes se excluírem;
2. a trava de instalação de cada diretório de estado envolvido (o de destino e o do comando instalado, em ordem de caminho);
3. a trava de captura de cada um, na mesma ordem.

O `settings.json` e os registros são lidos de novo já com as travas; se o diretório de estado do comando mudou nesse intervalo, recusam. As travas ficam até o fim, e os arquivos de trava nunca são apagados. Sem diretório de configuração, `uninstall` não tem o que fazer no arquivo e usa só as travas de estado.

### Escrita do `settings.json`
- Atômica: arquivo temporário `0o600` com prefixo `.metreo-tmp-` no mesmo diretório do destino, com `fsync` antes de ser renomeado (ADR 0002). Falha apaga o temporário.
- Com link simbólico, o temporário fica no diretório do **destino real** (que pode ser um repositório de dotfiles). Uma sobra de processo morto pode conter o `env`; `install` e `uninstall` removem as sobras com o prefixo nesse diretório.
- Mantém as permissões do arquivo (novo: `0o600`). Se for link simbólico, grava no destino sem trocar o link.
- Os dados são preservados; a formatação passa a ser JSON com 2 espaços, sem escapar acentos e com quebra de linha final. Um arquivo criado pelo `install` fica como `{}` depois do `uninstall`.
- Nenhuma cópia do `settings.json` é guardada.
- A ordem no `install` é: conferir que o arquivo não mudou, gravar o registro, renomear e só então apagar o estado antigo. No `uninstall`: renomear e depois apagar o registro e a captura. Um registro sem comando correspondente não grava nada.

### Execução da statusline
`metreo claude statusline` anota o horário em que começou, lê o stdin até o fim, tenta capturar e sai com 0. Não escreve nada em stdout. Qualquer falha é engolida. A espera pela trava de captura é de no máximo 200 ms; passado o prazo, aquela captura é descartada. A gravação usa temporário e `fsync`; sobras de uma execução morta pelo limite são removidas na captura seguinte, já com a trava.

### Captura
`capture.json` guarda:
- por janela: `used_percentage`, `resets_at`, horário da captura e se a última leitura foi inválida;
- os achados de drift e o motivo de falha;
- por sessão: SHA-256 do `session_id`, horário de início da execução registrada, último `cost.total_api_duration_ms` e os últimos valores das janelas enviados por ela;
- o diretório de configuração de origem.

Nenhum outro campo do stdin é guardado. `capture.json` corrompido ou de versão desconhecida é tratado como vazio e regravado.

**Avaliação do stdin, nesta ordem** (vale a primeira linha que se aplica):

| Stdin | Efeito |
|---|---|
| vazio (por exemplo, quando o `cat` substitui o `tee`) | nada muda |
| não é JSON, ou a raiz não é objeto | registra a falha `invalid_response` |
| execução iniciada antes da já registrada para a mesma sessão (chegou atrasada) | nada muda |
| sem a chave `rate_limits`, ou `rate_limits` objeto vazio depois de retirar `spend_limit` | só atualiza o registro da sessão; sem `session_id` e duração válidos, nada muda |
| quebra de formato | registra a falha `schema_drift` com os achados |
| `rate_limits` com chaves, mas sem `five_hour` nem `seven_day` | registra a falha `schema_drift` com o achado de campos desconhecidos |
| leitura que não é nova | só atualiza o registro da sessão |
| leitura nova | aplica as janelas, troca os avisos de drift e limpa a falha, mesmo que todas as janelas sejam ignoradas |

Uma falha registrada só é limpa por uma leitura nova.

**Formato verificado.** `check_shape` recebe uma projeção do stdin com apenas `rate_limits` (já sem `spend_limit`), `session_id` e `cost.total_api_duration_ms`, de modo que os caminhos dos achados começam por esses nomes e os demais campos não viram aviso. `session_id` (texto) e `cost.total_api_duration_ms` (número) são obrigatórios; `five_hour` e `seven_day` são opcionais, cada um com `used_percentage` (número, obrigatório) e `resets_at` (inteiro ou número, opcional).

**Leitura nova.** O Claude Code reexecuta a statusline sem resposta da API, e uma sessão parada reenvia valores antigos.
- A leitura é nova só quando a sessão **já é conhecida** e (a) `total_api_duration_ms` aumentou, ou (b) ele é igual e alguma janela que ela já tinha enviado mudou de `used_percentage` ou `resets_at`. Campo ou janela que deixou de vir não conta como mudança.
- A primeira vez que uma sessão é vista só registra a base, com ou sem `rate_limits`. Isso vale também logo depois de instalar.
- Duração menor, numa execução mais recente, só substitui a base, mesmo com valores diferentes. Início igual ao registrado é avaliado normalmente.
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
| registro ou captura ilegível por permissão ou erro de E/S | `failed`, `internal_error` |
| registro corrompido ou de versão desconhecida | `failed`, `invalid_response` |
| sem registro, sem arquivo de captura ou captura de outro perfil | `waiting` |
| captura corrompida ou de versão desconhecida | `failed`, `invalid_response` |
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
| CA2 | Cada linha da tabela "Desinstalação" produz o resultado descrito; instalar e desinstalar devolve o mesmo conteúdo JSON e o mesmo `command` byte a byte; um `refreshInterval` alterado no meio é mantido; sem anterior, campos acrescentados depois saem junto com a chave; uma segunda desinstalação limpa as sobras de uma interrompida; comando trocado por fora gera o aviso; num arquivo copiado ou compartilhado por link, o outro perfil mantém o registro e há aviso sem caminhos | unitário `test_claude_install.py` |
| CA3 | Reconhecimento: comandos com aspas, espaços, várias linhas, comentário no fim e só comentário fazem a ida e volta; `2>/dev/null` acrescentado, `algo \|` na frente, um estágio `\| (cat)` depois, `<ANTERIOR>` vazio, com outra chamada do METREO ou com sintaxe incompleta e o comando do METREO dentro de outro são estranhos, e `uninstall` não altera o arquivo; `install` recusa anterior com erro de sintaxe numa linha posterior; um `<ANTERIOR>` editado e válido continua reconhecido; instalar duas vezes não aninha | unitário `test_claude_install.py` |
| CA4 | Um perfil por vez: cada regra de "Um perfil por vez", inclusive `CLAUDE_CONFIG_DIR` vazia, relativa, com `/` final e por link; `XDG_STATE_HOME` ausente, relativa e alterada numa reinstalação; troca de perfil sem `uninstall` não mostra a captura antiga; uma captura em andamento não recria o arquivo apagado; e três casos: (a) perfil copiado de um instalado, no mesmo estado, é recusado; (b) o mesmo com outro `XDG_STATE_HOME` instala sem apagar o registro do original; (c) com o registro apontando para um perfil liberado, `install` num perfil que já tem o comando substitui o registro e ele volta a capturar | unitário `test_claude_install.py` |
| CA5 | Permissões, link simbólico, formatação, `fsync` e escrita atômica seguem as regras; falha injetada antes da troca deixa o original intacto e sem temporário; sobra com o prefixo é removida; cada trava ocupada por mais de 5 s causa recusa sem nenhuma escrita; dois `install` com `XDG_STATE_HOME` diferentes no mesmo perfil se excluem; os arquivos de trava permanecem | unitário `test_claude_install.py` |
| CA6 | Com um segredo sintético no comando anterior e em `env`, ele não aparece em nenhum arquivo sob o estado do METREO, nas saídas de `install` e `uninstall` (sucesso, recusas e erros), nos argumentos do processo do METREO nem nos de qualquer subprocesso que ele inicie | unitário e subprocesso `test_claude_install.py` |
| CA7 | O comando instalado, executado por `/bin/sh -c`, entrega ao anterior os mesmos bytes (inclusive NUL, não UTF-8, quebras finais e 1 MB) e `COLUMNS`, e devolve a saída e o código dele, inclusive: anterior que não lê, `yes \| head -n1` sem erro, caminho do Python com espaço e apóstrofo, e um diretório atual com um pacote `metreo/` falso; só a saída do anterior chega a stdout e stderr | subprocesso `tests/test_claude_statusline.py` |
| CA8 | Entrada íntegra em falhas: Python inexistente, pacote não importável, saída sem ler, leitura parcial seguida de morte, morte por `SIGKILL`, `tee` inexistente ou sem `-p` (o teste troca o caminho no comando gerado), stdin vazio (não altera a captura), stdin que não é JSON, estado sem permissão de escrita e outro diretório de configuração; o anterior recebe todos os bytes. Sem anterior, saída vazia e código 0 | subprocesso `test_claude_statusline.py` |
| CA9 | Entrada íntegra em timeouts: com o METREO travado sem ler e depois de ler, com stdin pequeno e de 1 MB, o anterior recebe todos os bytes e o comando termina em menos de 3 s (limite de 1 s mais folga para o CI); com a trava ocupada além de 200 ms, a captura é descartada e a entrada chega inteira | subprocesso `test_claude_statusline.py` |
| CA10 | Cada linha de "Avaliação do stdin" e a ordem entre elas, inclusive `rate_limits` `null` e `[]`, chave renomeada, `spend_limit` com `null` sem afetar as janelas, os caminhos dos achados, execução atrasada e a linha sem `rate_limits` sem `session_id` | unitário `tests/test_claude_collector.py` |
| CA11 | Cada regra de "Leitura nova", inclusive primeira vez depois de instalar, duração maior, igual e menor, valores alterados com a mesma duração e a 33ª sessão | unitário `test_claude_collector.py` |
| CA12 | Cada passo de "Aplicação de cada janela", nos limites e logo fora deles, inclusive valor inválido preservando o último válido | unitário `test_claude_collector.py` |
| CA13 | Cada linha de "Resultado da coleta" e o mapeamento das métricas; todo resultado é construído sem `SnapshotContractError` e aceito por `merge_snapshot` | unitário `test_claude_collector.py` |
| CA14 | `capture.json` não contém `session_id`, `cwd`, caminho da conversa nem outro campo do stdin (testado com segredos sintéticos); diretórios ficam `0o700` e arquivos `0o600`, mesmo com `umask` aberta; arquivo corrompido é regravado | unitário `tests/test_claude_state.py` |
| CA15 | Capturas simultâneas de processos diferentes, cada uma obtendo a trava dentro do prazo, não perdem a janela uma da outra nem deixam JSON parcial | integração `test_claude_state.py` |
| CA16 | Os testes usam `HOME`, `CLAUDE_CONFIG_DIR` e `XDG_STATE_HOME` temporários; `make lint` e `make test` passam, a fronteira de camadas é respeitada e não há dependência de runtime | comandos + leitura de `pyproject.toml` |
| CA17 | Numa sessão real do Claude Code: a statusline anterior continua igual, inclusive quando atualizações seguidas cancelam execuções em andamento, sem deixar processos presos; depois de uma resposta, `capture.json` tem as janelas; com a sessão parada o horário não avança; outra resposta o avança | depois do merge — depende de uma sessão interativa do usuário e de ele decidir instalar nas configurações reais |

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
- `src/metreo/interfaces/cli/claude.py` (novo): disco, orquestração e leitura da cópia do stdin.
- `src/metreo/interfaces/cli/main.py`: subcomandos `claude install|uninstall|statusline`.
- `src/metreo/core/staleness.py`: atualizar o comentário (180 s validado para o Claude Code).
- `README.md`: instalar, desinstalar, o limite de um perfil, o que a desinstalação remove, os comandos anteriores não suportados e como restaurar o comando à mão.
- `tests/test_claude_{collector,install,statusline,state}.py` (novos).

**Dados:** o diretório de estado é `$XDG_STATE_HOME/metreo/` (sem a variável, ou se for caminho relativo, `~/.local/state/metreo/`). Em `claude_code/`: `capture.json` e `install.json`, ambos com `version: 1`, e os arquivos de trava.

**Interfaces:**
- `apply_capture(state?, raw_stdin, config_dir, started_at, now) -> state?` (ausente = nada muda).
- `build_result(state?, harness_present, now, generation) -> CollectionResult`; leitura impossível ou corrompida é informada por quem lê.
- `render_command(python, config_dir, state_dir, previous?) -> str` e `parse_command(command)`: devolvem o texto e os campos reconhecidos.
- `plan_install(settings?, python, config_dir, state_dir, is_complete_command)` e `plan_uninstall(settings?, is_complete_command)`: devolvem o novo conteúdo ou a recusa. `is_complete_command` é fornecida pela CLI, que roda `/bin/sh -n`; os módulos de `collectors` continuam sem subprocesso.

**Decisões:**
- Encadear o comando anterior, trocando só `command` (recomendação da triagem). Alternativa descartada: substituir a statusline.
- Deixar o comando anterior dentro do próprio `statusLine.command`. Assim nenhum arquivo do METREO o recebe (ADR 0002 intacto, sem detectar credenciais), os argumentos do processo do METREO não o contêm e desfazer é devolver o mesmo texto. O shell iniciado pelo Claude Code continua recebendo o comando inteiro nos argumentos, como já recebia. Alternativas descartadas: copiá-lo para `install.json` (viola o ADR 0002); guardá-lo numa chave extra do `settings.json` (o Claude Code pode rejeitar ou apagar chaves desconhecidas, não verificado); gravá-lo num script (nova cópia em disco).
- O `tee` do sistema leva a entrada ao comando anterior, e o METREO só recebe uma cópia, para nenhuma falha dele afetar a entrada. Alternativa descartada: o METREO repassar o stdin com `|| cat`, que perde a entrada se ele travar ou morrer depois de ler.
- O comando anterior espera a captura, com limite rígido de 1 s. Alternativa descartada: capturar num processo em segundo plano, que acrescenta processos soltos e testes dependentes de espera.
- Um perfil por vez, a pedido do usuário. Alternativa descartada: registro e captura por perfil.
- Conferir o `<ANTERIOR>` com `/bin/sh -n` por stdin, na instalação e no reconhecimento. Alternativa descartada: analisar a sintaxe no próprio METREO.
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
- Formato do pipe: testado em `/bin/sh` (dash) e `bash`, com `tee` e `timeout` do uutils coreutils 0.10.0, nesta máquina em 2026-12-07, com um substituto no lugar do METREO. A revisão independente repetiu os testes também com o GNU coreutils 9.7 desta máquina; a versão do CI não foi testada, e CA7 a CA9 a cobrem. `sh -n` por stdin e `flock` em diretório foram testados com o `dash` desta máquina.
- Python 3.14, só biblioteca padrão (`fcntl`, `os`, `tempfile`) — não verificada.

**ADR:** nenhum. Segue os ADRs 0001 a 0003; a proibição de segredos do ADR 0002 é mantida sem exceção.

## Testes
`pytest` com relógio por parâmetro nas funções puras e diretórios temporários nos testes de disco e de subprocesso; nenhum toca nas configurações reais. Comandos: `make lint`, `make test`.

## Passos de produção
nenhum

## Riscos e dúvidas
- Um comando de várias linhas numa sessão real do Claude Code e o cancelamento não foram verificados (CA17). O comando anterior passa a rodar num subshell: não se sabe se o Claude Code encerra o grupo de processos ou só o shell; no segundo caso, um comando anterior demorado continuaria até terminar.
- Cada execução da statusline passa a esperar o METREO: normalmente o tempo de iniciar o Python e gravar, no máximo 1 s. Numa máquina muito lenta, o limite descartaria todas as capturas, sem aviso.
- As exceções à garantia da entrada estão em "Formato do comando instalado". Não se sabe qual shell o Claude Code usa; a do processo em segundo plano só vale se for `bash`.
- Envolver em parênteses muda dois comportamentos que `sh -n` não detecta: no `dash`, um `alias` definido no próprio comando anterior deixa de valer; no `bash`, `shopt -s extglob` seguido de um padrão extglob vira erro de sintaxe.
- Sintaxe exclusiva do `bash` que o `dash` não aceita, como `<(...)`, é recusada na instalação.
- Um cancelamento no meio da entrada pode deixar o METREO com uma cópia truncada, registrada como `invalid_response` até a próxima leitura nova.
- Uma janela inválida sai sem valor: se não houve coleta entre a última leitura válida e a inválida, o valor fica só no `capture.json`, porque o contrato da #4 não aceita métrica `unavailable` com valor.
- Se o Python, o ambiente virtual ou o pacote sumirem (inclusive uma instalação editável numa branch sem o subcomando, ou numa worktree removida), a statusline anterior continua, mas a captura para sem aviso; o dado aparece como `stale`. Sem `/usr/bin/timeout`, o mesmo acontece.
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
- 2026-12-07: ajuste após a segunda revisão independente. O `tee` passa a entregar a entrada ao comando anterior, com limite de 1 s para o METREO; captura vinculada ao perfil; comparação de caminhos, execução atrasada, aviso na desinstalação, `fsync`, temporários e riscos; novo CA9 (timeouts) e CA9 a CA16 renumerados para CA10 a CA17.
- 2026-12-07: ajuste após a terceira revisão independente (encadeamento e perfil). Comando anterior conferido por `sh -n`; ordem das verificações de perfil e remoção só do próprio registro; ordem e prazo das travas; stdin vazio; avisos, exceções à garantia e riscos. O desenho com `tee` não muda.
- 2026-12-07: homologação parcial do CA17 depois do merge (#21), numa sessão real do Claude Code 2.1.339 com o comando instalado em `~/.claude`. **Aprovado:** comando reconhecido pelo `parse_command`, com o anterior preservado; saída, stderr e código do anterior idênticos com e sem o METREO, com entrada sintética; nenhum processo da statusline com mais de 2 s em 3,5 min de amostragem, inclusive durante atualizações seguidas; `capture.json` com `five_hour` e `seven_day` depois de uma resposta; duas execuções da sessão parada (`refreshInterval: 60`) sem avançar o horário; a resposta seguinte o avançou. **Pendente:** confirmação visual da statusline real pelo usuário; observação direta de um cancelamento (só a ausência de processos presos foi vista). **Achado:** o resumo de ausência (`away_summary`) que o Claude Code gera sozinho aumenta `total_api_duration_ms` e avança o horário sem resposta ao usuário; não se sabe se essa chamada atualiza `rate_limits`. Registrado na #13.
- 2026-12-21: mudança (alterar, #41) — as frases finais do `uninstall` e as mensagens dos erros de sistema. CAs: incluídos nenhum; removidos nenhum; alterados nenhum.
- 2026-12-22: CA17 homologado com ressalva, por decisão do usuário. **Confirmado:** a statusline real aparece normalmente e igual em sessões interativas do Claude Code; um pedido interrompido com `Esc` não mudou a linha nem deixou processo do METREO preso. **Ressalva aceita:** o cancelamento direto de uma execução da statusline por atualizações seguidas não foi observado; a evidência é a ausência de processos presos, nesse teste e na amostragem de 2026-12-07. No perfil real, o comando anterior encadeado passou a ser `metreo status --statusline || :`, no lugar do usado em 2026-12-07.

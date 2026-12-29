# METREO

**AI Resource Intelligence**

Produto independente, *local-first* e focado em Linux (Ubuntu/GNOME) voltado ao monitoramento, mensuração e inteligência de consumo de recursos de inteligência artificial.

Desenvolvido utilizando a metodologia Fábrica Next (sem exigir sua instalação ou execução para funcionar).

## Estado do projeto

Fundação do marco M1 em construção (Python 3.14 + `uv`, fronteira lógica entre camadas verificada em testes, `Makefile` e CI).

- Especificação do produto: [docs/prd.md](docs/prd.md)
- Decisões de arquitetura:
  - [ADR 0001 — Stack Python 3.14, uv e fronteira de 4 camadas](docs/adr/0001-stack-python-ubuntu-gnome.md)
  - [ADR 0002 — Coordenação de estado compartilhado em disco local](docs/adr/0002-coordenacao-estado-compartilhado-local.md)
  - [ADR 0003 — Contrato de snapshot versionado](docs/adr/0003-contrato-de-snapshot.md)
  - [ADR 0004 — Persistência de histórico e deduplicação](docs/adr/0004-persistencia-historico-alertas.md) (status "proposto")
  - [ADR 0005 — Estado do motor de alertas](docs/adr/0005-estado-do-motor-de-alertas.md) (status "proposto")
  - [ADR 0006 — Avaliação e configuração dos alertas](docs/adr/0006-avaliacao-e-configuracao-dos-alertas.md) (status "proposto")
  - [ADR 0007 — Indicador no painel do GNOME](docs/adr/0007-indicador-gnome.md) (status "proposto")
  - [ADR 0008 — Notificações do desktop](docs/adr/0008-notificacoes-do-desktop.md) (status "proposto")
  - [ADR 0010 — Distribuição por pacote .deb](docs/adr/0010-empacotamento-deb.md) (status "proposto")

## Instalação

O METREO é instalado no Ubuntu 26.04 por um pacote `.deb` gerado do repositório ([ADR 0010](docs/adr/0010-empacotamento-deb.md)). O pacote põe o comando `metreo` em `/usr/bin` e leva as próprias dependências em `/usr/lib/metreo`; para usar, não é preciso clone nem `uv`. Não há release publicada nem repositório APT.

### Gerar o pacote

Num clone do repositório, com `git`, `make`, [`uv`](https://docs.astral.sh/uv/), `dpkg-deb`, um Python 3.14 e acesso ao PyPI:

```bash
make deb                 # a partir do commit atual (HEAD)
make deb REF=<commit>    # a partir de outro commit
```

O arquivo sai em `dist/metreo_<versão>_all.deb`, e o comando imprime o caminho. A versão junta a do projeto, a data do commit (UTC) e os 12 primeiros caracteres do sha, como `0.1.0+git20261228.170644.0123456789ab`. Só entra o que está no commit: mudanças não commitadas e arquivos não versionados ficam de fora.

### Instalar

```bash
sudo apt install ./dist/metreo_<versão>_all.deb
metreo --version
```

### Atualizar

Gere o pacote do commit novo e instale por cima. O estado e a captura do Claude Code continuam valendo, porque o caminho `/usr/lib/metreo` não muda. Feche a TUI e o indicador antes e abra-os de novo depois.

```bash
git pull
make deb
sudo apt install ./dist/metreo_<versão>_all.deb
```

### Reverter

Guarde o `.deb` anterior, ou gere-o de novo com `make deb REF=<commit>`, e permita o downgrade:

```bash
sudo apt install --allow-downgrades ./dist/metreo_<versão-anterior>_all.deb
```

### Remover

Antes de remover, quem instalou a captura do Claude Code roda `metreo claude uninstall`, em cada usuário que a instalou. Se quiser apagar também a chave do OpenCode Go do cofre, rode `metreo opencode-go key clear`.

```bash
metreo claude uninstall
sudo apt remove metreo    # ou: sudo apt purge metreo
```

Se a captura ficar no `settings.json`, o seu comando de statusline anterior continua funcionando e só a captura para.

**Apagar o estado:** nem o `remove` nem o `purge` tocam nos arquivos do usuário. Para apagá-los à mão, o que não tem volta:

```bash
rm -r ~/.local/state/metreo    # ou "$XDG_STATE_HOME/metreo", se a variável estiver definida
```

### Migrar do checkout

Quem usava o METREO pelo clone troca os caminhos do `.venv` pelos do pacote **antes** de apagar o `.venv`. O estado em disco e a chave no cofre são os mesmos.

1. Instale o pacote e confira, num terminal novo, que `command -v metreo` responde `/usr/bin/metreo`.
2. **Captura do Claude Code:** rode `metreo claude install`, com o mesmo `CLAUDE_CONFIG_DIR` e `XDG_STATE_HOME` de antes. Ele troca só o caminho do Python e preserva o seu comando anterior, sem `uninstall`. Sem este passo, apagar o `.venv` faz a captura parar sem aviso, embora a statusline continue.
3. **Statusline:** se o seu comando anterior chama `.venv/bin/metreo status --statusline`, rode `metreo claude uninstall`, troque o caminho por `/usr/bin/metreo` no `settings.json` e rode `metreo claude install`.
4. **tmux:** no `~/.tmux.conf`, troque o caminho `.venv/bin/metreo` por `/usr/bin/metreo` e rode `tmux source-file ~/.tmux.conf`.
5. **Autostart:** em `~/.config/autostart/metreo-indicator.desktop`, use `Exec=/usr/bin/metreo indicator`. Saia do indicador antigo antes de abrir o novo, porque só há um por sessão.

### Solução de problemas

- **`metreo` de outro lugar na frente no `PATH`** (um `.venv` ativado, `uv tool`, `pipx`): `type -a metreo` mostra todos. Desative ou remova o outro, ou chame `/usr/bin/metreo`, e rode `hash -r` no shell aberto.
- **Python fora da faixa 3.14:** o `apt` recusa a instalação por dependência não satisfeita (`python3 (>= 3.14)`, `python3 (<< 3.15)`). O pacote só serve ao Ubuntu com Python 3.14; quando o sistema mudar de versão, será preciso um pacote novo.
- **Cofre sem `secret-tool`:** se os comandos avisam `cofre de segredos indisponível`, instale-o com `sudo apt install libsecret-tools`.
- **Indicador sem os pacotes `gi`:** `sudo apt install python3-gi gir1.2-ayatanaappindicator3-0.1`.
- **Correções de segurança das dependências:** elas vão dentro do pacote e não chegam pelo `apt upgrade`; gere e instale um `.deb` novo.

## Captura do Claude Code

O METREO lê a franquia de 5 horas e de 7 dias do JSON que o Claude Code entrega à `statusLine` e, sem sessão aberta, pela [consulta de uso](#consulta-de-uso-sem-sessão). Funciona sem a Fábrica Next e preserva a statusline que você já tem. Contrato completo na [SPEC-5](specs/SPEC-5.md).

```bash
metreo claude install    # passa a entrada da statusLine pelo METREO
metreo claude uninstall  # devolve a statusLine anterior
```

Os dois alteram só o `settings.json` de `$CLAUDE_CONFIG_DIR` (sem a variável, `~/.claude`); configurações de projeto e gerenciadas ficam intocadas. O arquivo é regravado como JSON com 2 espaços. A captura fica em `$XDG_STATE_HOME/metreo/claude_code/` (sem a variável, `~/.local/state/metreo/claude_code/`): cada captura gravada em `capture.json` também atualiza o `snapshot.json` ao lado, que o [`metreo status`](#consulta-do-estado) lê. Uma falha preserva a última leitura válida, marcada como indisponível. Se o snapshot estiver corrompido ou travado, só a captura é gravada.

**Primeira leitura:** logo depois de instalar, não há valor nenhum. A primeira execução da statusline vista em cada sessão do Claude Code só registra o ponto de partida, mesmo que já traga os limites, porque eles podem ser antigos. A leitura é gravada numa execução seguinte da mesma sessão, quando há uma nova resposta da API: basta enviar mais uma mensagem e esperar a resposta. Uma sessão aberta e parada aparece como antiga depois de 180 s.

**Limites:**
- Um perfil do Claude Code por vez. Para trocar de perfil, rode `uninstall` no atual.
- `pip install --user` não é suportado, porque o comando instalado roda o Python com `-I`.
- Uma `statusLine` de projeto ou `allowManagedHooksOnly` impedem a captura sem aviso.
- Se o Python ou o pacote sumirem, a statusline anterior continua, mas a captura para.

**Comandos anteriores não suportados** (a instalação recusa, sem alterar nada): com erro de sintaxe, com sintaxe exclusiva do `bash` (como `<(...)`), com `<<` ou terminados em `\`. O comando passa a rodar entre parênteses: no `dash`, um `alias` definido nele deixa de valer; no `bash`, `shopt -s extglob` seguido de um padrão extglob vira erro.

### Consulta de uso sem sessão

```bash
metreo claude collect          # consulta o limite uma vez e grava
metreo claude collect --force  # ignora o intervalo mínimo
```

Funciona com ou sem o `install`. O METREO abre o `claude` (procurado no `PATH`, em `~/.local/bin/claude` e em `~/.claude/local/claude`), pede só o uso, sem mensagem a nenhum modelo, sem hooks, MCP nem sessão gravada, e não lê o arquivo de credenciais. A TUI e o indicador rodam essa consulta sozinhos enquanto abertos. Há no máximo uma por vez, com intervalo de 90 s depois de um sucesso e de 300 s depois de uma falha. Vale a leitura mais recente de cada janela, da consulta ou da `statusLine`. Quem usa proxy só pelas configurações do Claude Code, ou entra só por variável de ambiente, fica sem a consulta ([ADR 0011](docs/adr/0011-consulta-de-uso-do-claude-code.md)).

`metreo claude uninstall` remove só a `statusLine`: com a TUI ou o indicador abertos, a leitura volta pela consulta.

**O que a desinstalação remove:** o trecho do METREO no comando, o registro, a captura e o `snapshot.json` do Claude Code (a captura e o snapshot também são apagados na troca de perfil e de diretório de estado). Se não havia statusline antes, a chave `statusLine` sai inteira, inclusive campos que você tenha acrescentado nela.

**Restaurar à mão:** o seu comando anterior não é copiado para lugar nenhum; ele continua no próprio `statusLine.command`, entre a linha com `:` e o `)` final. Devolva esse trecho como valor de `command`. Se o comando instalado não tiver essas linhas, não havia comando anterior: apague a chave `statusLine`.

## Coleta do Codex CLI

O METREO consulta a franquia do Codex pelo próprio `codex app-server --stdio`, sem depender do `fnm` nem de uma versão fixa do Node. Contrato completo na [SPEC-6](specs/SPEC-6.md).

```bash
metreo codex collect                                # acha o codex pelo PATH ou no alias default do fnm
metreo codex collect --codex "$(command -v codex)"  # caminho explícito (ex.: nvm)
metreo codex collect --force                        # ignora o intervalo mínimo
```

Sem `--codex` e sem `codex` no `PATH` (painel aberto pelo menu do ícone ou por um atalho), o METREO usa o do alias `default` do `fnm`, em `aliases/default/bin` dentro de `FNM_DIR`; sem essa variável, dentro de `$XDG_DATA_HOME/fnm` (ou `~/.local/share/fnm`), se o diretório existir, senão de `~/.fnm`. O `fnm` não é executado, e a pasta do `codex` vai na frente do `PATH` dele, para o `node` instalado junto ser achado. Um `FNM_DIR` definido só na configuração do shell não chega a esses casos, e outras versões do Node, o `nvm` e o `volta` não são procurados.

Cada execução faz no máximo uma consulta. Sem `--force`, ela é pulada até 30 s depois da tentativa anterior (120 s depois de uma falha). O pulo depois de uma falha, ou de o Codex não ter sido encontrado, sai com 1 e avisa no stderr; use `--force` para tentar de novo, por exemplo depois de corrigir o `--codex`. Num ambiente sem o `node` no `PATH` (cron, serviço) e sem a reserva do `fnm` descrita acima (com `nvm`, por exemplo), use `--codex`: o diretório dele vai na frente do `PATH` do Codex, para o `node` instalado junto ser achado.

**O que é gravado:** só `$XDG_STATE_HOME/metreo/codex_cli/snapshot.json` (sem a variável, `~/.local/state/metreo/codex_cli/`), com as séries de franquia e um pseudônimo da conta: `acct-` seguido de 16 dígitos do SHA-256 do `accountId`. O `accountId` em si nunca é gravado. Uma falha preserva a última leitura válida, marcada como indisponível. O METREO não gerencia contas. A coleta também [avalia os alertas](#alertas), que ficam em `alerts/`.

**Códigos de saída:**

| Código | Situação |
|---|---|
| 0 | leitura gravada, resposta sem janelas, consulta pulada pelo intervalo depois de sucesso ou outra coleta em andamento |
| 1 | Codex não encontrado, falha na coleta, consulta pulada depois de um desses dois, `snapshot.json` corrompido (preservado) ou estado do METREO inacessível |
| 2 | `--codex` não é um executável, o diretório dele contém `:` ou há erro de uso (opção desconhecida, valor ausente, ação ausente) |
| 129, 130, 143 | coleta interrompida por `SIGHUP`, `SIGINT` ou `SIGTERM` |

**O que não é repassado ao Codex:** o app-server recebe só uma lista fechada de variáveis (locale, `HOME`, diretórios XDG, D-Bus, `CODEX_HOME`, certificados e proxy). Ficam de fora, entre outras, `OPENAI_API_KEY`, `CODEX_API_KEY`, `CODEX_ACCESS_TOKEN` e `NODE_EXTRA_CA_CERTS`. As variáveis de proxy passam porque a consulta precisa delas, inclusive um usuário e senha embutidos.

**Telemetria:** só para a consulta do METREO, o analytics da OpenAI e os exportadores OpenTelemetry ficam desligados por `-c`, sem alterar o seu `config.toml`. A consulta não se inscreve em experimentos, recusa a notificação que traz o nome da máquina e se identifica como `metreo` no user agent. A chamada ainda vai à OpenAI com a sua credencial do Codex, que o METREO nunca lê. A cada execução, o app-server também grava no `CODEX_HOME` (bancos sqlite, inclusive logs locais) e sincroniza plugins pela rede.

## Coleta do Antigravity

O METREO consulta a franquia do Google Antigravity pelo próprio `agy usage --json`, com a autenticação do Antigravity CLI. Requer o `agy` 1.5.22 ou superior; o login por chave de API do Gemini não é suportado. Contrato completo na [SPEC-7](specs/SPEC-7.md).

```bash
metreo antigravity collect                            # acha o agy pelo PATH
metreo antigravity collect --agy "$(command -v agy)"  # caminho explícito do executável
metreo antigravity collect --force                    # ignora o intervalo mínimo
```

Cada execução faz no máximo uma consulta, com limite de 30 s. Sem `--force`, ela é pulada até 30 s depois da tentativa anterior (120 s depois de uma falha). O pulo depois de sucesso não imprime nada e sai com 0. O pulo depois de uma falha, ou de o `agy` não ter sido encontrado, sai com 1 e avisa no stderr; use `--force` para tentar de novo, por exemplo depois de fazer o login.

**O que é gravado:** a leitura vai para `antigravity/snapshot.json` sob o diretório de estado (`$XDG_STATE_HOME/metreo/`; sem a variável, `~/.local/state/metreo/`), com as séries de franquia e sem identificação da conta. Uma falha preserva a última leitura válida, marcada como indisponível. A coleta também [avalia os alertas](#alertas), que ficam em `alerts/`.

**Códigos de saída:**

| Código | Situação |
|---|---|
| 0 | leitura gravada, resposta sem janelas, consulta pulada pelo intervalo depois de sucesso ou outra coleta em andamento |
| 1 | `agy` não encontrado, falha na coleta, consulta pulada depois de um desses dois, `snapshot.json` corrompido (preservado), estado do METREO inacessível ou erro interno |
| 2 | `--agy` não é um arquivo executável ou há erro de uso (opção desconhecida, valor ausente, ação ausente) |
| 129, 130, 143 | coleta interrompida por `SIGHUP`, `SIGINT` ou `SIGTERM` |

**O que não é repassado ao `agy`:** ele recebe só uma lista fechada de variáveis (`PATH`, `HOME`, usuário, locale, fuso, `TMPDIR`, diretórios XDG de configuração, dados, cache e execução, D-Bus, certificados e proxy), sem entrada no stdin. Ficam de fora, entre outras, `GEMINI_API_KEY`, `GOOGLE_API_KEY` e `GOOGLE_APPLICATION_CREDENTIALS`. As variáveis de proxy passam, inclusive um usuário e senha embutidos.

**O que não é coletado:** o METREO não lê nem altera os arquivos de credenciais do Antigravity, não extrai tokens, descarta o stderr do `agy` e não grava a saída bruta. A consulta feita pelo `agy` pode acessar o backend do Google e atualizar a configuração e o cache dele.

## Coleta do OpenCode Go

O METREO consulta a franquia do OpenCode Go pela API HTTPS de uso, com a sua chave de API como token bearer. Contrato completo na [SPEC-8](specs/SPEC-8.md).

```bash
metreo opencode-go key set     # lê a chave sem eco e a grava no cofre de segredos
metreo opencode-go key status  # diz de onde a chave viria, sem mostrá-la
metreo opencode-go key clear   # remove a chave do cofre
metreo opencode-go collect     # consulta a API uma vez e grava o snapshot
metreo opencode-go collect --force
```

**Onde fica a chave:** no cofre de segredos do sistema (Secret Service/GNOME Keyring), na entrada `application metreo provider opencode-go`. O `key set` não aceita a chave como argumento: ele a pede sem eco no terminal, ou a lê do stdin. Para copiar a chave que o Resource Monitor já usa, sem que ela apareça na tela:

```bash
secret-tool lookup application fabrica-monitor provider opencode-go | metreo opencode-go key set
```

**Sessões headless/SSH:** sem cofre disponível, os comandos avisam `cofre de segredos indisponível` em vez de dizer que não há chave. Nesse caso, defina `METREO_OPENCODE_GO_API_KEY` só na sessão, a partir de uma fonte segura. Quando definida e não vazia, ela prevalece sobre o cofre. Se for inválida, a coleta falha em vez de recorrer ao cofre. Evite gravá-la em arquivos de shell (`.bashrc`), onde ficaria em texto plano. A variável `OPENCODE_API_KEY` não é lida.

Cada execução faz no máximo uma consulta. Sem `--force`, ela é pulada até 30 s depois da tentativa anterior (120 s depois de uma falha). O pulo depois de uma falha sai com 1 e avisa no stderr; use `--force` para tentar de novo, por exemplo depois de configurar a chave. A consulta usa só `https://opencode.ai/inference/go/v1/usage`, nunca segue redirecionamentos e respeita as variáveis de proxy do ambiente.

**Limite de requisições (HTTP 429):** a coleta falha com `http_error` e suspende as requisições por 5 minutos. Nesse período ela sai com 1 e diz em quantos segundos haverá nova tentativa; `--force` não fura o cooldown, e trocar a chave não o encerra. A última leitura da mesma chave fica preservada, marcada como indisponível. O `Retry-After` não é lido.

**Troca de chave ou de endpoint:** a leitura gravada é descartada antes da consulta nova, para não atribuir a uma conta os números de outra. Passar a mesma chave do cofre para a variável não descarta nada. Como o pulo pelo intervalo mínimo não consulta a chave, use `--force` para aplicar a troca na hora. A primeira coleta depois de atualizar o METREO também descarta a leitura já gravada, cuja origem não está registrada.

**O que é gravado:** só `$XDG_STATE_HOME/metreo/opencode_go/snapshot.json` (sem a variável, `~/.local/state/metreo/opencode_go/`), com as janelas de 5 h, 7 dias e mensal, e, no mesmo diretório, `source.json` e, depois de um 429, `cooldown.json`, todos com permissão `0600`. A resposta não identifica a conta. O `source.json` guarda só um HMAC com sal aleatório do endpoint e da chave, para reconhecer a troca; a chave nunca é gravada. Uma falha com a mesma chave preserva a última leitura válida, marcada como indisponível. A coleta também [avalia os alertas](#alertas), que ficam em `alerts/`.

**Códigos de saída de `collect`:**

| Código | Situação |
|---|---|
| 0 | leitura gravada, resposta sem janelas, consulta pulada pelo intervalo depois de sucesso ou outra coleta em andamento |
| 1 | chave ausente, inválida, recusada ou cofre indisponível (`auth_error`), outra falha na coleta, consulta pulada depois de uma falha, adiada pelo cooldown de um 429, `snapshot.json` corrompido (preservado) ou estado do METREO inacessível |
| 2 | erro de uso (opção desconhecida, valor ausente, ação ausente) |
| 129, 130, 143 | coleta interrompida por `SIGHUP`, `SIGINT` ou `SIGTERM` |

**O que nunca é exposto:** a chave não vai para arquivos do METREO, `argv`, stdout, stderr, snapshot nem para o ambiente de subprocessos. Os subprocessos são o `secret-tool` e a sonda (um processo Python do próprio METREO, que só verifica se o item existe no cofre e não lê nem recebe a chave). Os dois recebem só `PATH`, `HOME`, `DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`, `LANG` e `LC_ALL`, e a chave vai só para o `secret-tool`, pelo stdin, no `key set`.

## Saúde pública dos provedores

`metreo health collect` consulta as páginas de status oficiais dos provedores, sem API key nem tokens, e grava o resultado no estado local. É a saúde do **provedor**: não se confunde com a falha de um coletor nem com o bloqueio por franquia, e a consulta em si não lê nem altera snapshot de franquia. O [`metreo status`](#consulta-do-estado) exibe o estado gravado sem consultar nada; a [TUI](#painel-no-terminal-tui) roda a consulta sozinha e o exibe.

```bash
metreo health collect                       # todos os provedores com fonte, em paralelo
metreo health collect --provider openai     # anthropic, openai, opencode ou google
metreo health collect --force               # ignora o intervalo de 120 s
```

| Provedor | Harness | Fonte | Componentes considerados |
|---|---|---|---|
| `anthropic` | Claude Code | `https://status.claude.com/api/v2/summary.json` e `incidents.json` | Claude Code, Claude API |
| `openai` | Codex CLI | `https://status.openai.com/api/v2/summary.json` e `incidents.json` | CLI, Codex API |
| `opencode` | OpenCode Go | `https://status.opencode.ai/api/status` | `go`, `inference` |
| `google` | Antigravity | **sem fonte** | nenhum |

O Antigravity fica sem fonte porque não há página oficial de status do produto individual: ele aparece como `no_source`, com estado `unknown`, sem requisição.

**Estado:** `operational`, `maintenance`, `degraded`, `partial_outage`, `major_outage` ou `unknown`, calculado só pelos componentes da tabela. Um valor desconhecido da fonte vira `unknown`, nunca `operational`, assim como uma página do OpenCode parada há 3 minutos ou mais. Uma leitura com mais de 15 minutos também vale como `unknown`. Ficam guardados os incidentes abertos e os resolvidos há até 24 h (no máximo 50), sem o corpo das atualizações. Um incidente de alcance `provider` é um em que a fonte não diz quais componentes foram afetados.

**Rede:** só `GET` por HTTPS, sem credenciais, sem seguir redirecionamentos, com respostas de até 1 MiB, 5 s por operação de rede e 10 s por requisição. A resolução de DNS do sistema pode passar desses prazos. As variáveis de proxy do ambiente são respeitadas. A consulta revela ao provedor o seu IP e a versão do METREO.

**Limite de requisições (HTTP 429):** o provedor que responde 429 fica 5 minutos sem requisições, mesmo com `--force`. A consulta adiada sai com 1, não altera o `health.json` dele e não impede a dos outros.

**O que é gravado:** `$XDG_STATE_HOME/metreo/provider_health/<provedor>/health.json` (sem a variável, `~/.local/state/metreo/...`). Uma falha registra o motivo e preserva o estado e os incidentes da última leitura válida. Depois de um 429, o mesmo diretório ganha `cooldown.json`. Ao terminar, o comando também [avalia os alertas](#alertas): essa avaliação lê os snapshots de franquia dos quatro harnesses e grava em `alerts/`.

**Códigos de saída:**

| Código | Situação |
|---|---|
| 0 | nenhum provedor falhou (inclui `no_source`, consulta pulada pelo intervalo depois de sucesso e coleta já em andamento) |
| 1 | algum provedor falhou, consulta pulada depois de uma falha ou adiada pelo cooldown de um 429, `health.json` corrompido (preservado) ou estado do METREO inacessível |
| 2 | erro de uso |
| 129, 130, 143 | coleta interrompida por `SIGHUP`, `SIGINT` ou `SIGTERM` |

## Consulta do estado

`metreo status` mostra a franquia já gravada dos quatro harnesses (Claude Code, Codex CLI, Antigravity e OpenCode Go, sempre nessa ordem). O resumo e o `--json` trazem também o [ritmo sustentável](#ritmo-sustentável-ics) de cada janela e a [saúde do provedor](#saúde-do-provedor-e-coincidências) de cada harness. Ele só lê: não coleta, não acessa a rede e não grava nada.

```bash
metreo status               # resumo legível, com todas as janelas
metreo status --json        # um documento JSON
metreo status --statusline  # uma linha, com o tempo até renovar
metreo status --tmux        # uma linha curta
```

As três opções não se combinam. As linhas compactas mostram, por harness, o **percentual restante** da janela mais restritiva (`~` indica valor estimado; `--`, sem valor) e as marcas `bloqueado`, `falha`, `ausente`, `indisponível` e `antigo`. Sem coleta periódica, uma leitura aparece como antiga 180 s depois da última coleta ou captura. O Claude Code só tem dados depois de uma captura da `statusLine` ou de uma consulta de uso.

**Códigos de saída:**

| Código | Situação |
|---|---|
| 0 | leitura feita, mesmo sem dados, com dados antigos ou com falha de coleta ou de consulta de saúde registrada |
| 1 | algum `snapshot.json` (ou, no resumo e no `--json`, `health.json`) corrompido, de outra versão ou harness, ou ilegível (os demais são exibidos e o stderr diz qual), ou erro interno |
| 2 | erro de uso |

**Formato do `--json`:**

```json
{
  "format_version": 1,
  "generated_at": "2026-12-22T12:00:00.000000Z",
  "harnesses": [
    {"harness": "claude_code", "error": null, "snapshot": null, "sustainable_index": null, "coincidences": [], "cooldown": null}
  ],
  "providers": [
    {"provider": "anthropic", "error": null, "current_state": "unknown", "health": null, "cooldown": null}
  ]
}
```

`harnesses` tem sempre os quatro itens. `error` é `null`, `corrupt_state` ou `unreadable`. `snapshot` segue o [contrato de snapshot](docs/adr/0003-contrato-de-snapshot.md), acrescido de `generated_at` e do `freshness` de cada métrica, ou é `null` sem leitura ou com erro. É a única saída que traz o pseudônimo da conta (`account`). Uma mudança incompatível aumenta o `format_version`.

- `sustainable_index` segue a ordem de `snapshot.metrics` e é `null` sem `snapshot`. Cada item traz `account`, `limit_group`, `window`, `unit` (`percent_per_hour` ou `percent_per_day`), `reference_rate`, `sustainable_rate`, `ideal_balance`, `margin`, `relative_index`, `condition` (`surplus`, `balanced` ou `contention`) e `unavailable_reason`, sem arredondar; o que não foi calculado é `null`.
- `coincidences` é sempre uma lista, com `signal` (`collection_failure` ou `blocking`), `failure_reason`, `limit_group`, `window`, `at` e `incident_ids`.
- `providers` tem sempre os quatro. `health` é o registro gravado, ou `null` sem registro ou com erro; `error` é `null`, `corrupt_state` ou `unreadable`. `current_state` aplica a validade de 15 minutos, e o `state` dentro de `health` é o gravado.
- `cooldown`, o último campo de cada item de `harnesses` e de `providers`, é `{"reason": "http_429", "until": "<UTC>"}` enquanto a coleta está suspensa por um 429, ou `null` (também com o arquivo ausente, vencido, corrompido, ilegível ou de outro endpoint). Entre os harnesses, só `opencode_go` pode ter valor.

### Ritmo sustentável (ICS)

O Índice de Consumo Sustentável é o ritmo que gastaria o percentual restante exatamente até a renovação, em `%/h` (janelas de até um dia) ou `%/dia`. O **saldo ideal** é o que restaria num gasto uniforme. A condição compara o restante com o saldo ideal: `folga` (acima), `equilíbrio` (até 1 ponto percentual para cada lado) ou `contenção` (abaixo). Sem cálculo, aparece `ICS indisponível` e o motivo. Esses termos aparecem no `status`, nos alertas e na configuração do alerta de ritmo.

A TUI e o menu do indicador mostram, em cada janela, uma frase como `Restam 53% e faltam 3 dias e 4 horas, então dá para gastar 16,7% por dia`, ou o motivo de não haver conta. A taxa é o ICS; faltando menos de uma hora ou de um dia, a frase não traz taxa.

O ICS não garante consumo futuro nem prevê nada. Uma taxa alta perto da renovação **não é franquia adicional**: é só o pouco que resta dividido por um tempo curto.

### Saúde do provedor e coincidências

Cada harness mostra o estado do provedor (Anthropic, OpenAI, OpenCode ou Google) pela última [consulta](#saúde-pública-dos-provedores) válida, de até 15 minutos; fora disso, `desconhecido` e a causa. Em manutenção, degradado, interrupção parcial ou interrupção, aparece a página oficial (não em `operacional` nem em `desconhecido`). Com uma leitura de saúde válida, em qualquer estado, o `metreo status` mostra também até 3 incidentes (abertos ou que coincidem com um sinal local), com título, início e link. Na TUI, os incidentes não aparecem no cartão: ficam no bloco `Alertas` e na tela da tecla `a`. **Coincidência temporal** quer dizer só que um incidente estava aberto no horário de uma falha de coleta ou de um bloqueio local: não indica causa.

**tmux** (`~/.tmux.conf`):

```tmux
set -g status-interval 30
set -g status-right-length 200
set -g status-right '#(/usr/bin/metreo status --tmux)'
```

**Statusline do Claude Code** (`~/.claude/settings.json`). Configure o comando e depois rode `metreo claude install`, para a captura passar por ele. Se o METREO já estiver instalado, rode `uninstall` antes:

```json
{
  "statusLine": {
    "type": "command",
    "command": "/usr/bin/metreo status --statusline || :"
  }
}
```

O `|| :` é necessário porque o Claude Code apaga a linha quando o comando sai com código diferente de zero. O METREO não altera o `tmux.conf` nem escreve esse comando por você.

## Alertas

`metreo alerts` mostra os alertas ativos (bloqueio, franquia crítica, incidente de provedor e déficit de ritmo) e os eventos das últimas 24 h, do mais recente ao mais antigo, no horário local. Ele só lê o que a última avaliação deixou: não coleta, não avalia e não grava os arquivos de alerta. Pode consultar o cofre de segredos.

```bash
metreo alerts                     # texto
metreo alerts --json              # um documento JSON
metreo alerts pace                # situação do alerta de ritmo
metreo alerts pace --deficit 10   # liga, com déficit do ICS a partir de 10 pp
metreo alerts pace --off          # desliga
metreo alerts notify              # situação das notificações
metreo alerts notify --off        # desliga (--on liga)
```

**Quem avalia:** `codex collect`, `antigravity collect`, `opencode-go collect` e `health collect`, ao terminar com código 0 ou 1, inclusive quando a coleta falhou, foi pulada ou já havia outra em andamento. A TUI roda essas coletas e por isso também mantém os alertas em dia. A captura da statusline do Claude Code **não** avalia: se nada além do Claude Code rodar, os alertas dele só mudam quando alguém executar uma coleta (por exemplo, `metreo health collect`) ou abrir a TUI. O motor não informa quando foi a última avaliação: antes da primeira, aparece `nenhum alerta ativo`.

Uma falha da avaliação não muda o código de saída da coleta: cada domínio com erro gera uma linha no stderr, `alertas: <domínio> não avaliados (<código>)`. Sem cofre de segredos (SSH, cron), cada coleta com franquias imprime esse aviso, o que no cron pode gerar e-mails. A primeira avaliação com franquias cria no cofre a chave do histórico, se ainda não existir; uma coleta pode demorar até 5 s a mais por espera de trava ou consulta ao cofre, e até 30 s na gravação da chave.

**Ritmo:** desligado por padrão. O limiar é o déficit do ICS em pontos percentuais, maior que 1 e no máximo 100, com ponto decimal na linha de comando; a [TUI](#configurações-na-tui) também aceita vírgula. Ele é gravado em `alerts/settings.json`, pelo `alerts pace` ou pela TUI, e vale para as coletas seguintes; `--deficit` e `--off` já avaliam os alertas. Uma avaliação que já tinha lido o limiar antigo pode terminar logo depois; a coleta seguinte corrige.

### Notificações do desktop

No Ubuntu/GNOME, cada evento novo dos alertas vira uma notificação nativa. Precisa destes pacotes e de um serviço de notificações na sessão (o GNOME Shell já é um):

```bash
sudo apt install python3 python3-gi
```

**Quem dispara:** não há daemon. A entrega acontece ao fim de cada coleta que terminou com 0 ou 1 (inclusive as que a TUI roda) e depois de `alerts pace --deficit` ou `--off`. `metreo alerts`, `alerts pace` sem opção, `status`, a statusline, o processo da TUI e o indicador não notificam nem consomem eventos. Um evento do Claude Code só sai no próximo gatilho.

**O que sai:** o tipo do evento no título e, no corpo, o harness, a janela e o horário (ou o provedor, a severidade e o horário). Sem conta, grupo de limite, título ou link do incidente, sem ação e sem link. Cada evento é notificado no máximo uma vez, mesmo com vários processos: ele é reivindicado antes do envio, então um envio que falhe ou seja interrompido não é repetido. Só saem eventos de até 1 h, os mais antigos primeiro e até 10 por gatilho.

**Não Perturbe:** quem decide é o GNOME. As notificações têm urgência normal; com o Não Perturbe ligado, não há banner e elas ficam só na lista. O METREO não aparece como aplicativo nas configurações de notificação.

**Desligar:** `metreo alerts notify --off`. A preferência fica em `alerts/notifications.json` e vale para as entregas iniciadas depois da gravação: uma que já estava em curso termina. Ao religar, os eventos ocorridos antes não são notificados.

**Falhas:** não mudam o código de saída da coleta e saem no stderr:

- `alertas: notificações indisponíveis neste ambiente` (SSH, cron, sem `python3-gi` ou sem serviço): nada é consumido, e um gatilho posterior ainda entrega o que tiver até 1 h. No cron, a linha pode se repetir e gerar e-mails;
- `alertas: notificação não entregue`: o envio falhou ou passou de 5 s, e não é repetido;
- `alertas: notificações suspensas (<código>)`: a deduplicação não pôde ser usada ([recuperação](#recuperação-de-estado-local));
- `alertas: notificações não enviadas, preferência indisponível (<código>)`: veja a [recuperação](#recuperação-de-estado-local).

A verificação do serviço tem prazo de 3 s e o envio, de 5 s: com evento pendente, o gatilho pode demorar até 8 s a mais, além da espera pela trava de deduplicação.

**Não confirmado:** o alerta continua ativo, mas os dados atuais não permitem confirmá-lo. Quando o horário de renovação vence e a fonte passa a não informar outro, a franquia crítica volta a aparecer com a próxima leitura válida, e o alerta de ritmo que já estava ativo aparece como não confirmado até a próxima renovação confirmada ou `pace --off`.

**Códigos de saída:**

| Código | Situação |
|---|---|
| 0 | consulta feita, com ou sem alertas; `pace` concluído |
| 1 | um domínio ou o limiar não pôde ser lido (o resto é exibido e o stderr explica), limiar ou preferência não lidos ou não gravados, ou erro interno |
| 2 | erro de uso ou limiar inválido |
| 129, 130, 143 | avaliação ou entrega interrompida por `SIGHUP`, `SIGINT` ou `SIGTERM` (em `alerts`, só `Ctrl+C` sai com 130) |

**Formato do `--json`:**

```json
{
  "format_version": 1,
  "generated_at": "2026-12-22T12:00:00.000000Z",
  "active": [
    {"kind": "quota_critical", "current": true, "harness": "codex_cli", "account": null, "limit_group": "default", "window": "5h", "resets_at": "2026-12-22T15:00:00.000000Z", "provider": null, "incident": null}
  ],
  "events": [],
  "quota_error": null,
  "incident_error": null,
  "pace": {"deficit_threshold": null, "error": null}
}
```

`active` segue a ordem do texto. `events` vem em ordem cronológica, com os mesmos campos, sem `current` e com `id` e `at`. `incident` só existe nos alertas de incidente, com `id`, `severity`, `title`, `scope`, `started_at`, `resolved_at` e `link`; o que não se conhece é `null`. `quota_error` e `incident_error` são `null`, `key_unavailable`, `corrupt_state`, `lock_timeout`, `storage_limit` ou `unreadable`; `pace.error` é `null`, `corrupt_state` ou `unreadable`. `account` é o pseudônimo da conta e só aparece no JSON.

## Painel no terminal (TUI)

Cada janela mostra também a [frase de gasto](#ritmo-sustentável-ics), e cada cartão, a [saúde do provedor](#saúde-do-provedor-e-coincidências).

`metreo tui` abre um painel com um cartão por harness (Claude Code, Codex CLI, Antigravity e OpenCode Go): a janela mais restritiva em destaque e, abaixo, todas as janelas com percentual restante, horário local da renovação e contagem regressiva. Cada cartão diz o estado do harness e a fonte da leitura; cada janela mostra, com símbolo e texto, os atributos fora do normal: as marcas do [`metreo status`](#consulta-do-estado) e ainda `aguardando`, `estimado`, `parcial`, `completude desconhecida` e `bloqueio desconhecido`. A cor, ANSI, só reforça o símbolo de estado; o rótulo fica na cor normal do texto. Um harness em falha mostra a última coleta bem-sucedida, a última tentativa e o motivo. Exige um terminal interativo.

O cartão tem três partes. No topo, em negrito, o gargalo. No meio, as janelas: a linha da franquia (janela, barra, percentual restante e horário da renovação) e, abaixo, a frase de gasto. No fim, o estado do harness, a idade da última leitura, a fonte e o provedor. Com mais de uma janela, `◀ gargalo` aponta a do destaque, e uma marca igual em todas elas sai uma vez só, depois de `todas as janelas`, junto do estado. O ano da data só aparece quando não é o corrente. Acima dos cartões ficam o horário da leitura mostrada e o bloco `Alertas`, com a contagem dos ativos.

```text
╭─ 1 Claude Code ───────────────────────────────────────────────────────╮
│ 53% · 7d · renova em 27/12 04:00 · faltam 3d4h                        │
│                                                                       │
│ 5h  ███████████████████░  96% · 24/12 03:20                           │
│     Restam 96% e faltam 4 horas e 19 minutos, então dá para gastar    │
│     22,2% por hora                                                    │
│ 7d  ██████████░░░░░░░░░░  53% · 27/12 04:00 · ◀ gargalo               │
│     Restam 53% e faltam 3 dias e 4 horas, então dá para gastar 16,7%  │
│     por dia                                                           │
│                                                                       │
│ ● ok · última leitura há menos de 1 minuto                            │
│ fonte: statusline e consulta de uso do Claude Code                    │
│ todas as janelas · □ bloqueio desconhecido                            │
│ ✓ provedor Anthropic: operacional                                     │
╰───────────────────────────────────────────────────────────────────────╯
```

```bash
metreo tui
```

| Tecla | Ação |
|---|---|
| `r` | coleta agora, sem `--force` |
| `1` a `4` | foca o cartão e rola até ele |
| setas, `PgUp`, `PgDn` | rolam o conteúdo |
| `a` | abre os alertas ativos e os eventos das últimas 24 h; `a` ou `Esc` volta |
| `c` | abre as [configurações](#configurações-na-tui); `c` ou `Esc` volta |
| `?` | abre a ajuda, com os atalhos e os limites de coleta; `?` ou `Esc` volta |
| `q` ou `Ctrl+C` | sai |

### Configurações na TUI

A tecla `c` mostra a situação do [alerta de ritmo](#alertas) e a da [chave do OpenCode Go](#coleta-do-opencode-go), com quatro ações. `↑` e `↓` escolhem, `Enter` executa, e `c` ou `Esc` volta ao painel.

| Ação | O que faz |
|---|---|
| Alterar o limiar | abre um campo; `Enter` grava um déficit maior que 1 e no máximo 100 pp, com vírgula ou ponto decimal |
| Desligar o alerta de ritmo | grava desligado, sem confirmação |
| Gravar a chave do OpenCode Go | abre um campo mascarado (um `•` por caractere); `Enter` grava no cofre, como o `key set`, e substitui a anterior |
| Remover a chave do OpenCode Go | pede confirmação: `s` remove; `n` ou `Esc` cancela |

- **Quando o limiar passa a valer:** na próxima coleta, que o painel inicia a cada 60 s. A TUI não avalia alertas, não notifica e não coleta por causa da gravação. A gravação em andamento não é cancelável.
- **Variável de ambiente:** `METREO_OPENCODE_GO_API_KEY`, quando definida e não vazia, prevalece sobre o cofre; gravar ou remover pela tela não muda a chave em uso.
- **Chave nova:** depois de uma coleta que falhou, ela pode levar até 120 s para ser testada.
- **Cancelar:** `Esc` num campo ou na confirmação não grava nada. Durante a gravação ou a remoção da chave, `Esc` cancela a operação; como o cofre pode ter concluído antes, a tela consulta a situação de novo.
- **A chave não aparece:** ela não é mostrada, copiada nem gravada em arquivos do METREO. Uma colagem com conteúdo inválido (como uma quebra de linha no meio) é recusada inteira. O `metreo tui` ignora as variáveis `TEXTUAL`, `TEXTUAL_DEBUG` e `TEXTUAL_LOG`, que fariam as teclas digitadas irem para arquivo.

**Ritmo de coleta:** ao abrir e a cada 60 s, o painel roda `claude collect`, `codex collect`, `antigravity collect` e `opencode-go collect` em segundo plano, sem `--force` e respeitando o intervalo mínimo de cada um. A leitura do Claude Code vem da consulta e da statusline. Ao abrir, a cada 180 s e a cada `r`, o painel roda também `health collect`, sem `--force` (mínimo de 120 s entre consultas a um provedor). A tela relê o estado ao fim de cada coleta e a cada 15 s. Quando um `r` não gera tentativa nova, o rodapé diz de quais harnesses.

Abra o painel num shell em que `codex` e `agy` estejam no `PATH` (com `nvm`, o do seu shell interativo). O `codex` do alias `default` do `fnm` [também é achado sem isso](#coleta-do-codex-cli). Fora esse caso, a coleta marca o harness como ausente, mesmo que uma leitura anterior tenha sido feita com `--codex` ou `--agy`; o valor é preservado, mas aparece como indisponível.

Acima dos cartões, um bloco mostra até 5 [alertas](#alertas) ativos, cada um com símbolo e texto, e os erros de leitura. O painel lê os alertas ao abrir, ao fim de cada coleta ou consulta de saúde e a cada 60 s, sem travar a interface.

Com 104 colunas ou mais, os cartões ficam em 2 colunas. Ao sair, as coletas em andamento recebem `SIGTERM` e o painel as espera por até 6 s.

| Código | Situação |
|---|---|
| 0 | saída por `q`, `Ctrl+C` ou `SIGINT` |
| 1 | sem terminal interativo ou erro interno |
| 129 | `SIGHUP` |
| 143 | `SIGTERM` |

## Indicador no GNOME

`metreo indicator` mostra no painel do Ubuntu/GNOME a franquia mais restritiva entre os quatro harnesses (como `Codex 12% 5h`) e, num menu nativo, o resumo de cada um (com a frase de gasto de até 8 janelas no submenu), os [alertas](#alertas) ativos e os atalhos para abrir a TUI ou o `metreo status` num terminal novo.

Precisa do Python 3.14 ou mais novo em `/usr/bin/python3`, da extensão `ubuntu-appindicators` e destes pacotes:

```bash
sudo apt install python3-gi gir1.2-ayatanaappindicator3-0.1
metreo indicator
```

Roda em primeiro plano, sem instalar serviço nem autostart, e sai por `Sair`, `SIGINT`, `SIGTERM` ou `SIGHUP`. Só há um por sessão.

**Origem e idade dos dados:** o indicador lê o que já foi gravado e, ao abrir e a cada 120 s, roda `claude collect`, sem avaliar alertas. Os demais números vêm das coletas e da TUI. Sem elas, a leitura envelhece, ganha a marca `antigo`, e o submenu de cada harness diz há quanto tempo foi a última leitura válida. Os snapshots e a saúde são relidos a cada 30 s; os alertas, quando o estado muda ou a cada 5 min.

**Sem a extensão:** o indicador continua rodando, avisa no stderr que o painel não aceita indicadores e aparece sozinho quando o serviço voltar. Enquanto isso, use `metreo tui` ou `metreo status`.

**Sem a chave:** os alertas de franquia dependem da chave do histórico, lida do cofre de segredos e nunca criada pelo indicador. Sem ela (ou com o cofre bloqueado, que pode pedir a senha), o menu avisa, mostra o resto e só volta a consultar o cofre depois de 10 min ou em `Tentar ler os alertas de franquia de novo`.

**Para iniciar com a sessão**, se quiser, crie você mesmo `~/.config/autostart/metreo-indicator.desktop`, com o caminho absoluto do `metreo`:

```ini
[Desktop Entry]
Type=Application
Name=METREO
Comment=Franquia dos harnesses no painel
Exec=/usr/bin/metreo indicator
Terminal=false
```

## Recuperação de estado local

Os arquivos de estado ficam em `$XDG_STATE_HOME/metreo/`, ou em `~/.local/state/metreo/`
quando `XDG_STATE_HOME` não é absoluto. Um histórico ou arquivo de deduplicação corrompido
é preservado e sua operação retorna erro. Para reiniciar o domínio, mova o arquivo
danificado para fora desse diretório. O conteúdo anterior não é recuperado automaticamente.

Se um `provider_health/<provedor>/health.json` estiver corrompido ou for de outra versão, a
coleta daquele provedor falha sem consultar a rede. Mova o arquivo para fora do diretório e
rode `metreo health collect` de novo; os outros provedores não são afetados.

O `cooldown.json` e o `opencode_go/source.json` não exigem recuperação quando corrompidos: o
primeiro é ignorado e o próximo 429 o substitui; sem um `source.json` válido, a leitura do
OpenCode Go é descartada e o arquivo, regravado. Se algum deles não puder ser lido ou gravado
(permissão, por exemplo), a coleta sai com 1: corrija a permissão ou mova o arquivo.

Se um `snapshot.json` estiver corrompido, pare todos os coletores e aguarde o término de
coletas em andamento antes de mover o arquivo danificado. A geração anterior não pode ser
reconstituída pelo histórico. Depois disso, o harness pode iniciar um estado novo. Guarde
o arquivo movido em local privado para análise ou recuperação manual.

O histórico usa uma chave local protegida pelo Secret Service. Se o cofre estiver
indisponível, suas operações falham sem alterar o histórico. Guarde um backup seguro do
cofre: sem a chave original não é possível associar as séries antigas a novas leituras.
Para iniciar um histórico novo após perda da chave, pare os escritores, mova os arquivos
`history.json` de todos os harnesses e `history-key.json` para fora do diretório de estado,
corrija o acesso ao cofre e reinicie a aplicação. O histórico arquivado depende da chave
original para voltar a ser consultado.

Os alertas ficam em `alerts/quota.json` (franquias, bloqueio e ritmo) e
`alerts/incidents.json` (incidentes). Se um deles estiver corrompido, for de outra versão ou
passar de 8 MiB, ele é preservado, só o domínio dele deixa de ser avaliado e o motor informa
`corrupt_state`. Mova o arquivo para fora do diretório de estado; o outro domínio não é
afetado. As condições ainda em vigor (franquia crítica, déficit de ritmo e incidente aberto)
alertam mais uma vez na avaliação seguinte.

O `quota.json` usa a mesma chave do histórico. Sem ela, ou com uma chave diferente, o motor
informa `key_unavailable`, não toca no arquivo e continua avaliando os incidentes. Para
trocar uma chave perdida, mova também `alerts/quota.json`, junto com os `history.json` e o
`history-key.json`.

O limiar do alerta de ritmo fica em `alerts/settings.json`. Se ele estiver corrompido, for de
outra versão ou tiver um valor fora da faixa, é preservado: `metreo alerts pace` falha e as
coletas avaliam os demais alertas sem limiar. Mova o arquivo para fora do diretório de estado
e ligue o alerta de novo com `metreo alerts pace --deficit`.

A preferência das notificações fica em `alerts/notifications.json`. Se ela estiver corrompida,
for de outra versão ou não puder ser lida, é preservada: `metreo alerts notify` falha e nada é
notificado. Mova o arquivo para fora do diretório de estado (ou corrija a permissão). Sem ele,
as notificações ficam ligadas; para mantê-las desligadas, rode `metreo alerts notify --off`.

## Estrutura inicial

```text
src/metreo/
├── __init__.py              # Metadados do pacote (__version__)
├── __main__.py              # Entrada `python -m metreo`
├── secret_store.py          # Adaptador do Secret Service
├── core/                    # Contratos neutros e utilitários compartilhados
│   ├── alerts.py            # Registros e visão dos alertas
│   ├── bottleneck.py        # Janela mais restritiva
│   ├── drift.py             # Detecção de schema drift
│   ├── merge.py             # Fusão de coletas com a última leitura
│   ├── presentation.py      # Textos e formatação comuns ao `status` e à TUI
│   ├── provider_health.py   # Saúde pública dos provedores
│   ├── serialization.py     # Forma serializada do snapshot
│   ├── snapshot.py          # Contrato de snapshot
│   ├── staleness.py         # Atualidade das leituras
│   └── validation.py        # Validação do contrato
├── collectors/              # Camada de coleta de dados
│   ├── antigravity.py       # Coletor do Google Antigravity
│   ├── claude_code.py       # Captura do Claude Code
│   ├── claude_settings.py   # Instalação na statusLine do Claude Code
│   ├── claude_usage.py      # Consulta de uso do Claude Code
│   ├── codex_app_server.py  # Cliente do `codex app-server`
│   ├── codex_cli.py         # Coletor do Codex CLI
│   ├── http_json.py         # `GET` de JSON com limites de rede
│   ├── line_process.py      # Laço comum das consultas a um processo
│   ├── opencode_go.py       # Coletor do OpenCode Go
│   ├── provider_status.py   # Páginas de status dos provedores
│   └── secret_store.py      # Reexport do adaptador do Secret Service
├── storage/                 # Camada de persistência e coordenação local
│   ├── alert_settings.py    # Limiar do alerta de ritmo
│   ├── alerts.py            # Estado compartilhado do motor de alertas
│   ├── cooldown.py          # Cooldown depois de um HTTP 429
│   ├── dedup.py             # Deduplicação
│   ├── files.py             # Diretório de estado, travas e escrita atômica
│   ├── history.py           # Histórico
│   ├── history_key.py       # Chave do histórico
│   ├── notification_settings.py # Preferência das notificações
│   ├── provider_health.py   # Cache da saúde dos provedores
│   ├── records.py           # Arquivos JSON versionados
│   ├── secret_store.py      # Reexport do adaptador do Secret Service
│   ├── snapshots.py         # Leitura e gravação de snapshots
│   └── source_identity.py   # Identidade (endpoint e chave) da leitura gravada
├── intelligence/            # Camada de inteligência operacional
│   ├── alerts.py            # Motor de alertas
│   ├── coincidence.py       # Coincidência entre sinais locais e incidentes
│   ├── presentation.py      # Textos do ICS, da saúde, dos alertas e das notificações
│   ├── spending.py          # Frase de gasto de cada janela
│   └── sustainable_index.py # Índice de Consumo Sustentável (ICS)
└── interfaces/              # Agregador neutro de superfícies (headless)
    ├── cli/                 # Interface de linha de comando (`metreo`)
    │   ├── main.py          # Entrada e subcomandos
    │   ├── parser.py        # Ajuda e erros de uso em português
    │   ├── alerts.py        # `alerts`, `pace`, `notify` e avaliação ao fim das coletas
    │   ├── antigravity.py   # `antigravity collect`
    │   ├── claude.py        # `claude install`, `uninstall` e `collect`
    │   ├── codex.py         # `codex collect`
    │   ├── health.py        # `health collect`
    │   ├── opencode_go.py   # `opencode-go collect` e `key`
    │   ├── signals.py       # Sinais durante uma consulta
    │   └── status.py        # `status`
    ├── tui/                 # Painel no terminal (`metreo tui`)
    │   ├── __main__.py      # Entrada, checagem do terminal e código de saída
    │   ├── alerts.py        # Leitura e textos dos alertas
    │   ├── app.py           # App Textual: teclas, temporizadores e layout
    │   ├── cards.py         # Texto do cartão de cada harness
    │   └── collection.py    # Subprocessos de coleta e de consulta de saúde
    ├── notifications/       # Notificações do desktop
    │   ├── backend.py       # Auxiliar D-Bus, rodado pelo Python do sistema
    │   └── delivery.py      # Que eventos notificar, deduplicação e prazos
    └── gnome/               # Indicador no painel do GNOME (`metreo indicator`)
        ├── __main__.py      # Entrada pelo Python do sistema, mensagens e códigos de saída
        ├── backend.py       # GTK 3, AyatanaAppIndicator3 e D-Bus
        ├── collection.py    # Subprocesso da consulta do Claude Code
        ├── indicator.py     # Ciclo de leitura, diferença entre modelos e ações
        ├── menu.py          # Rótulo, ícone e itens a partir de uma leitura
        ├── state.py         # Leitura do estado e quando reler os alertas
        └── terminal.py      # Abre a TUI ou o `status` num terminal
```

## Desenvolvimento

Pré-requisitos: Python 3.14 (`.python-version`) e [`uv`](https://docs.astral.sh/uv/).

```bash
make install   # Sincroniza o ambiente a partir de uv.lock (uv sync --frozen)
make lint      # Executa ruff check e ruff format --check
make test      # Executa a suíte pytest (estrutura, fronteiras AST e CLI)
make deb       # Gera o pacote .deb do commit atual em dist/
make verify-deb  # Verifica o pacote num contêiner limpo (precisa de Docker e de rede)
```

No clone, os comandos rodam pelo ambiente de desenvolvimento, com `uv run`:

```bash
uv run metreo --version
uv run python -m metreo --version
```

**Fixtures e testes de contrato**

`tests/fixtures/<fonte>.json` guarda uma amostra reduzida e sanitizada da resposta de cada fonte: `claude_code`, `codex_cli`, `antigravity`, `opencode_go`, `status_anthropic`, `status_openai` e `status_opencode`. O `make test` passa cada amostra pela conversão do coletor e confere que a falta ou o tipo errado de um campo obrigatório vira `schema_drift`.

O campo `origin` diz de onde a amostra veio. Uma fixture `synthetic` foi montada a partir dos formatos que o código declara: ela prova que o METREO continua lendo o que já espera, mas **não** prova que o provedor ainda responde assim. Só uma fixture `captured` registra uma resposta real, do dia em `received_at`.

Para trocar uma fixture por uma captura, numa máquina com as contas configuradas:

```bash
uv run python tests/provider_samples.py capture codex_cli           # só mostra
uv run python tests/provider_samples.py capture codex_cli --write   # grava em tests/fixtures/
git diff tests/fixtures/                                            # revise antes do commit
make test
```

A do Claude Code não é consultada: o utilitário lê da entrada padrão o JSON que o Claude Code entrega à `statusLine` (até 1 MiB). Aponte por um momento o `statusLine.command` do Claude Code para o próprio utilitário, com o caminho do seu clone, para que o corpo bruto não passe por nenhum arquivo:

```bash
cd /caminho/do/metreo && uv run python tests/provider_samples.py capture claude_code --write
```

Envie mensagens até a linha de status mostrar `tests/fixtures/claude_code.json` e restaure o comando anterior. Enquanto a leitura não trouxer os limites, nada é gravado.

A sanitização mantém só uma lista fechada de campos e troca identificadores e textos livres por valores fixos. Mesmo assim, revise o `git diff`: o que entra no commit fica no histórico. Não salve o corpo bruto de uma resposta em nenhum arquivo nem o cole numa issue.

**Diagnóstico e testes live**

Os dois consultam os provedores de verdade, com as sessões do `codex` e do `agy` e a chave do OpenCode Go que já estão configuradas, e as páginas de status públicas. Nenhum roda no CI, faz parte do `make test` ou altera o estado do METREO.

```bash
make smoke      # uma linha por fonte; `check codex_cli` consulta uma só
make test-live  # a suíte live (METREO_LIVE_TESTS=1), com os motivos dos pulos
```

| Resultado | O que fazer |
|---|---|
| `ok` | nada |
| `sem leitura` | a resposta é válida, mas não trouxe janela de limite; tente de novo depois de usar o harness |
| `ausente` | instale o executável ou ponha-o no `PATH`; no OpenCode Go, configure a chave (`metreo opencode-go key set`) |
| `falhou (schema_drift)` | o formato mudou: abra uma issue com as linhas de drift (caminho, categoria e tipos), sem o corpo; a captura só volta a funcionar depois de o coletor ser corrigido |
| linha de drift `unknown_fields` | o provedor acrescentou um campo que o METREO ignora; não é falha |
| `falhou (auth_error)` | confira a chave do OpenCode Go e o cofre |
| `falhou (http_error)` | o provedor respondeu com erro; depois de um 429, espere 5 minutos, porque estes comandos não respeitam nem gravam o cooldown |
| `falhou (process_error)` | o `codex` ou o `agy` respondeu com erro ou não terminou bem: confira o login no harness e rode de novo |
| outro `falhou` (`timeout`, `network_error`, `invalid_response`) | confira a rede e o harness e rode de novo |

# METREO

## Recuperação de estado local

Os arquivos de estado ficam em `$XDG_STATE_HOME/metreo/`, ou em `~/.local/state/metreo/`
quando `XDG_STATE_HOME` não é absoluto. Um histórico ou arquivo de deduplicação corrompido
é preservado e sua operação retorna erro. Para reiniciar o domínio, mova o arquivo
danificado para fora desse diretório. O conteúdo anterior não é recuperado automaticamente.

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

**AI Resource Intelligence**

Produto independente, *local-first* e focado em Linux (Ubuntu/GNOME) voltado ao monitoramento, mensuração e inteligência de consumo de recursos de inteligência artificial.

Desenvolvido utilizando a metodologia Fábrica Next (sem exigir sua instalação ou execução para funcionar).

## Estado do projeto

Fundação do marco M1 em construção (Python 3.14 + `uv`, fronteira lógica entre camadas verificada em testes, `Makefile` e CI).

- Especificação do produto: [docs/prd.md](docs/prd.md)
- Decisões de arquitetura:
  - [ADR 0001 — Stack Python 3.14, uv e fronteira de 4 camadas](docs/adr/0001-stack-python-ubuntu-gnome.md)
  - [ADR 0002 — Coordenação de estado compartilhado em disco local](docs/adr/0002-coordenacao-estado-compartilhado-local.md)

## Captura do Claude Code

O METREO lê a franquia de 5 horas e de 7 dias do JSON que o Claude Code entrega à `statusLine`. Funciona sem a Fábrica Next e preserva a statusline que você já tem. Contrato completo na [SPEC-5](specs/SPEC-5.md).

```bash
metreo claude install     # passa a entrada da statusLine pelo METREO
metreo claude uninstall   # devolve a statusLine anterior
```

Os dois alteram só o `settings.json` de `$CLAUDE_CONFIG_DIR` (sem a variável, `~/.claude`); configurações de projeto e gerenciadas ficam intocadas. O arquivo é regravado como JSON com 2 espaços. A captura fica em `$XDG_STATE_HOME/metreo/claude_code/` (sem a variável, `~/.local/state/metreo/claude_code/`).

**Primeira leitura:** logo depois de instalar, não há valor nenhum. A primeira execução da statusline vista em cada sessão do Claude Code só registra o ponto de partida, mesmo que já traga os limites, porque eles podem ser antigos. A leitura é gravada numa execução seguinte da mesma sessão, quando há uma nova resposta da API: basta enviar mais uma mensagem e esperar a resposta. Uma sessão aberta e parada aparece como antiga depois de 180 s.

**Limites:**
- Um perfil do Claude Code por vez. Para trocar de perfil, rode `uninstall` no atual.
- `pip install --user` não é suportado, porque o comando instalado roda o Python com `-I`.
- Uma `statusLine` de projeto ou `allowManagedHooksOnly` impedem a captura sem aviso.
- Se o Python ou o pacote sumirem, a statusline anterior continua, mas a captura para.

**Comandos anteriores não suportados** (a instalação recusa, sem alterar nada): com erro de sintaxe, com sintaxe exclusiva do `bash` (como `<(...)`), com `<<` ou terminados em `\`. O comando passa a rodar entre parênteses: no `dash`, um `alias` definido nele deixa de valer; no `bash`, `shopt -s extglob` seguido de um padrão extglob vira erro.

**O que a desinstalação remove:** o trecho do METREO no comando, o registro e a captura. Se não havia statusline antes, a chave `statusLine` sai inteira, inclusive campos que você tenha acrescentado nela.

**Restaurar à mão:** o seu comando anterior não é copiado para lugar nenhum; ele continua no próprio `statusLine.command`, entre a linha com `:` e o `)` final. Devolva esse trecho como valor de `command`. Se o comando instalado não tiver essas linhas, não havia comando anterior: apague a chave `statusLine`.

## Coleta do Codex CLI

O METREO consulta a franquia do Codex pelo próprio `codex app-server --stdio`, sem depender do `fnm` nem de uma versão fixa do Node. Contrato completo na [SPEC-6](specs/SPEC-6.md).

```bash
metreo codex collect                                # acha o codex pelo PATH
metreo codex collect --codex "$(command -v codex)"  # caminho explícito (ex.: fnm, nvm)
metreo codex collect --force                        # ignora o intervalo mínimo
```

Cada execução faz no máximo uma consulta. Sem `--force`, ela é pulada até 30 s depois da tentativa anterior (120 s depois de uma falha). O pulo depois de uma falha, ou de o Codex não ter sido encontrado, sai com 1 e avisa no stderr; use `--force` para tentar de novo, por exemplo depois de corrigir o `--codex`. Num ambiente sem o `node` do `fnm` ou do `nvm` no `PATH` (cron, serviço), use `--codex`: o diretório dele vai na frente do `PATH` do Codex, para o `node` instalado junto ser achado.

**O que é gravado:** só `$XDG_STATE_HOME/metreo/codex_cli/snapshot.json` (sem a variável, `~/.local/state/metreo/codex_cli/`), com as séries de franquia e um pseudônimo da conta: `acct-` seguido de 16 dígitos do SHA-256 do `accountId`. O `accountId` em si nunca é gravado. Uma falha preserva a última leitura válida, marcada como indisponível. O METREO não gerencia contas.

**Códigos de saída:**

| Código | Situação |
|---|---|
| 0 | leitura gravada, resposta sem janelas, consulta pulada pelo intervalo depois de sucesso ou outra coleta em andamento |
| 1 | Codex não encontrado, falha na coleta, consulta pulada depois de um desses dois, `snapshot.json` corrompido (preservado) ou estado do METREO inacessível |
| 2 | `--codex` não é um executável, o diretório dele contém `:` ou há erro de uso (opção desconhecida, valor ausente, ação ausente) |
| 129, 130, 143 | coleta interrompida por `SIGHUP`, `SIGINT` ou `SIGTERM` |

**O que não é repassado ao Codex:** o app-server recebe só uma lista fechada de variáveis (locale, `HOME`, diretórios XDG, D-Bus, `CODEX_HOME`, certificados e proxy). Ficam de fora, entre outras, `OPENAI_API_KEY`, `CODEX_API_KEY`, `CODEX_ACCESS_TOKEN` e `NODE_EXTRA_CA_CERTS`. As variáveis de proxy passam porque a consulta precisa delas, inclusive um usuário e senha embutidos.

**Telemetria:** só para a consulta do METREO, o analytics da OpenAI e os exportadores OpenTelemetry ficam desligados por `-c`, sem alterar o seu `config.toml`. A consulta não se inscreve em experimentos, recusa a notificação que traz o nome da máquina e se identifica como `metreo` no user agent. A chamada ainda vai à OpenAI com a sua credencial do Codex, que o METREO nunca lê. A cada execução, o app-server também grava no `CODEX_HOME` (bancos sqlite, inclusive logs locais) e sincroniza plugins pela rede.

## Coleta do OpenCode Go

O METREO consulta a franquia do OpenCode Go pela API HTTPS de uso, com a sua chave de API como token bearer. Contrato completo na [SPEC-8](specs/SPEC-8.md).

```bash
metreo opencode-go key set      # lê a chave sem eco e a grava no cofre de segredos
metreo opencode-go key status   # diz de onde a chave viria, sem mostrá-la
metreo opencode-go key clear    # remove a chave do cofre
metreo opencode-go collect      # consulta a API uma vez e grava o snapshot
metreo opencode-go collect --force
```

**Onde fica a chave:** no cofre de segredos do sistema (Secret Service/GNOME Keyring), na entrada `application metreo provider opencode-go`. O `key set` não aceita a chave como argumento: ele a pede sem eco no terminal, ou a lê do stdin. Para copiar a chave que o Resource Monitor já usa, sem que ela apareça na tela:

```bash
secret-tool lookup application fabrica-monitor provider opencode-go | metreo opencode-go key set
```

**Sessões headless/SSH:** sem cofre disponível, os comandos avisam `cofre de segredos indisponível` em vez de dizer que não há chave. Nesse caso, defina `METREO_OPENCODE_GO_API_KEY` só na sessão, a partir de uma fonte segura. Quando definida e não vazia, ela prevalece sobre o cofre. Se for inválida, a coleta falha em vez de recorrer ao cofre. Evite gravá-la em arquivos de shell (`.bashrc`), onde ficaria em texto plano. A variável `OPENCODE_API_KEY` não é lida.

Cada execução faz no máximo uma consulta. Sem `--force`, ela é pulada até 30 s depois da tentativa anterior (120 s depois de uma falha). O pulo depois de uma falha sai com 1 e avisa no stderr; use `--force` para tentar de novo, por exemplo depois de configurar a chave. A consulta usa só `https://opencode.ai/inference/go/v1/usage`, nunca segue redirecionamentos e respeita as variáveis de proxy do ambiente.

**O que é gravado:** só `$XDG_STATE_HOME/metreo/opencode_go/snapshot.json` (sem a variável, `~/.local/state/metreo/opencode_go/`), com as janelas de 5 h, 7 dias e mensal. A resposta não identifica a conta, e nada é derivado da chave. Uma falha preserva a última leitura válida, marcada como indisponível.

**Códigos de saída de `collect`:**

| Código | Situação |
|---|---|
| 0 | leitura gravada, resposta sem janelas, consulta pulada pelo intervalo depois de sucesso ou outra coleta em andamento |
| 1 | chave ausente, inválida, recusada ou cofre indisponível (`auth_error`), outra falha na coleta, consulta pulada depois de uma falha, `snapshot.json` corrompido (preservado) ou estado do METREO inacessível |
| 2 | erro de uso (opção desconhecida, valor ausente, ação ausente) |
| 129, 130, 143 | coleta interrompida por `SIGHUP`, `SIGINT` ou `SIGTERM` |

**O que nunca é exposto:** a chave não vai para arquivos do METREO, `argv`, stdout, stderr, snapshot nem para o ambiente de subprocessos. Os subprocessos são o `secret-tool` e a sonda (um processo Python do próprio METREO, que só verifica se o item existe no cofre e não lê nem recebe a chave). Os dois recebem só `PATH`, `HOME`, `DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`, `LANG` e `LC_ALL`, e a chave vai só para o `secret-tool`, pelo stdin, no `key set`.

## Estrutura inicial

```text
src/metreo/
├── __init__.py          # Metadados do pacote (__version__)
├── __main__.py          # Entrada `python -m metreo`
├── core/                # Contratos neutros e utilitários compartilhados
├── collectors/          # Camada de coleta de dados
├── storage/             # Camada de persistência e coordenação local
├── intelligence/        # Camada de inteligência operacional
└── interfaces/          # Agregador neutro de superfícies (headless)
    ├── cli/             # Interface de linha de comando (`metreo`)
    ├── tui/             # Espaço reservado para a TUI (M1/F5)
    └── gnome/           # Espaço reservado para o indicador GNOME (M4/F12)
```

## Desenvolvimento

Pré-requisitos: Python 3.14 (`.python-version`) e [`uv`](https://docs.astral.sh/uv/).

```bash
make install   # Sincroniza o ambiente a partir de uv.lock (uv sync --frozen)
make lint      # Executa ruff check e ruff format --check
make test      # Executa a suíte pytest (estrutura, fronteiras AST e CLI)
```

Execução mínima da CLI:

```bash
uv run metreo --version
uv run python -m metreo --version
```

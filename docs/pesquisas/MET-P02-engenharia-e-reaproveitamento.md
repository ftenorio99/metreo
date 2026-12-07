# MET-P02 — Pesquisa Complementar de Engenharia, Código-Fonte e Reaproveitamento

| Campo | Valor |
|---|---|
| **Documento** | `MET-P02` |
| **Data** | 2026-12-06 |
| **Status** | Concluído (subsídio técnico de engenharia para elaboração do PRD) |
| **Predecessor** | [MET-P01 — Inteligência Competitiva e Mapeamento Tecnológico](MET-P01-inteligencia-competitiva.md) |
| **Objetivo** | Avaliar código-fonte real, coletores, dependências, custo operacional, licenciamento e esforço relativo de reaproveitamento da baseline local e de 6 projetos open-source para fundamentar a decisão entre as Alternativas A, B e C |
| **Ferramentas-alvo prioritárias** | Claude Code, OpenAI Codex CLI, Google Antigravity, OpenCode |

---

## 1. Escopo, Metodologia e Guardrails de Integridade

Esta pesquisa aprofunda [MET-P01](MET-P01-inteligencia-competitiva.md) por meio de **análise estática direta de código-fonte** (sem instalar dependências, sem compilar e sem executar código de terceiros):

1. **Baseline do Resource Monitor (somente leitura):** leitura integral dos 11 arquivos do protótipo local, com verificação criptográfica via `SHA256SUMS` **antes e depois** da pesquisa (10/10 arquivos íntegros).
2. **Inspeção de 6 repositórios open-source alvo:** clonagem rasa (`git clone --depth 1 --no-tags`) em diretório temporário isolado fora do repositório `metreo`, com registro do commit `HEAD` efetivamente inspecionado e rastreabilidade por permalinks públicos.
3. **Integridade do repositório `metreo`:** `HEAD` inicial e final inalterados em `5e01938fbfd37e7ad43d107aadc7c7d7fe0557e1`, sem `commit`, sem `push` e sem alterações no Resource Monitor em operação.

### 1.1 Revisões Efetivamente Inspecionadas

| Projeto | Repositório Público | Commit Inspecionado (`HEAD`) | Data do Commit | Licença Verificada na Revisão | Status de Acesso |
|---|---|---|---|---|---|
| **openusage** | `janekbaraniewski/openusage` | [`12425bdf`](https://github.com/janekbaraniewski/openusage/tree/12425bdfb873558b7fb0472b7026380efb026afa) | 2026-12-02 | **MIT** ([`LICENSE`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/LICENSE)) | Inspecionado |
| **quota** | `pinkpixel-dev/quota` | [`ac660bd3`](https://github.com/pinkpixel-dev/quota/tree/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e) | 2026-11-28 | **Apache-2.0** ([`LICENSE`](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/LICENSE), [`quota-vscode/LICENSE`](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/quota-vscode/LICENSE)) | Inspecionado |
| **clanker-usage** | `wakamex/clanker-usage` | [`2a30e0c3`](https://github.com/wakamex/clanker-usage/tree/2a30e0c375673a1c63e5e9a86ba45a268e5344b1) | 2026-12-01 | **MIT** ([`LICENSE`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/LICENSE)) | Inspecionado |
| **CodexBar** | `steipete/CodexBar` | [`fb5adb1a`](https://github.com/steipete/CodexBar/tree/fb5adb1a53ef4e30bb6e76405c470d92de2103ac) | 2026-12-05 | **MIT** ([`LICENSE`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/LICENSE)) + componentes de terceiros distintos ([Seção 3.4](#34-steipetecodexbar)) | Inspecionado |
| **ccusage** | `ccusage/ccusage` (redireciona de `ryoppippi/ccusage`) | [`6ba68ce3`](https://github.com/ccusage/ccusage/tree/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6) | 2026-12-06 | **MIT** ([`LICENSE`](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/LICENSE), [`apps/ccusage/LICENSE`](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/apps/ccusage/LICENSE)) | Inspecionado |
| **agent-console** | `LockedinLabs-AI/agent-console` | Indisponível | — | Não verificável (HTTP 404) | **HTTP 404** (indisponibilidade observada de causa desconhecida; org com 0 repositórios públicos em 2026-12-06/07) |

---

## 2. Raio-X Técnico da Baseline do Resource Monitor

A baseline local é um protótipo compacto (~480 linhas distribuídas em 10 artefatos funcionais + `SHA256SUMS`), focado exclusivamente na dimensão de **franquias restantes e tempos de reset** em Linux desktop/terminal.

### 2.1 Arquitetura, Dependências e Operação
- **Stack:** Python 3 com TUI em `textual==8.2.8` e `rich==15.0.0` (apenas 9 pacotes fixados em `requirements.txt`), acionado por wrappers Bash (`fabrica-monitor`, `fabrica-monitor-launch`) e atalho desktop (`fabrica-monitor.desktop`).
- **Modelo de processos e polling:** processo único interativo (sem daemon residente, sem banco relacional, sem porta HTTP). Executa até 4 coletores em paralelo via `ThreadPoolExecutor(max_workers=4)` a cada **60s** (mínimo 30s) e repinta a TUI a cada **15s** para atualizar contagens regressivas.
- **Persistência e segurança:** gravação append-only em `$XDG_STATE_HOME/fabrica/usage/monitor.jsonl` com permissões restritivas (`0o700` diretório, `0o600` arquivo); captura do Claude usa escrita atômica (`tempfile.mkstemp` + `os.replace`); chave do OpenCode Go é buscada via `secret-tool` (GNOME Keyring) ou prompt interativo sem eco.

### 2.2 Os 4 Mecanismos Nativos Já Implementados

| Ferramenta | Artefato na Baseline | Mecanismo Real | Pontos Fortes | Limitações Atuais |
|---|---|---|---|---|
| **Claude Code** | `claude-statusline-wrapper.sh` + `claude-capture.py` + `claude()` em `fabrica-monitor.py` | **Push passivo via statusline nativa** (lê `rate_limits.{five_hour,seven_day}.{used_percentage,resets_at}` do JSON de stdin e grava atomicamente em `claude-usage.json`; marca `antigo/expirado` se `age > 180s` ou `reset <= now`) | Zero polling de rede, zero cookies, zero risco de quebra por API privada ou WAF; degradação honesta (`aguardando sessão` / `antigo/expirado`) | Só atualiza enquanto há sessão ativa do Claude Code; não coleta tokens, custo nem sessões |
| **Codex / ChatGPT** | `codex-usage` + `codex()` em `fabrica-monitor.py` | **JSON-RPC 2.0 nativo via stdio** (`codex app-server --stdio`: `initialize` → `initialized` → `account/rateLimits/read`), tratando `rateLimitsByLimitId`, janelas `primary`/`secondary` (300m/10080m) e `ordinaryUsageAllowed` | Usa o contrato oficial do próprio CLI; a CLI gerencia sua autenticação; captura múltiplos limites e bloqueio ordinário | Acoplado a `fnm exec --using 24`; spawna um subprocesso completo por ciclo de polling (timeout 45s/60s) |
| **Google Antigravity** | `antigravity-usage` + `agy()` em `fabrica-monitor.py` | **CLI nativa `agy usage --json`** (timeout 30s) filtrada com `jq`, separando grupos `gemini-*` e `3p-*` (Claude via Antigravity) com `remaining_fraction` e `reset_time` | Mecanismo nativo sem engenharia reversa de `.proto`, sem descoberta de porta `language_server`, sem extração de segredos OAuth e sem PTY residente | Depende de `agy` e `jq` no `PATH`; cobre apenas franquias, não tokens/custos/sessões |
| **OpenCode Go** | `go()` em `fabrica-monitor.py` + `fabrica-monitor-launch` | **HTTPS GET direto** para `https://opencode.ai/inference/go/v1/usage` com `Authorization: Bearer $OPENCODE_API_KEY`, lendo `usage.{rolling,weekly,monthly}` | Endpoint limpo por token bearer, sem cookies de navegador e sem scraping de HTML/RPC | Passa o header `Authorization` nos argumentos do `curl` (exposto em `/proc/<pid>/cmdline`); **estabilidade contratual não garantida** (coexistência de 3 rotas distintas — `inference/go/v1/usage`, `zen/go/v1/usage` e `console/api/go/status` — sem SLA público versionado); cobre apenas plano Go, não `opencode.db` |

### 2.3 Limitações Estruturais e Defeitos Estáticos Observados na Baseline
1. **Escopo funcional restrito:** cobre apenas **1 das 4 dimensões** do METREO (franquias/limites). Não possui leitura de tokens, estimativa/conciliação de custos, monitoramento de sessões ativas, detecção de degradação/Statuspage nem análise de ritmo (*pace*).
2. **Defeitos pontuais de protótipo identificados na leitura estática:**
   - `fabrica-monitor.py:1-2` tem `import subprocess` antes do shebang `#!/usr/bin/env python3` (inviabiliza execução direta sem invocar `python`).
   - `fabrica-monitor.py:199` chama `Style.parse(value)` sem importar `rich.style.Style` (cai silenciosamente no `except Exception: return fallback`).
   - `fabrica-monitor.py:37-43` expõe `OPENCODE_API_KEY` na linha de comando do `curl` (embora `urllib.request` já esteja importado na linha 8 e não utilizado).
   - `fabrica-monitor.py:98-106,133` carrega todo o `monitor.jsonl` em memória (`self.rows`) sem poda/retenção nem rotação de arquivo.
   - `fabrica-monitor.desktop:6-7` contém caminho absoluto do usuário local e `codex-usage:17` fixa `fnm exec --using 24`, reduzindo portabilidade fora da máquina original.

---

## 3. Fichas de Engenharia dos 6 Projetos Open-Source

### 3.1 `janekbaraniewski/openusage`
- **Revisão:** [`12425bdf`](https://github.com/janekbaraniewski/openusage/tree/12425bdfb873558b7fb0472b7026380efb026afa) (v0.26.3+, 252★, 41 forks, 17 issues abertas, criado em 2026-02-10, ativo).
- **Licença:** MIT ([`LICENSE`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/LICENSE)). Dependências Go (`go.mod`) permissivas; `mattn/go-sqlite3` (MIT) exige **CGO**.
- **Arquitetura e stack:** Go 1.26 (`go.mod`), TUI Bubbletea (`internal/tui`), **daemon residente** (`internal/daemon/` com suporte a systemd/launchd/Windows, socket Unix + servidor HTTP local, `fsnotify`, backoff adaptativo até 30m em [`poll_scheduler.go:58`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/daemon/poll_scheduler.go#L58)), armazenamento SQLite com deduplicação de eventos ([`internal/telemetry/dedup.go:12-57`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/telemetry/dedup.go#L12-L57)), integrações tmux/statusline e **hub multi-máquina opcional** (`internal/hub`, `Dockerfile.hub`). **315 arquivos `*_test.go`**.
- **Cobertura funcional real:** franquias + tokens + custos estimados + sessões/telemetria local para **38+ provedores**, incluindo os 4 alvos. **Ausências confirmadas:** sem monitoramento de disponibilidade/Statuspage de provedores, sem ingestão OTLP nativa e sem endpoint Prometheus `/metrics`.
- **Coletores nas 4 ferramentas-alvo:**
  - *Claude Code:* cookies do app desktop (somente macOS, [`usage_api.go:43-90`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/providers/claude_code/usage_api.go#L43-L90)) + API OAuth privada `https://api.anthropic.com/api/oauth/usage` com `anthropic-beta: oauth-2025-04-20` ([`usage_api.go:317`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/providers/claude_code/usage_api.go#L317), [`claude_code.go:492-535`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/providers/claude_code/claude_code.go#L492-L535)) + transcripts JSONL + hooks.
  - *Codex:* `codex app-server --stdio` + `account/rateLimits/read` ([`cli_rate_limits.go:164-255`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/providers/codex/cli_rate_limits.go#L164-L255)) + arquivos locais de sessão + fallback web ChatGPT.
  - *Antigravity:* feed documentado de statusline do `agy` gravado em `antigravity-status.json` ([`antigravity.go:27-110`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/providers/antigravity/antigravity.go#L27-L110)); não consulta `agy usage --json` sob demanda.
  - *OpenCode:* leitura incremental por watermark de `opencode.db` ([`telemetry_sqlite_incremental.go:70-199`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/providers/opencode/telemetry_sqlite_incremental.go#L70-L199)) + RPC do console web (`console_rpc.go`, `seroval.go`) via cookies de navegador (`kooky`).
- **Reaproveitamento:** todo o código reside sob `internal/`, impedindo uso como biblioteca Go sem fork. Reaproveitável por **execução de ferramenta** (binário CLI), **incorporação pontual/referência** (modelo de deduplicação `dedup.go`, watermark incremental do SQLite do OpenCode, scheduler com backoff) ou **fork completo** (alto custo de manutenção pelo acoplamento a 38+ provedores e extração de cookies).

### 3.2 `pinkpixel-dev/quota`
- **Revisão:** [`ac660bd3`](https://github.com/pinkpixel-dev/quota/tree/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e) (v1.7.1, 39★, 6 forks, 1 issue aberta, criado em 2026-06-26, ativo).
- **Licença:** **Apache-2.0** uniforme em todos os componentes (`LICENSE`, `quota-vscode/LICENSE`, `quota-core/Cargo.toml`, `quota-cli/Cargo.toml`, `src-tauri/Cargo.toml`).
- **Arquitetura e stack:** monorepo bem modularizado em **Rust** (`quota-core` v0.4.0 como crate de biblioteca + `quota-cli` v0.5.0) + app tray **Tauri 2** (`src-tauri` + Vite/React) + extensão **VS Code** (`quota-vscode`). Possui suítes de testes unitários e de integração por provedor (`quota-core/tests`, `src-tauri/tests`, `quota-vscode/test`).
- **Cobertura funcional real:** **exclusivamente franquias/cotas em tempo real** (snapshot ao vivo). **Ausências confirmadas:** zero tokens, zero custos, zero sessões, zero histórico/séries temporais, zero Statuspage/disponibilidade.
- **Coletores nas 4 ferramentas-alvo:**
  - *Claude:* OAuth (`https://api.anthropic.com/api/oauth/usage`, `oauth-2025-04-20`, [`claude.rs:16-22`](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/quota-core/src/claude.rs#L16-L22)) via credenciais locais ou fluxo PKCE próprio.
  - *Codex:* lê `~/.codex/auth.json` ([`codex/local.rs:13-14`](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/quota-core/src/codex/local.rs#L13-L14)) e consulta o endpoint privado `https://chatgpt.com/backend-api/wham/usage` ([`codex/local_usage.rs:9`](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/quota-core/src/codex/local_usage.rs#L9)).
  - *Antigravity:* extrai token do keyring do SO (`keyring` crate) ou `antigravity-oauth-token` ([`antigravity/local.rs:28`](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/quota-core/src/antigravity/local.rs#L28)), renova OAuth em memória e consulta `https://daily-cloudcode-pa.googleapis.com` ([`antigravity/local_usage.rs:16,42`](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/quota-core/src/antigravity/local_usage.rs#L16-L42)).
  - *OpenCode Go:* lê `$XDG_DATA_HOME/opencode-console/credential.json` e consulta `https://opencode.ai/zen/go/v1/usage` ([`opencode_go/local_usage.rs:15`](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/quota-core/src/opencode_go/local_usage.rs#L15)).
- **Reaproveitamento:** única biblioteca Rust diretamente importável (`quota-core`, Apache-2.0) entre os 6 projetos, útil caso o METREO adote Rust e precise de fallback OAuth para Claude/OpenCode Go; porém seus coletores de Codex (`wham/usage`) e Antigravity (keyring + Cloud Code API) são **mais invasivos e menos estáveis** que os mecanismos nativos da baseline.

### 3.3 `wakamex/clanker-usage`
- **Revisão:** [`2a30e0c3`](https://github.com/wakamex/clanker-usage/tree/2a30e0c375673a1c63e5e9a86ba45a268e5344b1) (v0.5.4, 1★, 0 forks, 0 issues, criado em 2026-10-19).
- **Licença:** MIT ([`LICENSE`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/LICENSE), [`pyproject.toml`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/pyproject.toml)).
- **Arquitetura e stack:** Python >= 3.12 com **zero dependências de runtime** (`dependencies = []`), CLI + daemon de cache (`cli.py:289-311` com backoff exponencial até 1h) + API Python somente leitura sobre cache atômico (`cache.py`, `api.py`) + **detector automatizado de mudança de schema de provedores** ([`shapes.py`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/src/clanker_usage/shapes.py) e fixtures em `shapes/<provider>/`).
- **Cobertura funcional real:** **exclusivamente franquias/cotas** para 11 provedores (incluindo os 4 alvos). Sem tokens, custos, sessões, histórico nem Statuspage.
- **Coletores nas 4 ferramentas-alvo:**
  - *Codex:* `codex app-server --stdio` + `account/rateLimits/read` como primário ([`providers/codex.py:96-115`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/src/clanker_usage/providers/codex.py#L96-L115)), com fallback direto a `https://chatgpt.com/backend-api/codex/usage` simulando navegador ([`codex.py:22-23`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/src/clanker_usage/providers/codex.py#L22-L23)).
  - *Claude:* lê `~/.claude/.credentials.json`, chama `api.anthropic.com/api/oauth/usage` e **grava de volta** tokens renovados em `.credentials.json` ([`providers/claude.py:111-143`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/src/clanker_usage/providers/claude.py#L111-L143)).
  - *Antigravity:* **extrai client IDs e segredos OAuth compilados dentro do binário `agy`** ([`providers/agy.py:85-126`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/src/clanker_usage/providers/agy.py#L85-L126)), chama `daily-cloudcode-pa.googleapis.com/v1internal` e sobrescreve `antigravity-oauth-token`.
  - *OpenCode:* lê `$XDG_DATA_HOME/opencode/auth.json` e consulta `https://opencode.ai/console/api/go/status` ([`providers/opencode.py:19-28`](https://github.com/wakamex/clanker-usage/blob/2a30e0c375673a1c63e5e9a86ba45a268e5344b1/src/clanker_usage/providers/opencode.py#L19-L28)).
- **Reaproveitamento:** maturidade muito baixa (1★, autor único) e mutação direta de arquivos de credenciais de terceiros (risco de corrida/segurança). O ativo realmente valioso é **conceitual / incorporação pontual** do padrão `shapes.py` (verificação automática de *schema drift* dos contratos de provedores) e do cache atômico sem dependências.

### 3.4 `steipete/CodexBar`
- **Revisão:** [`fb5adb1a`](https://github.com/steipete/CodexBar/tree/fb5adb1a53ef4e30bb6e76405c470d92de2103ac) (v0.85.0+, **23.612★**, 2.303 forks, 160 issues abertas, criado em 2025-11-16, alta cadência de commits).
- **Licença e componentes com licenciamento distinto:** núcleo sob **MIT** ([`LICENSE`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/LICENSE)), porém [`docs/THIRD_PARTY_LICENSES.md`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/docs/THIRD_PARTY_LICENSES.md) evidencia composição complexa:
  - `Sources/CQuickJS/` (`quickjs-ng 0.18.0`, [MIT + avisos de tabelas Unicode](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/Sources/CQuickJS/LICENSE));
  - `Sucrase 3.35.1` (bundle JS vendored com 7 pacotes npm);
  - `Sparkle` (MIT + licença ed25519), `Swift Crypto` (Apache-2.0 + BoringSSL/Fiat/XKCP);
  - Desktop Linux **linka bibliotecas Qt do sistema** (LGPL/GPL conforme distribuição);
  - **Ressalva explícita dos mantenedores ([`THIRD_PARTY_LICENSES.md:14-18`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/docs/THIRD_PARTY_LICENSES.md#L14-L18)):** o SDK estático do Linux embute bibliotecas de runtime fora do `Package.resolved` cujo inventário de licenças ainda está incompleto.
- **Arquitetura e stack:** Swift (SwiftPM), app macOS de barra de menu + WidgetKit + `CodexBarCLI` (multiplataforma, com suíte `TestsLinux/` e modo `serve`) + desktop Linux via Qt. Suporta **100+ provedores**.
- **Cobertura funcional real:** é o projeto de **maior amplitude funcional** entre os 6:
  - Franquias + **análise de ritmo (*pace*)** ([`UsagePace.swift`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/Sources/CodexBarCore/UsagePace.swift));
  - Escaneamento local de tokens e custos com rastreio de procedência ([`CostUsageFetcher.swift`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/Sources/CodexBarCore/CostUsageFetcher.swift), [`CostProvenance.swift`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/Sources/CodexBarCore/CostProvenance.swift));
  - **Monitoramento de disponibilidade de provedores** via Atlassian Statuspage `/api/v2/status.json` e Google Workspace incidents ([`ProviderStatusFetcher.swift:45-60`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/Sources/CodexBarCore/ProviderStatusFetcher.swift#L45-L60)).
  - **Ausências:** sem ingestão OTLP nativa, sem hub multi-máquina e sem estado ao vivo de sessões de agentes.
- **Coletores nas 4 ferramentas-alvo:**
  - *Claude:* múltiplas estratégias (OAuth, probe de CLI, cookies web via `SweetCookieKit`, Admin API).
  - *Codex:* sessão CLI (`app-server`), OAuth e PAT.
  - *Antigravity:* mantém um processo **`agy` aquecido em PTY em background** para consultar `GetUserStatus` em localhost ([`AntigravityCLISession.swift:108-115`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/Sources/CodexBarCore/Providers/Antigravity/AntigravityCLISession.swift#L108-L115)), além de leitura de SQLite/JSONL locais e OAuth store — muito mais pesado que `agy usage --json`.
  - *OpenCode / OpenCodeGo:* `https://opencode.ai/zen/go/v1/usage`, `console/api/go/status` e leitura de `opencode.db` ([`OpenCodeGoUsageFetcher.swift:31-44`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/Sources/CodexBarCore/Providers/OpenCodeGo/OpenCodeGoUsageFetcher.swift#L31-L44), [`OpenCodeGoLocalUsageReader.swift:40`](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/Sources/CodexBarCore/Providers/OpenCodeGo/OpenCodeGoLocalUsageReader.swift#L40)).
- **Reaproveitamento:** excelente como **referência conceitual** (`UsagePace`, `ProviderStatusFetcher`, `CostProvenance`) ou integração pontual via **execução da CLI** (`codexbar` em JSON). Como base/fork, impõe custo proibitivo em Linux devido ao ecossistema Swift macOS-first, Qt, QuickJS vendored e inventário pendente do SDK estático Linux.

### 3.5 `ryoppippi/ccusage` (`ccusage/ccusage`)
- **Revisão:** [`6ba68ce3`](https://github.com/ccusage/ccusage/tree/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6) (v20.1.2, mantido ativamente em 2026-12-06; repositório migrado para organização `ccusage/ccusage` com redirecionamento de `ryoppippi/ccusage`).
- **Licença:** MIT uniforme ([`LICENSE`](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/LICENSE), [`apps/ccusage/LICENSE`](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/apps/ccusage/LICENSE) e todos os 6 pacotes `@ccusage/ccusage-*`).
- **Arquitetura e stack (achado relevante vs. MET-P01):** na v20.1.2, o motor foi **reescrito integralmente em Rust (edition 2024)** sob [`rust/Cargo.toml`](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/rust/Cargo.toml) com lints extremamente rigorosos (`unsafe_code = "deny"`, `unwrap_used = "deny"`, `panic = "deny"`), distribuído como binário nativo pré-compilado via wrapper mínimo Node (`apps/ccusage/src/cli.js`) e Nix (`flake.nix`). As crates Rust têm `publish = false` — não são publicadas no `crates.io`.
- **Cobertura funcional real:** **tokens, custos estimados (USD) e agregação de sessões/blocos** offline para **20 ferramentas**, incluindo **os 4 alvos**: `claude`, `codex`, `opencode` e **`antigravity`** (lê bancos SQLite `.db` locais em `.gemini/antigravity*/conversations`, [`rust/adapters/antigravity/src/paths.rs:12-60`](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/rust/adapters/antigravity/src/paths.rs#L12-L60)). Inclui snapshots de preços offline (`models-dev-pricing.json` + LiteLLM em `crates/ccusage-pricing-snapshots`) e deduplicação de registros (`adapters/claude/src/dedupe.rs`).
- **Ausências e ressalva operacional:** zero monitoramento de franquias/limites de assinatura, zero estado vivo de sessões, zero Statuspage, zero ingestão OTLP. Além disso, o binário inclui um ping anônimo diário opt-out ([`rust/crates/ccusage-telemetry/src/lib.rs:1-25`](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/rust/crates/ccusage-telemetry/src/lib.rs#L1-L25)), que deve ser desabilitado explicitamente se executado como ferramenta externa.
- **Reaproveitamento:** **candidata prioritária sujeita a prova de conceito (PoC)** por **execução da ferramenta existente** (binário nativo com saída `--json` e `--offline`, zero daemon) para cobrir tokens/custos estimados nos 4 agentes — exigindo validação empírica em PoC quanto à estabilidade do schema JSON, desabilitação efetiva do ping de telemetria, desempenho e aderência real aos arquivos locais de Antigravity/OpenCode — ou **referência/incorporação** dos snapshots de preço e parsers de logs locais.

### 3.6 `LockedinLabs-AI/agent-console`
- **Status verificado em 2026-12-06/07:** **`HTTP 404 Not Found`** tanto na página do repositório (`https://github.com/LockedinLabs-AI/agent-console`) quanto na API REST do GitHub; a organização `LockedinLabs-AI` existe, mas apresenta **0 repositórios públicos**. Trata-se de **indisponibilidade observada de causa desconhecida** (não é possível determinar publicamente se o repositório foi removido, renomeado, movido ou tornado privado).
- **Implicação de engenharia:** impossível inspecionar código-fonte, verificar licença na revisão atual ou adotá-lo como dependência, base ou fork. O episódio ilustra, de forma empírica, o risco de indisponibilidade de upstream em projetos jovens do ecossistema de coding agents. Permanece válido **exclusivamente como referência conceitual** (princípio de "números honestos", privacidade local-first, alertas comportamentais e exportação Prometheus).

---

## 4. Comparação Crítica: Mecanismos Nativos da Baseline vs. Concorrentes

**Regra de decisão aplicada:** mecanismos nativos da baseline **não devem ser substituídos** por engenharia reversa, extração de cookies ou manipulação de credenciais de terceiros sem benefício concreto comprovado.

> [!NOTE]
> **Distinção metodológica de evidência:** esta comparação separa três níveis: (1) **análise estática** (superfície de acoplamento, ausência de cookies/segredos/PTY observada no código-fonte), (2) **evidência operacional pontual** (funcionamento atual na baseline local em operação) e (3) **estabilidade comprovada ao longo do tempo** (ainda **não medida longitudinalmente**; contratos de statusline, `codex app-server`, `agy usage --json` e rotas HTTP do OpenCode Go podem sofrer alterações entre releases e exigem monitoramento de *schema drift*).

| Ferramenta | Mecanismo da Baseline | Mecanismos dos Concorrentes Inspecionados | Confiabilidade e Estabilidade (Estática vs. Longitudinal) | Veredito Técnico |
|---|---|---|---|---|
| **Claude Code** | **Statusline nativa** (`rate_limits` via stdin JSON, push passivo sem rede) | `openusage`: cookies Chromium (só macOS) + `api/oauth/usage`; `quota` / `clanker-usage`: OAuth `api/oauth/usage` (`clanker-usage` reescreve `.credentials.json`); `CodexBar`: OAuth + CLI probe + cookies + Admin API | **Vantagem estrutural em análise estática e evidência operacional** durante sessões ativas (zero API privada, zero risco de 401/WAF ou mutação de credenciais). Limitações: não atualiza sem sessão aberta e sua **estabilidade longitudinal** depende da manutenção do campo `rate_limits` pela CLI. | **Manter statusline nativa como fonte primária.** OAuth `api/oauth/usage` só se justifica como fallback *opcional e somente leitura* se o PRD exigir saldo com Claude Code fechado. Para tokens/custos, avaliar logs JSONL + OTel nativo (sujeito a validação). |
| **Codex CLI** | **`codex app-server --stdio`** (`account/rateLimits/read` via JSON-RPC 2.0) | `openusage` e `clanker-usage` adotam **exatamente o mesmo `codex app-server`** como primário; `quota` usa endpoint privado `chatgpt.com/backend-api/wham/usage`; `clanker-usage` mantém fallback web simulando navegador | **Convergência de análise estática + evidência operacional** como mecanismo preferencial no ecossistema (sem cookies nem spoofing). Ainda assim, trata-se de protocolo interno da CLI cuja **estabilidade longitudinal** entre versões maiores requer testes de contrato. Exige remover acoplamento a `fnm exec --using 24`. | **Preservar `codex app-server --stdio`.** Não substituir por `wham/usage` nem spoofing de navegador. Complementar com logs `~/.codex/sessions/` e OTel nativo (sujeito a validação). |
| **Google Antigravity** | **CLI nativa `agy usage --json`** (consulta direta sob demanda) | `openusage`: statusline file (`antigravity-status.json`, exige sessão ativa); `quota`: keyring do SO + `daily-cloudcode-pa.googleapis.com`; `clanker-usage`: extrai segredos OAuth do binário `agy` e sobrescreve token; `CodexBar`: mantém `agy` residente em PTY para `GetUserStatus` local | **Vantagem clara em análise estática e evidência operacional** por evitar PTY residente, extração de segredos do binário e `.proto` reverso. Contudo, a **estabilidade longitudinal** do schema JSON de `agy usage --json` ainda não está comprovada ao longo de múltiplos ciclos de release. | **Preservar `agy usage --json` integralmente** (com checagem de *schema drift*). Para histórico de tokens/sessões, avaliar leitura passiva dos bancos locais `.gemini/antigravity*/conversations/*.db` (candidata via PoC). |
| **OpenCode** | **HTTPS GET `opencode.ai/inference/go/v1/usage`** (Bearer token via keyring) | `quota` e `CodexBar`: `opencode.ai/zen/go/v1/usage`; `clanker-usage`: `opencode.ai/console/api/go/status`; `openusage`: scraping RPC do console via cookies (`seroval.go`) + `opencode.db` | **Superior em análise estática** ao scraping de cookies (`seroval.go`), mas **sem garantia formal de estabilidade contratual** (a coexistência de 3 rotas distintas — `inference/go/v1/usage`, `zen/go/v1/usage` e `console/api/go/status` — indica risco real de alteração ou deprecação de endpoint). Exige mover `Authorization` para fora do `argv` do `curl`. | **Preservar API bearer para franquia Go** (corrigindo passagem do token e abstraindo a rota atrás de adaptador resiliente) e **adicionar leitura incremental de `opencode.db`** (sujeito a validação de schema). |

---

## 5. Sobreposição de Fontes, Riscos de Dupla Contabilização e Limites de Custo vs. Franquia

A inspeção do código de `openusage`, `ccusage` e `CodexBar` expõe quatro armadilhas estruturais que precisam ser tratadas no desenho do METREO:

1. **Sobreposição entre logs locais e telemetria OTLP/hooks:**
   - Se o METREO ingerir **transcripts locais** (JSONL do Claude/Codex, SQLite do OpenCode/Antigravity) **e** sinais **OTLP/hooks** simultaneamente para a mesma sessão, cada turno/chamada será contabilizado duas vezes sem uma chave canônica de deduplicação.
   - **Soluções observadas no código:** `openusage` implementa hierarquia explícita de chave (`tool_call_id > message_id > turn_id > fallback fingerprint` em [`internal/telemetry/dedup.go:12-57`](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/internal/telemetry/dedup.go#L12-L57)); `ccusage` aplica índices de deduplicação e resolução de *mirror claims* para evitar duplicatas entre transcripts espelhados/subagentes ([`rust/adapters/claude/src/dedupe.rs:14-40`](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/rust/adapters/claude/src/dedupe.rs#L14-L40)).
   - **Caso específico do Claude Code e validação pendente de OTel:** eventos de background (como `agent summary` em subagentes) aparecem apenas no OTel, enquanto a conversa principal aparece em ambos. A reconciliação segura exige **preferência por fonte com chave compartilhada** (OTel como autoridade quando ativo na sessão; JSONL como histórico retroativo e fallback), nunca soma cega das duas fontes. **Ressalva:** tanto a **cobertura efetiva dos eventos OTel** nas versões correntes de Claude Code, Codex e plugins do OpenCode quanto a **precisão da reconciliação anti-duplicação** entre OTel e logs locais permanecem **questões sujeitas a validação empírica em PoC**.

2. **Dupla contabilização entre ferramentas compostas:**
   - O OpenCode pode rotear chamadas para modelos Anthropic/OpenAI/Google, e o Antigravity expõe modelos `3p-*` (Claude) dentro da cota do próprio Antigravity. Agregar por *modelo* sem segregar por **harness + conta/provedor de cobrança** distorce tanto o consumo de franquia quanto a atribuição de custo.

3. **Distinção obrigatória entre três grandezas incompatíveis:**

| Grandeza | O que mede de fato | Como é obtida nos projetos estudados | Limitação crítica |
|---|---|---|---|
| **Consumo de franquia (Quota)** | % restante/usado em janelas rolantes (5h, 7d, 30d) e timestamp de reset | Baseline (`statusline`, `app-server`, `agy usage`, Go API), `openusage`, `quota`, `CodexBar` | Não informa quantos tokens/USD equivalem a 1% da janela (pesos variam por modelo, cache e demanda do provedor). |
| **Custo estimado (API-equivalente)** | `tokens × tabela pública de preços` (`models.dev` / LiteLLM) | `ccusage` (`ccusage-pricing-snapshots`), `openusage`, `CodexBar` (`CostUsageFetcher`) | **Não é fatura.** Em planos por assinatura (Claude Pro/Max, ChatGPT Plus/Pro, Antigravity, OpenCode Go), representa apenas *valor de referência* (*shadow cost*), podendo divergir de descontos, tiers de cache e prompts fora do log. |
| **Faturamento efetivo (Billing)** | Valor efetivamente cobrado na conta ou saldo pré-pago consumido | Parcialmente via Admin APIs (ex.: `ClaudeAdminAPIUsageFetcher` no `CodexBar`) ou endpoints de billing de console | Indisponível localmente para a maioria das assinaturas individuais; requer credenciais administrativas ou acesso à API de billing do provedor. |

   **Diretriz para o METREO:** nunca misturar essas três grandezas num único número. Cada métrica deve carregar **classe semântica e procedência explícita** (padrão `CostProvenance` do `CodexBar` + princípio de "números honestos").

---

## 6. Custo Operacional Estimado das Arquiteturas Estudadas

> [!NOTE]
> **Natureza dos dados:** a tabela abaixo apresenta **estimativas qualitativas derivadas de análise estática de arquitetura** (modelo de processos, dependências e timers no código-fonte), e **não benchmarks medidos em execução** (CPU, RAM, latência ou I/O não foram executados nem mensurados devido ao guardrail de não execução de software de terceiros).

| Projeto / Baseline | Processos Residentes | Serviços Auxiliares / Infra | Dependências Principais | Frequência de Polling / Atualização | Pegada Operacional Relativa (Estimativa) |
|---|---|---|---|---|---|
| **Baseline (Resource Monitor)** | 1 TUI sob demanda (0 daemons quando fechada) | Nenhum (JSONL local) | Python 3 + 9 pacotes (`textual`/`rich`) + `curl`, `jq`, `fnm`, `secret-tool`, CLIs nativas | 60s (mín. 30s) em 4 threads; repaint 15s; Claude passivo | **Muito baixa** (mas spawna `codex app-server` e `agy` a cada ciclo) |
| **`ccusage` v20.1.2** | **0** (execução pontual CLI) | Nenhum (100% offline/local, exceto ping opt-out) | Binário Rust estático único (ou wrapper Node) | Sob demanda | **Mínima** |
| **`clanker-usage`** | 0 (CLI) ou 1 daemon leve por provedor | Nenhum (JSON em disco) | Python >= 3.12 (**0 dependências**) | Configurável por provedor + backoff exponencial até 1h | **Baixa** |
| **`pinkpixel-dev/quota`** | 1 app tray Tauri 2 (WebView + Rust) ou 0 via `quota-cli` | Nenhum (sem histórico) | Rust (`reqwest`, `rusqlite` bundled, `keyring`), WebKitGTK/Tauri no Linux | Sob demanda (CLI) ou timer de UI (tray) | **Baixa (CLI) / Média (Tauri desktop)** |
| **`openusage`** | 1 **daemon residente** (systemd/launchd) + cliente TUI | Opcional: Hub Docker (`Dockerfile.hub`) | Go 1.26 + **CGO (`go-sqlite3`)** + `fsnotify` + `kooky` (cookies/keyring) | Configurável (`refresh_interval_seconds`) + `fsnotify` + backoff até 30m; push hub 60s | **Média-alta** (daemon + CGO + SQLite + watcher) |
| **`CodexBar`** | App menu bar / desktop Qt (ou `codexbar serve`) + **processo `agy` residente em PTY** | Nenhum hub (local-first) | Swift + `CQuickJS` + `CSQLite3` + `SweetCookieKit` + Qt (Linux desktop) | Refresh adaptativo (`AdaptiveRefreshCore`) + statuspage 10s timeout | **Alta** (stack pesada no Linux + PTY residente do `agy`) |

---

## 7. Modalidades de Reaproveitamento e Esforço Relativo

A tabela abaixo diferencia explicitamente as 5 modalidades de reaproveitamento e quantifica o esforço relativo numa escala de **1 (muito baixo)** a **5 (muito alto)** considerando **integração inicial, adaptação, testes, atualização e manutenção futura**:

| Projeto / Componente | Modalidade Recomendada | Licença Verificada | Esforço: Integração Inicial | Esforço: Adaptação | Esforço: Testes | Esforço: Atualização & Manutenção | Esforço Total Relativo | Observação Técnica |
|---|---|---|---|---|---|---|---|---|
| **Baseline (4 coletores nativos)** | **Incorporação de código-fonte** (refatorado) | Própria | **1/5** | **2/5** | **2/5** | **2/5** | **Baixo (7/20)** | Já valida os 4 harnesses alvo com mecanismos nativos superiores aos concorrentes; exige apenas hardening (`curl` argv, `fnm`, shebang, testes). |
| **`ccusage` v20.1.2 (CLI `--json --offline`)** | **Execução de ferramenta existente** *(candidata sujeita a PoC)* | MIT | **1/5** | **2/5** | **2/5** | **2/5** | **Baixo (7/20)** | Candidata para cobrir tokens/custos estimados dos 4 alvos sem reescrever 20 parsers; exige PoC para validar schema JSON, desabilitação do ping de telemetria e desempenho real. |
| **`ccusage` (tabelas `models-dev-pricing.json` / parsers)** | **Incorporação / referência de dados** | MIT | **2/5** | **2/5** | **2/5** | **2/5** | **Baixo-médio (8/20)** | Alternativa se o METREO optar por não depender do binário externo do `ccusage` em runtime. |
| **`pinkpixel-dev/quota` (`quota-core`)** | **Dependência de biblioteca** (se METREO for em Rust) ou **referência conceitual** | Apache-2.0 | **2/5** (Rust) / **4/5** (outra stack) | **3/5** | **2/5** | **3/5** | **Médio (10/20 em Rust)** | Limpo e bem testado, mas seus coletores de Codex e Antigravity são menos estáveis que a baseline; útil apenas como fallback OAuth opcional. |
| **`wakamex/clanker-usage` (`shapes.py`)** | **Incorporação de padrão / referência conceitual** | MIT | **1/5** | **1/5** | **1/5** | **1/5** | **Muito baixo (4/20)** | Não adotar como dependência (1★, reescreve credenciais), mas incorporar o conceito de teste de *schema drift* em CI/diagnóstico. |
| **`openusage` (como base)** | **Fork** (não recomendado) vs. **Referência conceitual** (`dedup.go`, watermark `opencode.db`) | MIT | **4/5** (fork) / **2/5** (ref.) | **4/5** (fork) | **3/5** | **5/5** (fork) | **Muito alto no fork (16/20) / Baixo na ref. (8/20)** | Código sob `internal/` impede uso como lib Go; fork herda 38+ provedores, CGO e extração de cookies sem trazer Statuspage nem OTLP. |
| **`CodexBar` (como base)** | **Fork** (inviável p/ Linux-first) vs. **Referência conceitual** (`UsagePace`, `ProviderStatusFetcher`, `CostProvenance`) | MIT + terceiros distintos | **5/5** (fork) / **2/5** (ref.) | **5/5** (fork) | **4/5** | **5/5** (fork) | **Proibitivo no fork (19/20) / Baixo na ref. (8/20)** | Excelente fonte de design (`UsagePace`, Statuspage, `CostProvenance`); inviável como base por Swift/macOS-first, Qt no Linux e inventário pendente do SDK estático. |
| **`LockedinLabs-AI/agent-console`** | **Referência conceitual exclusiva** | Indisponível (404) | — | — | — | — | **Inaplicável p/ código** | Repositório indisponível (HTTP 404); manter apenas os princípios de "números honestos" e privacidade local-first. |

---

## 8. Mapa: O Que Já Está Resolvido vs. Reaproveitável vs. Lacunas Reais

1. **Já resolvido de forma madura no ecossistema (evitar reinventar):**
   - Leitura offline de tokens e estimativa de custo API-equivalente nos 4 agentes alvo (`ccusage` v20.1.2, MIT).
   - Coleta nativa de franquias para Codex (`codex app-server`), Antigravity (`agy usage --json`), Claude Code ativo (statusline) e OpenCode Go (API bearer) — **já resolvido na baseline**.
   - Polling de disponibilidade oficial de provedores via Atlassian Statuspage `/api/v2/status.json` e `/api/v2/summary.json` (padrão trivial e estável, validado no `CodexBar`).
   - Catálogos abertos de preços/modelos (`models.dev`, LiteLLM).

2. **Componentes e padrões concretamente reaproveitáveis:**
   - **Execução direta:** `ccusage --json --offline` (ou leitura equivalente de JSONL/SQLite) para consumo de tokens e shadow cost.
   - **Incorporação/refatoração:** os 4 coletores nativos da baseline + armazenamento local com permissões restritivas e escrita atômica.
   - **Padrões de engenharia:** deduplicação hierárquica (`openusage/internal/telemetry/dedup.go`), leitura incremental por watermark de `opencode.db` (`openusage`), *schema drift check* (`clanker-usage/shapes.py`), cálculo de *pace* (`CodexBar/UsagePace.swift`) e tipagem de procedência de custo (`CodexBar/CostProvenance.swift`).

3. **Lacunas efetivas que exigem desenvolvimento próprio no METREO:**
   - **Motor de correlação unificada das 4 dimensões** (franquias + tokens/custos + sessões + disponibilidade/incidentes) numa mesma linha do tempo com separação rigorosa entre *quota*, *custo estimado* e *faturamento efetivo*.
   - **Reconciliação multi-fonte anti-duplicação** entre coletores nativos da baseline, logs locais (JSONL/SQLite) e receptor **OTLP opcional** (para capturar chamadas fora do transcript no Claude Code/Codex sem dupla contabilização).
   - **Camada de inteligência acionável:** projeção de esgotamento de janelas (*pace*), detecção de desperdício/loops/anomalias e correlação de degradação observada localmente com incidentes externos (Statuspage).
   - **Experiência unificada e leve em Linux-first** (sem exigir Qt, PTY residente do `agy` nem extração invasiva de cookies de navegador).

---

## 9. Avaliação das Alternativas A, B e C — Recomendação Preliminar

| Critério | Alternativa A — Evoluir a Baseline | Alternativa B — Adotar Projeto Open-Source como Base | Alternativa C — Composição Modular (Baseline + Componentes + Lacunas) |
|---|---|---|---|
| **Preserva os 4 coletores nativos da baseline** | **Sim** (100%) | **Não** (`openusage` usa cookies/statusline AGY; `quota` usa `wham/usage`/keyring; `CodexBar` usa PTY residente) | **Sim** (núcleo de franquias ancorado nos 4 coletores nativos) |
| **Cobertura das 4 dimensões do METREO** | Baixa no curto prazo (exige construir tokens, custos, sessões e Statuspage do zero) | Parcial e assimétrica (`openusage` não tem Statuspage nem OTel; `CodexBar` é Swift/macOS-first; `quota`/`clanker-usage` só têm franquias; `ccusage` não tem franquias) | **Objetivo futuro incremental** *(não é capacidade já implementada; exige integração via PoC de tokens/custos + construção de correlação, sessões, Statuspage e OTel)* |
| **Custo operacional e simplicidade** | Muito baixo | Alto (`openusage`: daemon+CGO+cookies; `CodexBar`: Swift+Qt+PTY) | **Controlável** (começa leve sem daemon obrigatório; evolui sob demanda) |
| **Risco de upstream / licenciamento** | Mínimo (código próprio) | **Alto** (evidenciado pela indisponibilidade HTTP 404 do `agent-console` — causa desconhecida —, `internal/` do `openusage` e SDK Linux do `CodexBar`) | **Baixo** (desacoplamento por contratos internos; nenhum componente externo controla o núcleo) |
| **Esforço total estimado até MVP das 4 dimensões** | **Alto** (reescrever parsers de 4 harnesses + pricing + correlação) | **Alto a Proibitivo** (adaptar stack/arquitetura alheia + manter fork de dezenas de provedores irrelevantes) | **Moderado** (reaproveita o que já funciona e concentra engenharia própria apenas no diferencial do METREO) |

### 9.1 Recomendação Preliminar

> **Recomendação preliminar fundamentada nas evidências: Alternativa C (Composição Modular).**

**Justificativa objetiva:**
1. **Descarta-se a Alternativa B** porque **nenhum** dos 6 projetos reúne simultaneamente: (i) mecanismos nativos não invasivos para os 4 harnesses alvo, (ii) cobertura das 4 dimensões (franquias + tokens/custos + sessões + disponibilidade), (iii) baixa fricção operacional em Linux e (iv) baixo risco de upstream/licenciamento. Adotar `openusage` ou `CodexBar` como base imporia dívida estrutural de fork (38 a 100+ provedores, cookies/PTY/CGO/Qt), enquanto `agent-console` tornou-se 404 durante esta própria pesquisa.
2. **A Alternativa A isolada** é excelente apenas se o PRD reduzir o escopo para um monitor local de franquias (evolução direta do protótipo Python atual). Para o escopo completo do METREO (4 dimensões + correlação), evoluir a baseline do zero desperdiçaria esforço reimplementando parsers de logs locais e tabelas de preços já resolvidos com alta qualidade no ecossistema MIT (`ccusage` / `models.dev`).
3. **A Alternativa C combina o melhor das duas abordagens:** mantém os **4 coletores nativos da baseline** como fundação de franquias (com hardening imediato), integra por contrato desacoplado o que já está maduro (execução ou padrões de `ccusage` para tokens/shadow cost, APIs públicas de Statuspage para disponibilidade, padrões de deduplicação/pace/schema-drift) e concentra o desenvolvimento próprio exatamente nas **lacunas diferenciadoras** (correlação temporal, reconciliação anti-duplicação com OTel opcional, distinção semântica quota/custo/billing e inteligência de consumo).

### 9.2 Incertezas e Decisões Que Permanecem para o PRD
Esta pesquisa **não antecipa** decisões de produto nem trava stack final. Permanecem abertas para o PRD:
1. **Escopo do MVP (1 dimensão vs. 4 dimensões):** se o MVP focar apenas em franquias + ritmo (*pace*) + Statuspage, o núcleo da Alternativa C aproxima-se da Alternativa A; se incluir tokens/custos e correlação de sessões desde a v1, a integração com `ccusage` (ou parsers equivalentes) e OTLP entra na primeira entrega.
2. **Linguagem e superfície primária de entrega:** manter Python/Textual da baseline (menor atrito imediato) ou migrar o núcleo para Go/Rust (binário único sem venv/runtime) com CLI/JSON + TUI/Web/Tray — decisão que também define se `quota-core` (Rust/Apache-2.0) ou execução de binário (`ccusage`) é a melhor fronteira de integração.
3. **Política de fallback não oficial:** aceitar ou proibir coletores baseados em OAuth privado (`api/oauth/usage`) como fallback *opt-in* para ler franquia do Claude Code quando não houver sessão ativa.
4. **Retenção, privacidade e modo multi-máquina:** escopo 100% local-first (JSONL/SQLite local) ou suporte futuro a consolidação de equipe/hub, e política de retenção/anonimização.
5. **Licenciamento e distribuição do METREO:** confirmar compatibilidade da licença escolhida para o produto com eventual empacotamento de componentes MIT/Apache-2.0.

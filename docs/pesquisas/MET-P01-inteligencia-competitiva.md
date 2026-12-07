# MET-P01 — Inteligência Competitiva e Mapeamento Tecnológico para Concepção do METREO

| Campo | Valor |
|---|---|
| **Documento** | `MET-P01` |
| **Data** | 2026-12-06 (revisado e sanitizado em 2026-12-06 após `MET-P02`) |
| **Status** | Concluído (subsídio para elaboração do PRD; complementado por [MET-P02](MET-P02-engenharia-e-reaproveitamento.md)) |
| **Objetivo** | Mapear produtos e projetos open-source semelhantes ao METREO para fundamentar sua concepção e evitar duplicação de soluções existentes |
| **Ferramentas-alvo prioritárias** | Claude Code, OpenAI Codex CLI, Google Antigravity, OpenCode |
| **Dimensões analisadas** | Franquias e limites de utilização, tokens, custos, sessões, disponibilidade/degradação |

---

## 1. Escopo, Metodologia e Procedência das Fontes

Esta pesquisa combina duas frentes complementares, mantendo distinção explícita entre o levantamento inicial em curadoria interna de pesquisa tecnológica e a verificação direta em fontes públicas oficiais:

1. **Curadoria interna de pesquisa tecnológica (somente leitura):**
   - Varredura textual ampla em português e inglês (com e sem acento) em 1.166 fichas curadas cobrindo ferramentas-alvo (`claude code`, `codex`, `antigravity`, `opencode`) e capacidades (`quota`, `franquia`, `rate limit`, `usage`, `token`, `cost`/`custo`, `billing`, `session`/`sessão`, `observability`, `telemetry`, `availability`/`disponibilidade`, `notch`, `menu bar`, `dashboard`), com inspeção integral das fichas selecionadas.
   - A procedência interna detalhada das fichas consultadas é mantida fora dos documentos versionáveis por política de sanitização documental.
2. **Fontes públicas oficiais e ecossistema open-source:**
   - Verificação de repositórios públicos e documentação oficial de telemetria (Claude Code statusline e OpenTelemetry, OpenAI Codex CLI JSONL/`app-server`/OTel, OpenCode SQLite/CLI/Go API/plugins, mecanismos nativos e comunitários do Google Antigravity, plataformas de gateway/observabilidade LLM e APIs públicas de status de provedores).
   - A análise aprofundada em código-fonte de 6 repositórios prioritários e da baseline local consta em [MET-P02 — Engenharia, Código-Fonte e Reaproveitamento](MET-P02-engenharia-e-reaproveitamento.md).

---

## 2. Sumário Executivo — Achados que Mudam a Decisão

1. **O ecossistema já resolve partes relevantes do problema, com sobreposição crescente, mas ainda segmentado por arquitetura e dimensões.** Ferramentas recentes como `openusage`, `CodexBar`, `pinkpixel-dev/quota`, `clanker-usage` e `ccusage` (v20.1.2, reescrita em Rust) já cobrem múltiplos agentes, incluindo os quatro alvos prioritários em diferentes combinações. Contudo, conforme verificado em código-fonte no [MET-P02](MET-P02-engenharia-e-reaproveitamento.md), nenhuma das soluções inspecionadas reúne de forma leve e Linux-first: (i) mecanismos nativos não invasivos de franquia para os 4 harnesses, (ii) tokens/custos com distinção explícita de faturamento, (iii) sessões vivas e (iv) disponibilidade/degradação de provedores com ingestão OTLP opcional.
2. **Ler apenas logs locais (JSONL) cria pontos cegos em cenários específicos de uso.** Medições reportadas sobre o Claude Code indicam que chamadas internas em background — como `agent summary` (executado periodicamente em sessões com *fork subagents* em background) — **não são gravadas nos transcripts JSONL**, fazendo ferramentas puramente baseadas em arquivo local subestimarem o consumo em cerca de **6% a 20% nesse tipo de sessão** (não se tratando de erro uniforme sobre todo uso de JSONL). A exportação nativa via **OpenTelemetry (OTel)** — opt-in no Claude Code e no Codex CLI — expõe essas chamadas (`query_source`, tokens e cache), mas tanto sua cobertura efetiva quanto a reconciliação anti-duplicação com logs locais permanecem **questões sujeitas a validação empírica em PoC** (detalhado em [MET-P02](MET-P02-engenharia-e-reaproveitamento.md)).
3. **Monitorar franquias de assinatura exige distinguir mecanismos nativos de atalhos frágeis — e separar análise estática de estabilidade longitudinal.** Muitos projetos comunitários (`CodeNotch`, `CodexBar`, `openusage`, `quota`, `clanker-usage`) recorrem, em algum provedor, a cookies de navegador, endpoints privados não documentados, extração de segredos ou processos residentes em PTY. Por outro lado, existem mecanismos nativos estruturalmente mais limpos nas próprias CLIs — como **statusline do Claude Code**, **Codex App Server (`codex app-server --stdio`)**, **`agy usage --json`** no Google Antigravity e endpoints HTTP bearer no OpenCode Go (cuja estabilidade contratual, contudo, não é garantida por SLA público) — avaliados em [MET-P02](MET-P02-engenharia-e-reaproveitamento.md) distinguindo análise estática, evidência operacional pontual e estabilidade longitudinal ainda não comprovada.
4. **Google Antigravity e OpenCode vêm ganhando cobertura, mas com qualidade desigual entre projetos.** Enquanto `ccusage` v20.1.2 já lê bancos SQLite locais do Antigravity e do OpenCode para tokens/custos estimados, a coleta de franquias do Antigravity varia amplamente entre abordagens limpas (`agy usage --json` ou statusline documentada) e integrações frágeis (gRPC/ConnectRPC reverso, PTY residente ou extração de segredos do binário).
5. **Gateways enterprise (LiteLLM, Helicone, Langfuse) não substituem monitores locais de assinatura.** Eles brilham para chamadas via API key em aplicações e times, mas exigem redirecionar tráfego ou instrumentar SDKs e **não enxergam** limites de janela de 5h/semanal de planos por assinatura (Claude Pro/Max, ChatGPT Plus/Pro, planos Antigravity, OpenCode Go), salvo quando combinados com coletores locais.
6. **Princípio de "números honestos", privacidade local-first e resiliência a risco de upstream são requisitos de primeira classe.** Projetos de observabilidade local conquistam confiança ao manter prompts, código e caminhos de arquivo fora de serviços externos e ao distinguir explicitamente dado ausente/desconhecido de zero — além de separar *consumo de franquia*, *custo estimado (API-equivalente)* e *faturamento efetivo*. A indisponibilidade observada (HTTP 404, causa desconhecida) do repositório `LockedinLabs-AI/agent-console` verificada durante o [MET-P02](MET-P02-engenharia-e-reaproveitamento.md) reforça o risco de depender fortemente de projetos jovens como base única.

---

## 3. Taxonomia do Ecossistema e Matriz Comparativa

As soluções mapeadas dividem-se em cinco categorias funcionais (projetos inspecionados em código-fonte no [MET-P02](MET-P02-engenharia-e-reaproveitamento.md) estão marcados com `*`):

| Projeto / Produto | Origem | Ferramentas-Alvo | Dimensões Cobertas | Mecanismo de Coleta Principal | Formato / Licença |
|---|---|---|---|---|---|
| **CodeNotch** (`vinzdg/codenotch`) | Curadoria + Público | Claude Code, Codex, Cursor, Copilot, Antigravity (+~10) | Franquias/limites, status de sessão | Reuso de credenciais/caches/sessões locais dos agentes | Desktop notch (Swift / Rust+Tauri) · **MIT** |
| **CodexBar*** (`steipete/CodexBar`) | Público (código verificado) | 100+ provedores incl. Codex, Claude Code, Antigravity, OpenCode/Go | Franquias, ritmo (*pace*), tokens/custos locais, **Statuspage** | CLI/OAuth/cookies/Admin API, PTY `agy`, `opencode.db`, `/api/v2/status.json` | macOS menu bar / Linux CLI & Qt · **MIT** (+ terceiros distintos) |
| **openusage*** (`janekbaraniewski/openusage`) | Público (código verificado) | 38+ provedores incl. Claude Code, Codex, Antigravity, OpenCode | Franquias, tokens, custos estimados, sessões/telemetria | Daemon Go + SQLite, `codex app-server`, statusline AGY, cookies/OAuth, `opencode.db` | TUI + Daemon + Hub Docker (Go) · **MIT** |
| **quota*** (`pinkpixel-dev/quota`) | Público (código verificado) | Claude, Codex, Antigravity, OpenCode Go (+5) | Franquias/limites ao vivo | OAuth Claude, `wham/usage` Codex, keyring/Cloud Code AGY, `zen/go/v1/usage` | Lib Rust (`quota-core`) + CLI + Tauri 2 + VS Code · **Apache-2.0** |
| **clanker-usage*** (`wakamex/clanker-usage`) | Público (código verificado) | 11 provedores incl. Claude, Codex, Antigravity, OpenCode | Franquias/limites + detecção de *schema drift* | `codex app-server`, OAuth Claude, extração OAuth `agy`, OpenCode status | CLI + Daemon cache (Python 3.12 zero-dep) · **MIT** |
| **Claude-Code-Usage-Monitor** (`Maciek-roboblog/...`) | Público | Claude Code | Limites, tokens, custos, previsão de esgotamento | Logs locais de sessão + statusline rate limits | CLI / TUI (Python) · **MIT** |
| **Antigrative Dashboard** (`ATtacK030130/antigrative-dashboard`) | Curadoria | Google Antigravity | Tokens/s, TTFT, cache hit, janela de contexto, cota 5h/semanal + reset | Widget local acoplado ao app/IDE Antigravity + histórico local | Widget/App (JS/Python) · **MIT** |
| **Obsidian Prism** (`RMvdesi/obsidian-prism`) | Curadoria | Google Antigravity | Contexto (agente + subagentes), cota semanal, seleção de modelos | Interface alternativa sobre o app desktop Antigravity | App desktop (JS/WebGL2) · **GPL-3.0** |
| **antigravity-usage-monitor / antigravity-panel** | Público | Google Antigravity | Quotas por modelo (Gemini/Claude/GPT), contexto, timers de reset | Dual-fetch: gRPC/ConnectRPC local (`language_server`) + fallback Cloud Code API (OAuth local) | CLI / Extensão VS Code · **MIT** |
| **Agent Console*** (`LockedinLabs-AI/agent-console`) | Curadoria (404 em 2026-12-06) | Claude Code, Codex (+ OTel, Kong/LiteLLM) | Tokens, custo ($/h), burn rate, alertas, capacidade/reset | Referência conceitual (repositório indisponível no GitHub durante `MET-P02`) | Indisponível (HTTP 404) |
| **ccusage*** (`ccusage/ccusage` / `ryoppippi/ccusage`) | Curadoria + Público (código verificado) | 20 agentes incl. Claude Code, Codex, OpenCode, **Antigravity** | Tokens (input/output/cache), custos estimados (USD), sessões, blocos | Motor **Rust** (v20.1.2) lendo JSONL / SQLite locais + snapshots de preço | Binário nativo via `npx`/`bunx`/Nix (`--json`) · **MIT** |
| **opencode-stats / opencode-token-monitor / opencode-plugin-otel** | Público | OpenCode | Tokens (incl. reasoning/cache), custos, TPS/TTFT, heatmap, exportação OTel | Leitura direta do SQLite local do OpenCode (`opencode.db`) + plugins nativos | TUI (Rust/Ratatui) / Plugins TS · **MIT** |
| **Coucou** (`Louis-CFM/coucou`) | Curadoria | Claude Code, Codex, Cursor, Gemini CLI, Antigravity, OpenCode | Sessões ao vivo, aprovação de permissões, notificações | Hooks (`nb-hook` via Unix socket) + pollers leves + Keychain local | Notch/Overlay (Swift / Tauri 2) · **MIT** (código) |
| **What's my agent doing** (`Charonyuu/whatsmyagentdoing`) | Curadoria | Claude Code, Codex, Gemini CLI | Estado ao vivo de sessões (pensando, rodando, esperando, erro) | Leitura local de estado/sessões em Node.js zero-dep | Dashboard local 2D/3D/lista (JS) · **MIT** |
| **Agent Standup / Agent Theater / Habblaud / Token TV** | Curadoria | Claude Code, Codex (+ Mistral Vibe) | Atividade de sessões, handoffs, detecção de agente travado, limites (Token TV) | Parsing de logs locais de sessão (e Wi-Fi para display externo no Token TV) | Extensão VS Code / Web / Python · **MIT** (exceto Theater: `NOASSERTION`) |
| **Magpie** (`yetone/magpie`) | Curadoria | 12 agentes (Claude Code, Codex, OpenCode, Gemini CLI, etc.) | Roteamento/troca de modelos, catálogo unificado (`models.dev`), perfis | Gateway loopback (`127.0.0.1:3425`) + edição atômica de configs + reuso de logins | Menu bar / TUI / CLI (Go + Wails) · **MIT** |
| **AI Manager** (`OnlistTeam/ai-manager`) | Curadoria | 10 CLIs (Claude Code, Codex, Gemini CLI, OpenCode, etc.) | Inventário de CLIs, endpoints, teste de conexão, busca de sessões | Detecção local de CLIs + gerenciadores de pacotes + leitura de sessões | App desktop (Rust) · **AGPL-3.0** |
| **T3 Code** (`pingdotgg/t3code`) | Curadoria | Claude Code, Codex | Controle de sessões, múltiplas contas, permissões | Servidor local conectado aos agentes logados | Web / Desktop / Mobile (TS) · **MIT** |
| **FreeLLMAPI** | Curadoria | Qualquer cliente compatível com OpenAI (Claude Code, Codex, Cursor) | Agregação de cotas gratuitas (~28 provedores), saúde e failover | Proxy/roteador self-hosted com chave única e failover por limite/saúde | Docker self-hosted · **Open-source** |
| **safeagents** (`huggingface/safeagents`) | Curadoria | 13 agentes (incl. Claude Code, OpenCode) | Monitoramento e bloqueio de *tool calls* em tempo real + auditoria | Proxy local via alteração de base URL (OpenAI/Anthropic) + regras/plugins | Proxy CLI (Python) · **Open-source** |
| **LiteLLM / Helicone / Langfuse** | Público | APIs de LLMs (100+ provedores) e apps instrumentados | Tokens, custos, orçamentos por chave/time, latência, traces profundos | Gateway/Proxy HTTP (LiteLLM, Helicone) ou SDK/OTel (Langfuse) | Self-hosted / Cloud · **Apache-2.0 / MIT** |
| **ai-status-hub / OpenStatus / Gatus** | Público | Provedores (Anthropic, OpenAI, Google/Gemini, AWS, etc.) | Disponibilidade (uptime, incidentes, degradação por componente) | Polling de APIs JSON públicas (Atlassian Statuspage `/api/v2/summary.json`, etc.) | Web/JSON API/Go/TS · **MIT / Apache-2.0 / AGPL-3.0** |
| **livenerf** (`ninjahawk/livenerf`) | Curadoria | Claude Code (extensível) | Detecção estatística de degradação/drift de modelo pós-lançamento | Benchmark diário hermético sobre framework Inspect + braço de controle | CLI/Cron (Python) · **MIT** |

---

## 4. Análise Detalhada dos Principais Referenciais

### 4.1 Monitores de Franquia e Limites de Assinatura

- **CodeNotch (`vinzdg/codenotch`)** — *Curadoria interna e fontes públicas.*
  - **O que faz:** exibe um notch discreto na borda da tela com anéis de preenchimento mostrando o consumo do limite de uso de ~15 assistentes (Claude Code, Codex, Cursor, Copilot, Antigravity, entre outros), além de alertas sonoros/visuais quando sessões terminam ou pedem atenção.
  - **Mecanismo:** reaproveita credenciais, caches e sessões locais já autenticadas das ferramentas instaladas.
  - **Diferencial:** altíssima ergonomia passiva (zero troca de contexto) e ampla cobertura multi-ferramenta sob licença MIT.
  - **Limitações:** foco visual imediato (barra/notch); não substitui histórico analítico profundo, atribuição de custo por projeto, observabilidade de equipe ou correlação com disponibilidade de provedores.

- **CodexBar (`steipete/CodexBar`)** — *Código-fonte verificado em [MET-P02](MET-P02-engenharia-e-reaproveitamento.md).*
  - **O que faz:** utilitário de barra de menu (macOS) + CLI/desktop Linux que cobre 100+ provedores com janelas rolantes (5h/semanal), indicador de ritmo (*pace analysis*), escaneamento local de tokens/custos com procedência (`CostProvenance`) e status de provedores (`/api/v2/status.json`).
  - **Diferencial:** maior amplitude funcional entre os monitores de barra, especialmente *pace analysis* e integração de Statuspage.
  - **Limitações:** stack Swift macOS-first, desktop Linux dependente de Qt, processo `agy` residente em PTY para Antigravity, ausência de ingestão OTLP e inventário de licenças ainda incompleto para o SDK estático Linux.

- **openusage (`janekbaraniewski/openusage`), quota (`pinkpixel-dev/quota`) e clanker-usage (`wakamex/clanker-usage`)** — *Código-fonte verificado em [MET-P02](MET-P02-engenharia-e-reaproveitamento.md).*
  - **`openusage` (Go, MIT):** daemon residente com SQLite, deduplicação de eventos, TUI Bubbletea e hub multi-máquina opcional para 38+ provedores (incluindo os 4 alvos), porém sem Statuspage nem OTLP e com dependência de CGO e extração de cookies em parte dos coletores.
  - **`quota` (Rust/Tauri 2, Apache-2.0):** biblioteca `quota-core` limpa + CLI + tray + extensão VS Code focados exclusivamente em franquias ao vivo (sem tokens, custos, histórico ou Statuspage).
  - **`clanker-usage` (Python 3.12 zero-dep, MIT):** CLI/daemon de franquias com um padrão valioso de detecção de *schema drift* (`shapes.py`), mas maturidade inicial (1★) e manipulação invasiva de credenciais de terceiros.

- **Antigrative Dashboard (`ATtacK030130/antigrative-dashboard`) e Obsidian Prism (`RMvdesi/obsidian-prism`)** — *Curadoria interna.*
  - **O que fazem:** cobrem especificamente o **Google Antigravity**. O *Antigrative Dashboard* (MIT) foca em métricas técnicas (tokens/s, TTFT, cache hit rate, janela de contexto, cota de 5h e semanal com countdown e histórico local). O *Obsidian Prism* (GPL-3.0) substitui a UI de seleção de modelos e separa tokens do agente principal, subagentes e cota semanal.
  - **Complemento público (`antigravity-usage-monitor`, `antigravity-panel`, `antigravity-client`):** documentam o padrão comunitário de descoberta da porta local do `language_server` + gRPC/ConnectRPC reverso com fallback Cloud Code API — abordagem significativamente mais frágil que a CLI nativa `agy usage --json` avaliada em [MET-P02](MET-P02-engenharia-e-reaproveitamento.md).

### 4.2 Observabilidade Local-First de Tokens, Custos e Sessões

- **Agent Console (`LockedinLabs-AI/agent-console`)** — *Curadoria interna; repositório retornou HTTP 404 na verificação de 2026-12-06/07 ([MET-P02](MET-P02-engenharia-e-reaproveitamento.md)).*
  - **Contribuição conceitual preservada:** painel local-first (com hub opcional) que popularizou o princípio de **"números honestos"** (máquina offline não vira zero; dado ausente é marcado como desconhecido), privacidade estrita (prompts e caminhos não saem da máquina), separação de tokens de cache e alertas comportamentais (loop de ferramenta, pico de gasto, gasto sem progresso).
  - **Limitação crítica verificada:** por estar indisponível no GitHub (0 repositórios públicos na organização), não pode ser auditado em código-fonte nem adotado como dependência ou base.

- **ccusage (`ccusage/ccusage`, redirecionamento de `ryoppippi/ccusage`)** — *Código-fonte verificado em [MET-P02](MET-P02-engenharia-e-reaproveitamento.md).*
  - **O que faz:** CLI referência do ecossistema (MIT), atualmente reescrita em **Rust** (v20.1.2) com wrapper npm/Nix, consolidando tokens, sessões e **custos estimados (API-equivalente em USD)** a partir de logs locais de **20 agentes**, incluindo **Claude Code, Codex, OpenCode e Antigravity**.
  - **Diferencial:** execução instantânea com saída `--json` e `--offline`, snapshots de preço embutidos (`models.dev`/LiteLLM) e deduplicação de registros locais.
  - **Limitações:** não monitora franquias de assinatura, não monitora sessões vivas nem Statuspage, não ingere OTLP (portanto não captura chamadas internas fora do transcript, como `agent summary` em subagentes em background do Claude Code) e inclui ping anônimo opt-out que precisa ser desabilitado em uso estritamente offline.

- **Ecossistema nativo do OpenCode (`opencode stats`, `opencode-stats`, `opencode-token-monitor`, `opencode-plugin-otel`)** — *Fontes públicas + curadoria (`anomalyco/opencode-rune`).*
  - **O que faz:** o próprio OpenCode oferece `opencode stats` e armazena histórico estruturado em **SQLite local** (`~/.local/share/opencode/opencode.db`), permitindo dashboards TUI, métricas de TPS/TTFT e exportadores OTLP/gRPC via plugin.
  - **Observação:** a evolução para `opencode-rune` em Rust reforça a necessidade de acompanhar mudanças de schema no banco local do OpenCode.

### 4.3 Monitores de Sessão, Orquestradores e Roteadores Adjacentes

- **Coucou (`Louis-CFM/coucou`), What's my agent doing (`Charonyuu/whatsmyagentdoing`), Agent Standup (`Atoll92/agent-standup`), Agent Theater (`tarqmamdouh/agent-theater`), Habblaud (`marmottajr/habblaud`) e Token TV (`click6067-ship-it/token-tv`)** — *Curadoria interna.*
  - **Contribuição para o METREO:** demonstram demanda real por **visibilidade de estado operacional de sessões paralelas** (pensando, executando, aguardando aprovação humana, travado em erro, handoffs entre subagentes) e validam dois padrões técnicos importantes: **hooks via Unix socket** (`Coucou`) e **leitura passiva de logs locais sem chamadas extras a LLM** (`Agent Standup`).
- **Magpie (`yetone/magpie`) e AI Manager (`OnlistTeam/ai-manager`)** — *Curadoria interna.*
  - **Contribuição para o METREO:** provam o valor da **descoberta automática dos agentes instalados na máquina** e uso do catálogo aberto **`models.dev`** para metadados de modelos (`Magpie`).
- **FreeLLMAPI e safeagents (`huggingface/safeagents`)** — *Curadoria interna.*
  - **Contribuição para o METREO:** mostram o potencial e os limites de **proxies locais por troca de base URL** — baixa latência (~5–20 ms no `safeagents`), visibilidade de requisições/tool calls e failover por cota/saúde (`FreeLLMAPI`), mas inadequados quando o objetivo é apenas observar assinaturas nativas sem interferir no caminho crítico ou quando provedores bloqueiam proxy de login OAuth.
- **Otimizadores de custo (`microsoft/TokenEconomizer`, `hazemdawahi/fewer`)** — *Curadoria interna.*
  - **Contribuição para o METREO:** pertencem à camada de *ação/redução de consumo* (não de medição), mas apontam métricas diagnósticas úteis (ferramentas/MCPs carregados e não usados, saídas extensas inflando contexto, erros repetidos).

### 4.4 Disponibilidade de Provedores e Qualidade/Drift de Modelos

- **Agregadores de Status (`study8677/ai-status-hub`, `OpenStatus`, `Gatus`, `Upptime`)** — *Fontes públicas.*
  - Consomem endpoints JSON públicos (padrão Atlassian Statuspage `/api/v2/summary.json` e `/api/v2/status.json`) de Anthropic, OpenAI e outros provedores sem consumir tokens nem exigir API keys.
- **livenerf (`ninjahawk/livenerf`)** — *Curadoria interna.*
  - Introduz a dimensão de **disponibilidade qualitativa** (detecção estatística de drift/queda de tokens de saída com braço de controle). Embora rodar benchmarks diários seja caro para uso individual, correlacionar quedas locais de throughput/TTFT com incidentes de provedor é altamente diferenciador.

---

## 5. Mecanismos de Coleta por Ferramenta-Alvo

| Mecanismo de Coleta | Claude Code | Codex CLI | Google Antigravity | OpenCode | Pontos Fortes | Limitações e Riscos |
|---|---|---|---|---|---|---|
| **1. Contratos Nativos de Franquia (CLI / Statusline / API Bearer)** | **Statusline nativa** (`rate_limits` via stdin JSON) | **Nativo** (`codex app-server --stdio` → `account/rateLimits/read`) | **Nativo** (`agy usage --json`) | **API Bearer** (`opencode.ai/inference/go/v1/usage` ou `zen/go/v1/usage`) | Menor acoplamento em análise estática e evidência operacional na baseline ([MET-P02](MET-P02-engenharia-e-reaproveitamento.md)) | Cobrem apenas franquias/resets; estabilidade longitudinal ainda não comprovada; rotas do OpenCode Go sem SLA público; statusline do Claude só atualiza durante sessão ativa |
| **2. Logs / Bancos Locais (JSONL / SQLite)** | Transcripts JSONL locais | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` | Bancos locais `.gemini/antigravity*/conversations/*.db` | SQLite (`~/.local/share/opencode/opencode.db`) | Zero configuração, offline, histórico retroativo, privacidade total | Ponto cego em chamadas fora do transcript (ex.: ~6%–20% de `agent summary` em sessões Claude com subagentes em background); schema interno pode mudar |
| **3. OpenTelemetry (OTLP) Nativo** | **Nativo opt-in** (`CLAUDE_CODE_ENABLE_TELEMETRY=1`; redação de prompts padrão) | **Nativo opt-in** (`~/.codex/config.toml`; `codex.turn.token_usage`) | Não documentado nativamente | Via plugins comunitários (`opencode-plugin-otel`) | Padrão aberto, captura chamadas em background (`query_source`), pronto para times | Opt-in (exige configuração); **não informa saldo de franquia**; risco de dupla contabilização se somado sem deduplicação a logs locais |
| **4. Hooks de Ciclo de Vida / IPC Local** | Hooks nativos (`~/.claude/settings.json` → Unix socket/script) | Limitado / via wrappers ou logs | Statusline / plugins locais | Plugins nativos de ciclo de vida | Latência sub-segundo para estado vivo de sessão (rodando, aguardando aprovação, erro) | Não fornece histórico retroativo nem franquia de conta |
| **5. Introspecção / Cookies / OAuth Privado (Fallback não oficial)** | `api/oauth/usage` / cookies desktop | `chatgpt.com/backend-api/wham/usage` | `language_server` gRPC reverso / PTY `agy` / Cloud Code OAuth | Scraping RPC de console web (`seroval`) | Permite consultar franquia mesmo sem sessão aberta (ex.: Claude fechado) | Frágil a mudanças internas, WAF/Cloudflare, expiração e riscos de segurança; **não deve substituir mecanismos nativos estáveis** |
| **6. Proxy / Gateway HTTP Local** | Possível (base URL / API key; limitado em assinatura) | Possível (base URL / API key) | Limitado (backend próprio) | **Nativo/Fácil** (multi-provedor via base URL) | Visão completa de payloads, latência, erros HTTP 429/5xx e failover | Intrusivo (entra no caminho crítico); não enxerga saldo de franquia externa |

### Alerta Técnico Crítico: Sobreposição, Deduplicação e Semântica de Custos
Nenhum mecanismo isolado cobre todas as dimensões do METREO, mas combinar fontes sem governança gera **dupla contabilização** (OTLP + JSONL para o mesmo turno) e **confusão semântica** entre *consumo de franquia*, *custo estimado (API-equivalente)* e *faturamento efetivo*. Os requisitos técnicos de reconciliação e deduplicação são aprofundados em [MET-P02](MET-P02-engenharia-e-reaproveitamento.md).

---

## 6. Oportunidades de Reaproveitamento Tecnológico

Para evitar desenvolver o que já existe (respeitando compatibilidade de licenças verificadas):

### 6.1 Adotar ou Integrar Diretamente (Padrões e Catálogos Abertos)
- **Mecanismos nativos da baseline** (`claude` statusline, `codex app-server`, `agy usage --json`, OpenCode Go API) como base estável de franquias.
- **OpenTelemetry (OTLP) como interface opcional de ingestão:** reaproveitar sinais nativos de Claude Code e Codex CLI (e plugins OTel do OpenCode) com reconciliação anti-duplicação.
- **Formato Prometheus (`/metrics`) e exportação JSON:** interoperabilidade com Grafana, scripts e ferramentas existentes.
- **Catálogos abertos de preços e capacidades de modelos:** reutilizar bases mantidas pela comunidade (`models.dev`, LiteLLM) mantendo explícito que valores calculados são *custo estimado*.
- **APIs públicas de Statuspage (`/api/v2/summary.json` / `status.json`):** disponibilidade de provedores sem gastar tokens em health checks sintéticos.

### 6.2 Reaproveitar Ferramentas, Padrões ou Bibliotecas Permissivas (MIT / Apache-2.0)
- **Execução ou padrões do `ccusage` v20.1.2 (MIT) — candidata sujeita a PoC:** candidata para cobertura de tokens e shadow cost nos 4 harnesses alvo (Claude, Codex, OpenCode, Antigravity) com `--json --offline`, pendente de prova de conceito quanto a schema JSON, desempenho e desabilitação de telemetria.
- **Padrões de engenharia validados em código ([MET-P02](MET-P02-engenharia-e-reaproveitamento.md)):** deduplicação hierárquica e watermark incremental de `opencode.db` (`openusage`, MIT), *schema drift check* (`clanker-usage/shapes.py`, MIT), análise de ritmo *pace* e `CostProvenance` (`CodexBar`, MIT) e princípio de "números honestos".
- **Biblioteca `quota-core` (`pinkpixel-dev/quota`, Apache-2.0):** opção de dependência apenas caso o METREO adote Rust e necessite de fallback OAuth opcional.

### 6.3 Atenção a Licenças Copyleft e Componentes de Terceiros
- **`Obsidian Prism` (GPL-3.0)**, **`AI Manager` (AGPL-3.0)** e **`OpenStatus` (AGPL-3.0):** usar apenas como referência conceitual caso o METREO adote licença permissiva ou modelo comercial fechado.
- **`CodexBar` (núcleo MIT):** possui componentes de terceiros distintos (Qt no desktop Linux, QuickJS vendored e inventário pendente no SDK estático Linux); usar como referência conceitual ou execução isolada de CLI.
- **`Agent Theater` (`NOASSERTION`)** e **`Agent Console` (HTTP 404):** inviáveis para reuso de código.

---

## 7. Lacunas de Mercado e Subsídios para o PRD do METREO

### Onde o mercado já está bem atendido (evitar competir de frente)
- **Widgets puramente cosméticos ou mascotes de desktop** (`Coucou`, `Habblaud`, `Agent Theater`, `Token TV`).
- **CLIs puras de relatório tabular offline de tokens** (`ccusage` já é referência consolidada e gratuita).
- **Gateways enterprise de roteamento de APIs** (`LiteLLM`, `Helicone`) e **tracing profundo de aplicações LLM** (`Langfuse`).

### Lacunas reais onde o METREO pode se diferenciar
1. **Inteligência unificada das 4 dimensões em um só produto:** correlacionar, numa única linha do tempo, **franquia/limites + tokens/custos + sessões ativas + disponibilidade/incidentes dos provedores** — respondendo perguntas que hoje exigem ferramentas separadas.
2. **Conciliação multi-fonte com transparência de precisão e semântica:** cruzar coletores nativos, leitura passiva local (JSONL/SQLite) e telemetria OTel opt-in sem dupla contabilização, separando explicitamente *franquia*, *custo estimado* e *faturamento efetivo* e indicando o nível de confiança de cada métrica.
3. **Cobertura equilibrada, leve e Linux-first para o quarteto prioritário:** suporte consistente para **Claude Code, Codex, Antigravity e OpenCode** priorizando mecanismos nativos estáveis em vez de cookies/engenharia reversa.
4. **Camada de inteligência acionável:** projeção de esgotamento de janelas (*pace*), detecção de desperdício (loops, cache miss elevado, sobrecarga de contexto/MCPs, overhead de subagentes) e atribuição por projeto/repositório.
5. **Disponibilidade combinada (externa + observada localmente):** unir status oficial dos provedores (Statuspage) com sinais reais das sessões locais (latência/TTFT, erros 429/5xx, quedas anômalas de throughput).

### Decisões em aberto para o PRD (não antecipadas neste relatório)
- **Público-alvo inicial:** desenvolvedor individual (*local-first*) ou equipes de engenharia com consolidação multi-máquina (ou evolução em fases)?
- **Política de risco sobre fallbacks não oficiais:** restringir o núcleo a coletores nativos/estáveis ou permitir fallbacks OAuth/cookies como módulos opt-in com degradação graciosa?
- **Superfície primária de entrega e stack:** CLI/JSON + TUI, daemon/API local, tray ou dashboard web local?
- **Modelo de licenciamento e distribuição:** open-source permissivo, open-core ou produto independente comercial?

---

## 8. Registro de Fontes Públicas e Limitações da Pesquisa

### 8.1 Principais Repositórios e Fontes Públicas Referenciadas
- **Projetos inspecionados em código-fonte no [MET-P02](MET-P02-engenharia-e-reaproveitamento.md):**
  - `https://github.com/janekbaraniewski/openusage`
  - `https://github.com/pinkpixel-dev/quota`
  - `https://github.com/wakamex/clanker-usage`
  - `https://github.com/steipete/CodexBar`
  - `https://github.com/ccusage/ccusage` (redirecionamento de `https://github.com/ryoppippi/ccusage`)
  - `https://github.com/LockedinLabs-AI/agent-console` *(retornou HTTP 404 em 2026-12-06/07)*
- **Projetos adjacentes e de referência conceitual:**
  - Monitores de franquia/sessão: `vinzdg/codenotch`, `Maciek-roboblog/Claude-Code-Usage-Monitor`, `ATtacK030130/antigrative-dashboard`, `RMvdesi/obsidian-prism`, `Louis-CFM/coucou`, `Charonyuu/whatsmyagentdoing`, `Atoll92/agent-standup`, `tarqmamdouh/agent-theater`, `marmottajr/habblaud`, `click6067-ship-it/token-tv`.
  - Roteamento/gestão/otimização/drift: `yetone/magpie`, `OnlistTeam/ai-manager`, `pingdotgg/t3code`, `huggingface/safeagents`, `microsoft/TokenEconomizer`, `ninjahawk/livenerf`, `anomalyco/opencode-rune`.
  - Telemetria oficial e ecossistema: documentação OpenTelemetry do Claude Code (`CLAUDE_CODE_ENABLE_TELEMETRY`), especificação de sessões e OTLP do OpenAI Codex CLI, `opencode stats` / `opencode.db` / `DEVtheOPS/opencode-plugin-otel`, documentação de statusline e CLI `agy` do Google Antigravity.
  - Gateways e disponibilidade: LiteLLM (Apache-2.0), Helicone (Apache-2.0), Langfuse (MIT core), `study8677/ai-status-hub`, `openstatusHQ/openstatus` (AGPL-3.0), `TwiN/gatus`, `upptime/upptime` e APIs Atlassian Statuspage (`/api/v2/summary.json`, `/api/v2/status.json`).

### 8.2 Limitações Registradas
- Projetos não inspecionados em código-fonte nesta fase (fora dos 6 alvos do [MET-P02](MET-P02-engenharia-e-reaproveitamento.md)) baseiam-se em curadoria técnica e documentação pública e devem ter contratos/licenças revalidados antes de qualquer adoção direta.
- Como evidenciado pela indisponibilidade de `LockedinLabs-AI/agent-console` e pela reescrita do `ccusage` para Rust, o ecossistema de monitoramento de coding agents muda em alta velocidade; decisões definitivas de integração devem ser confirmadas na especificação técnica pós-PRD.

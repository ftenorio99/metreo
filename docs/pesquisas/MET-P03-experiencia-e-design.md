# MET-P03 — Pesquisa Complementar de Experiência de Utilização e Design de Produto

| Campo | Valor |
|---|---|
| **Documento** | `MET-P03` |
| **Data** | 2026-12-06 |
| **Status** | Concluído (subsídio de UX e design de produto para elaboração do PRD) |
| **Predecessores** | [MET-P01](MET-P01-inteligencia-competitiva.md) · [MET-P02](MET-P02-engenharia-e-reaproveitamento.md) |
| **Objetivo** | Investigar padrões de UX, superfícies de interface, ergonomia, acessibilidade, adequação ao Linux (Ubuntu/GNOME) e utilidade cotidiana para desenvolvedores multi-harness |
| **Ferramentas-alvo prioritárias** | Claude Code, OpenAI Codex CLI, Google Antigravity, OpenCode |

---

## 1. Escopo, Metodologia e Referências Visuais Públicas Verificáveis

Esta pesquisa cruza três fontes de evidência em modo estritamente somente leitura (sem instalar ou executar software de terceiros):
1. **Baseline local do Resource Monitor** (`fabrica-monitor.py`, layout responsivo Textual em grade 2→1 coluna e modos `compact`/`narrow`).
2. **Curadoria interna de pesquisa tecnológica** (varredura em 1.168 fichas curadas por padrões de TUI, system tray, menu bar, overlays Wayland, monitores de recursos e orquestradores multi-agente, adicionando referenciais de UX como `Herdr Desktop`, `gputaskman`, `HaloBattery`, `ftop`, `shoji-bar-4` e `agweb`; a procedência interna detalhada permanece exclusivamente em artefato local fora deste repositório).
3. **Fontes públicas verificáveis:** documentação oficial do GNOME HIG / Mutter Wayland / Ubuntu AppIndicators e ativos visuais públicos (screenshots/READMEs) dos projetos estudados.

### 1.1 Referências Visuais Públicas Verificadas

| Projeto | Superfície Principal | Referência Visual Pública Verificada | Padrão de UX em Destaque |
|---|---|---|---|
| **`openusage`** (`12425bdf`) | TUI Bubbletea + barra `tmux` | [dashboard.png](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/assets/dashboard.png) · [sidebyside.png](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/assets/sidebyside.png) · [tmux-ccode.png](https://github.com/janekbaraniewski/openusage/blob/12425bdfb873558b7fb0472b7026380efb026afa/assets/tmux-ccode.png) | Combinação de painel analítico em TUI com indicador ambiental compacto no `tmux` |
| **`pinkpixel-dev/quota`** (`ac660bd3`) | App Tray Tauri 2 + VS Code + CLI | [default_dashboard.png](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/screenshots/default_dashboard.png) · [compact_dashboard.png](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/screenshots/compact_dashboard.png) · [list_dashboard.png](https://github.com/pinkpixel-dev/quota/blob/ac660bd3caf9eaf4fc9b22d7ca03f16e33bd730e/screenshots/list_dashboard.png) | Alternância explícita entre densidades de visualização (*default*, *compact*, *list*) |
| **`CodexBar`** (`fb5adb1a`) | Menu bar macOS + Linux Qt 6 / CLI | [codexbar.png](https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/docs/codexbar.png) | Popover denso por provedor com barras duplas (sessão/semanal), *pace* e badge de Statuspage |
| **`ccusage`** (`6ba68ce3`) | CLI tabular (`--json` / terminal) | [screenshot.png](https://github.com/ccusage/ccusage/blob/6ba68ce36a6469ffddd79440373d8e8a61f1d1d6/docs/public/screenshot.png) | Tabelas diárias/mensais/por sessão de leitura imediata sem processos residentes |
| **`CodeNotch`** | Notch/overlay na borda da tela | [frame-124-hover-tooltip.png](https://github.com/vinzdg/codenotch/blob/main/docs/design/frame-124-hover-tooltip.png) | Anéis periféricos de consumo + revelação progressiva por *hover tooltip* |
| **`Coucou`** | Ilha/notch + hub de estatísticas | [demo.gif](https://github.com/Louis-CFM/coucou/blob/main/docs/media/demo.gif) · [hub-statistics.png](https://github.com/Louis-CFM/coucou/blob/main/docs/media/hub-statistics.png) | Máquina de estados compacta (`hidden → petit → home`) + aprovação rápida sem troca de janela |
| **`gputaskman`** | TUI Python/Textual (mesma stack da baseline) | [overview.png](https://github.com/shanselman/gputaskman/blob/main/docs/screenshots/overview.png) · [help.png](https://github.com/shanselman/gputaskman/blob/main/docs/screenshots/help.png) | TUI de alta legibilidade com gráficos históricos + ajuda embutida explicando **limites de introspecção** |
| **GNOME HIG** | Diretrizes oficiais Ubuntu/GNOME | [developer.gnome.org/hig](https://developer.gnome.org/hig/) | Padrões de contraste WCAG AA (≥ 4.5:1), notificações (`Gio.Notification`), acessibilidade e postura sobre tray |

---

## 2. Adequação ao Linux — Realidade Técnica do Ubuntu / GNOME (Wayland)

Qualquer decisão de interface para o METREO precisa respeitar as restrições reais do **Ubuntu Desktop com GNOME Shell em Wayland (compositor Mutter)** — ponto em que muitos concorrentes macOS-first falham ao portar para Linux:

1. **Overlays flutuantes e "notches" (`wlr-layer-shell` / `gtk-layer-shell`) NÃO funcionam no GNOME Mutter Wayland:**
   - Diferentemente de compositores `wlroots` (Sway/Hyprland) ou do `NSPanel` do macOS, o **Mutter rejeita deliberadamente o protocolo `zwlr_layer_shell_v1`** e o Wayland impede que clientes posicionem janelas em coordenadas absolutas na borda da tela.
   - Consequência direta: abordagens como a ilha flutuante do `Coucou` (via `gtk-layer-shell`) ou o notch de borda do `CodeNotch` **não são portáveis com fidelidade para Ubuntu/GNOME Wayland**.
2. **System Tray no Ubuntu/GNOME (`StatusNotifierItem` / `AppIndicator` via D-Bus):**
   - O GNOME puro (upstream) desencoraja ícones de bandeja legados e não exibe tray por padrão.
   - Contudo, o **Ubuntu Desktop** distribui e ativa por padrão a extensão **`ubuntu-appindicators` (`gnome-shell-extension-appindicator`)**, tornando ícones D-Bus `StatusNotifierItem` (SNI) totalmente funcionais na Top Bar em Wayland.
   - **Limitação crucial de UX do AppIndicator/SNI:** ele renderiza apenas **ícone + rótulo textual curto + menu nativo de itens** — **não suporta popovers gráficos ricos** (gráficos, cards interativos ou barras customizadas dentro do menu da Top Bar, como ocorre no `NSPopover` do macOS). Para análises detalhadas, o clique no menu precisa abrir ou focar uma janela companheira (TUI, app desktop ou dashboard web local).
3. **Extensão GNOME Shell (`PanelMenu.Button`):**
   - É o **único** mecanismo capaz de exibir barras de progresso, badges multi-harness e popover rico diretamente na Top Bar do GNOME Wayland.
   - **Trade-off:** escrita em GJS (JavaScript do GNOME Shell), acoplada à versão do GNOME Shell (quebra potencial a cada upgrade do Ubuntu) e não portável para KDE, Sway, macOS ou Windows.
4. **Notificações nativas (`Gio.Notification` / `libnotify` / `freedesktop.org`):**
   - Integram-se nativamente ao centro de notificações e ao modo *Não Perturbe* do Ubuntu/GNOME, sendo o canal adequado para alertas críticos (ex.: cota < 10%, bloqueio ordinário do Codex, incidente de provedor) sem poluir a tela permanentemente.
5. **TUI (`Textual` / `Bubbletea` / `Ratatui`), `tmux`/statusline e Dashboard Web Local (`localhost`):**
   - São **100% imunes** às restrições do Mutter/Wayland e a quebras entre versões do GNOME, funcionam igualmente bem em sessões locais, monitores HiDPI/múltiplos e **máquinas remotas via SSH** (cenário recorrente entre desenvolvedores multi-agente, destacado no `Herdr Desktop`).

---

## 3. Comparação das Alternativas de Superfície de Interface

| Superfície | Monitoramento Permanente (*Glanceability*) | Consulta Rápida (< 2s) | Análise Detalhada (Histórico / Modelos / Projetos) | Adequação Ubuntu/GNOME Wayland | Complexidade de Implementação (Estimativa) | Oportunidade de Reaproveitamento |
|---|---|---|---|---|---|---|
| **TUI dedicada** (ex.: baseline `Textual`, `openusage`, `gputaskman`) | Média (exige janela/painel de terminal aberto) | Alta (atalho/terminal sempre à mão) | Média-alta (tabelas, sparklines, filtros por teclado) | **Excelente** (Wayland/X11/SSH) | **Baixa** (evolução direta da baseline Python/Textual) | Alta (`fabrica-monitor.py`, `textual`/`rich`, padrões `gputaskman`) |
| **CLI + Statusline / `tmux`** (ex.: `ccusage`, `openusage tmux`) | Alta para usuários de terminal/`tmux`; nula fora do terminal | **Altíssima** (passiva na borda do terminal) | Baixa (apenas resumo/tabelas pontuais) | **Excelente** | **Muito baixa** (saída JSON/texto sobre o núcleo) | Alta (reaproveita formato de saída da baseline e `ccusage`) |
| **System Tray (`AppIndicator` / SNI)** (ex.: `HaloBattery`, `quota` tray) | **Altíssima** (Top Bar sempre visível no Ubuntu) | **Altíssima** (olhar no ícone/label + 1 clique no menu) | **Baixa** (menu nativo não comporta gráficos/tabelas ricas) | **Boa no Ubuntu** (depende de `ubuntu-appindicators`; oculto no GNOME vanilla) | **Baixa-média** (D-Bus SNI / `libayatana-appindicator` / `ksni`) | Média (padrão de anéis/limiares do `HaloBattery` e menu de resumo) |
| **Extensão GNOME Shell** (`PanelMenu.Button`) | **Altíssima** (integrada à Top Bar nativa) | **Altíssima** (popover rico em 1 clique) | Média (popover compacto; limitada para séries longas) | **Máxima no GNOME**, zero portabilidade fora dele | **Média-alta** (GJS + manutenção por versão do GNOME Shell) | Baixa (código específico do GNOME Shell; consome JSON do núcleo) |
| **Dashboard Web Local (`localhost`)** | Baixa sozinho (fica em aba de navegador ou PWA) | Média (Alt+Tab / atalho para janela/PWA) | **Excelente** (séries temporais, filtros, comparativos, drill-down por projeto/sessão) | **Excelente** (zero acoplamento ao compositor; funciona via SSH tunnel) | **Média** (HTTP local + frontend leve HTML/CSS/SVG ou biblioteca focada) | Alta (componentes web abertos, acessibilidade ARIA/zoom nativa) |
| **App Desktop nativo/híbrido** (GTK4/Libadwaita, Tauri 2, Qt 6) | Média (janela dedicada ou combinada com tray) | Média-alta (atalho global / tray → janela) | **Excelente** | GTK4: **Excelente**; Tauri 2: Boa (WebKitGTK); Qt 6: Média (visual destoante no GNOME) | **Alta** (empacotamento, ciclo de vida de janela, dependências nativas) | Média (`quota` em Tauri 2, mas exige Rust + WebKitGTK) |
| **Overlay / Notch flutuante** (`CodeNotch`, `Coucou`) | Altíssima no macOS | Altíssima no macOS | Baixa | **Inadequada** (`wlr-layer-shell` ausente no Mutter Wayland) | **Alta / Frágil** | Apenas referência conceitual (anéis, estados compactos) |

---

## 4. Padrões de Interação e Visualização por Dimensão

### 4.1 Monitoramento Permanente, Limites Simultâneos, Renovação e Ritmo (*Pace*)
Desenvolvedores que operam 4 harnesses em paralelo precisam responder em **menos de 2 segundos**: *"quais ferramentas têm folga agora e qual janela vai estourar antes do reset?"*.
- **Hierarquia visual de 2 níveis por harness:**
  1. **Indicador primário de gargalo:** destacar a **janela mais restritiva ativa** (menor % restante ou maior risco de esgotamento entre `5h`, `7d` e `30d`), evitando que o usuário precise escanear 10 barras iguais para achar o problema.
  2. **Detalhe de janelas simultâneas:** barras alinhadas horizontalmente com rótulo curto (`5h`, `7d`, `30d`), percentual restante (ou usado — **manter uma única convenção consistente em toda a UI**, como *restante* já adotada na baseline), **horário absoluto de renovação + contagem regressiva** (`07/12 03:00 · 04h12m`) e, quando houver múltiplos grupos no mesmo harness (ex.: Antigravity `Gemini` vs. `Claude 3p`, ou limites adicionais do Codex), agrupamento visual claro sob o mesmo cabeçalho.
- **Indicador de ritmo (*pace*):** inspirado no `CodexBar` (`UsagePace`), plotar um **marcador discreto de tempo decorrido da janela** sobre a mesma barra de consumo (ou delta qualitativo: *abaixo do ritmo*, *no ritmo*, *vai esgotar em ~1h40m antes do reset*). Isso transforma um número estático (`42% restante`) em decisão imediata.

### 4.2 Histórico, Comparação de Modelos, Tokens e Custos Estimados
- **Separação visual inequívoca das 3 grandezas (continuidade do MET-P02):**
  - **Franquia (% da janela):** barra de progresso + countdown de reset.
  - **Custo estimado (*shadow cost*):** sempre rotulado com prefixo/badge explícito (ex.: `~US$ 14,20 est. API`) e tooltip/nota indicando catálogo de origem (`models.dev`/LiteLLM) — nunca apresentado como fatura real.
  - **Faturamento efetivo:** exibido apenas quando oriundo de fonte de billing confirmada, com badge distinto (*faturado*).
- **Visualizações realmente úteis para análise histórica:**
  - *Heatmap* ou barras empilhadas diárias/semanais por harness e por modelo (identificando migração de gasto entre Opus/Sonnet/GPT/Gemini).
  - Decomposição de tokens em **input não-cacheado, cache read, cache write, output e reasoning** — essencial para diagnosticar baixa taxa de *cache hit* (um dos maiores multiplicadores invisíveis de consumo em sessões longas).
  - *Sparklines* compactas de consumo por janela (como no `gputaskman`) para detectar picos anômalos sem exigir gráficos pesados na tela principal.

### 4.3 Sessões Ativas e Atribuição por Projeto
- **Lista enxuta de sessões ativas/recentes:** exibir apenas sinais acionáveis: **harness + repositório/diretório (basename) + estado operacional** (*ativo*, *aguardando aprovação*, *ocioso*, *erro/travado*) + duração + tokens/custo estimado da sessão. Evitar mascotes/animações contínuas (`Coucou`, `Habblaud`, `Agent Theater`), que aumentam distração sem melhorar a tomada de decisão.
- **Atribuição por projeto/repositório:** cruzar o diretório de trabalho (`cwd` / raiz Git) registrado nos logs locais de Claude Code, Codex, OpenCode e Antigravity para responder *"quanto da minha semana/franquia foi gasto no projeto X vs. projeto Y?"*, com modo de **anonimização/apresentação** (ocultar nomes de repositórios/caminhos ao compartilhar tela, padrão conceitual preservado do `Agent Console`).

### 4.4 Alertas, Disponibilidade dos Provedores e Apoio à Decisão
- **Alertas orientados a ação (sem fadiga):**
  - Limiares configuráveis com histerese (evitar disparo repetido no mesmo ciclo de janela), usando notificações nativas (`Gio.Notification`) apenas em transições relevantes: **alerta (ex.: ≤ 20% restante ou *pace* indicando esgotamento antes do reset)**, **crítico (≤ 10% ou bloqueio ordinário)**, **renovação concluída (janela resetada — útil para retomar trabalho pausado)** e **incidente externo de provedor**.
  - Mensagens transitórias internas devem usar *toasts* leves, não popups modais.
- **Disponibilidade combinada (Statuspage + sinal local):**
  - Exibir um indicador discreto de saúde por provedor (Anthropic, OpenAI, Google, OpenCode) ao lado do card do harness, mostrando *Operacional* de forma neutra (sem poluição verde excessiva) e destacando apenas **Degradação / Incidente** com link direto para a página oficial de status.
  - Quando uma sessão local apresentar erros `429`/`5xx` ou timeouts simultâneos a um incidente oficial, sinalizar a correlação (*"Provedor com incidente ativo — lentidão pode não ser da sua franquia"*).

### 4.5 Representação Visual de Dados Antigos, Desconhecidos, Estimados ou Indisponíveis
Seguindo o princípio de **"números honestos"** e a transparência de introspecção observada no `gputaskman` (`help.png`), a interface deve codificar estados epistemológicos com **forma + rótulo textual + cor** (nunca apenas cor):

| Estado do Dado | O que NUNCA fazer | Padrão Visual Recomendado |
|---|---|---|
| **Válido e atual** | — | Valor normal + timestamp discreto da última coleta |
| **Antigo (*stale*)** (ex.: statusline do Claude > 180s sem sessão ativa) | Mostrar como atual ou apagar o último valor útil | Barra esmaecida/tracejada (`╌╌╌`) + badge explícito `antigo (14m)` + manutenção do último snapshot legível |
| **Desconhecido / Aguardando** (ex.: primeira execução sem sessão Claude) | Renderizar `0%` ou `100%` | Traço neutro (`—`) + rótulo `aguardando sessão` / `sem leitura` |
| **Estimado** (ex.: custo API-equivalente ou leitura parcial só de JSONL sem OTel) | Exibir como valor exato/faturado | Prefixo `~` + badge `est.` + indicador de fonte (`JSONL` vs. `OTel`) |
| **Indisponível / Erro de coletor** (ex.: CLI ausente, timeout, 401/404) | Falhar silenciosamente ou zerar métricas | Badge de alerta (`indisponível`) + motivo sanitizado em 1 linha (ex.: `chave ausente`, `timeout 30s`, `CLI não encontrada`) + ação sugerida |
| **Bloqueado / Esgotado** (ex.: `ordinaryUsageAllowed == false` no Codex ou `0%`) | Confundir com erro de rede | Badge crítico distinto (`bloqueado até 03:00`) com contagem regressiva destacada |

### 4.6 Ergonomia, Acessibilidade, Densidade de Informação e Carga Cognitiva
- **Densidade controlada (revelação progressiva):** inspirar-se na alternância *Compact / Default / Detail* do `pinkpixel-dev/quota` e no `ftop` ("mostrar apenas o que importa agora" na camada permanente, deixando tabelas e séries históricas para a camada de detalhe). Limitar a visão compacta a **3–4 métricas por harness** (nome, barra mais crítica, % + countdown, estado de saúde/coletor).
- **Acessibilidade (alinhada ao GNOME HIG / WCAG AA):**
  - **Contraste ≥ 4.5:1** para texto e indicadores em temas claro e escuro, herdando tokens do sistema/terminal (evitando cores hardcoded incompatíveis com temas claros, corrigindo inclusive o fallback silencioso de cores observado na baseline).
  - **Independência de cor (daltonismo):** combinar cor semântica (verde/âmbar/vermelho) com **símbolo e texto** (`● OK`, `▲ Atenção`, `■ Crítico`, `◌ Antigo`, `✕ Erro`).
  - **Teclado-primeiro:** navegação integral por atalhos (`r` atualizar, `1–4` focar harness, `tab` alternar visão, `?` ajuda/limites de coleta, `q` sair) e suporte a leitores de tela (`accessible-name` / ARIA em superfícies gráficas/web).
  - **Calma visual:** respeitar a diretriz do GNOME HIG de **não animar nem redesenhar indicadores permanentes mais rápido que 1 Hz** (atualização de dados em 30–60s e UI de countdown em 15–60s).

---

## 5. Investigação de Arquitetura de Superfícies: Combinar Compacta + Detalhada?

A pesquisa avaliou três configurações possíveis de entrega visual, **sem impor nenhuma delas** (decisão para o PRD):

| Modelo | Descrição | Pontos Fortes | Pontos Fracos / Riscos | Quando Faz Mais Sentido |
|---|---|---|---|---|
| **Modelo 1 — Superfície Única Adaptativa** | Uma única interface (ex.: TUI evoluída com abas/modos *compacto* e *detalhado*, ou app desktop único) | Menor custo de manutenção (1 codebase de UI), consistência visual total, sem sincronização entre frontends | TUI única é fraca para gráficos históricos complexos; janela desktop única ocupa espaço na tela quando o usuário só quer monitoramento periférico | Se o PRD priorizar **simplicidade máxima e MVP rápido** em terminal ou janela única |
| **Modelo 2 — Dual: Compacta Permanente + Análise Detalhada** | Uma superfície ultraleve sempre visível (**AppIndicator/Tray no Ubuntu** e/ou **statusline `tmux`**) acoplada a uma superfície rica sob demanda (**Dashboard Web Local `localhost`** ou **TUI analítica**) servidas pelo mesmo motor/JSON local | Resolve a tensão central de UX: **zero poluição no cotidiano** (olhar de 1s na Top Bar ou `tmux`) + **profundidade real** quando preciso investigar histórico, modelos, projetos ou incidentes; sem depender de `wlr-layer-shell` nem de extensão GNOME frágil | Dois pontos de entrada para testar/empacotar (embora o indicador compacto seja mínimo — poucas centenas de linhas consumindo o mesmo snapshot JSON) | Se o PRD confirmar uso cotidiano contínuo em **Ubuntu/GNOME** combinado com análise de **tokens, custos, histórico e projetos** |
| **Modelo 3 — Núcleo Headless (CLI/JSON) + Superfícies Plugáveis** | Motor local expõe contrato estável (CLI `--json` + opcionalmente HTTP/socket local), permitindo acoplar TUI, AppIndicator, `tmux`, Web local ou até futura extensão GNOME de forma independente | Máxima longevidade arquitetural; permite lançar o MVP com 1 superfície (ex.: TUI ou CLI+Tray) e adicionar o Dashboard Web Local na fase 2 sem refatoração | Exige disciplina de contrato de dados desde o dia 1 | **Compatível tanto com o Modelo 1 quanto com o Modelo 2** — reduz risco de aprisionamento de UI |

**Conclusão da análise de combinação:** separar **núcleo de coleta/snapshot** da **camada de apresentação** permite validar primeiro uma superfície leve e, se o PRD aprovar a abordagem dual, combinar um **indicador permanente minimalista** (AppIndicator no Ubuntu e/ou `tmux` statusline) com uma **interface de análise detalhada sob demanda** (Dashboard Web Local ou TUI multi-visão) com baixo custo incremental.

---

## 6. Funcionalidades Realmente Úteis no Cotidiano Multi-Harness

A observação do fluxo real de desenvolvedores usando Claude Code, Codex, Antigravity e OpenCode simultaneamente (evidenciada em `Herdr Desktop`, `CodexBar`, `openusage`, `ccusage` e na baseline) separa o que gera valor diário do que é ruído:

### Alto Valor Diário (Candidatas Prioritárias para o PRD)
1. **Painel "Qual harness tem folga agora?":** visão comparativa imediata das 4 ferramentas ordenadas por disponibilidade de franquia + saúde do provedor, facilitando a troca de harness quando um entra em *rate limit* ou degradação.
2. **Projeção de esgotamento (*pace*) + alerta de renovação:** saber *antes* de iniciar uma tarefa longa se a janela de 5h vai acabar em 20 minutos — e receber notificação silenciosa quando a janela resetar.
3. **Detecção de anomalias de consumo:** destacar visualmente quedas bruscas de *cache hit*, sessões com consumo fora da curva ou loops de erro consumindo cota sem progresso.
4. **Visão por projeto/repositório:** responder quanto de tokens/custo estimado e sessões cada repositório consumiu na semana/mês.
5. **Diagnóstico honesto de coletores e saúde de provedores:** distinguir instantaneamente *"meu coletor está desatualizado/desconfigurado"* vs. *"minha franquia acabou"* vs. *"a Anthropic/OpenAI está com incidente no Statuspage"*.
6. **Saída estruturada (`--json`) e snippets prontos para statusline/`tmux`:** permite que desenvolvedores integrem o METREO ao próprio fluxo de terminal sem abrir outra janela.
7. **Modo privacidade/apresentação:** um atalho que oculta nomes de projetos, contas e caminhos antes de compartilhar tela.

### Baixo Valor / Evitar no Núcleo (Ruído Cognitivo)
- Mascotes animados em 60 fps, efeitos sonoros constantes ou overlays que roubam atenção periférica.
- Temas extremos/nostálgicos (ex.: skins retro) ou customização excessiva antes de consolidar a clareza informacional.
- Gráficos densos em tempo real na barra permanente (devem viver exclusivamente na visão de análise detalhada).

---

## 7. Complexidade de Implementação e Reaproveitamento de Componentes de Interface

- **Camada TUI (menor custo imediato):** a baseline já utiliza **Python + `Textual` / `Rich`** (MIT) com layout responsivo em 3 breakpoints (`< 49`, `< 104`, `≥ 104` colunas). Evoluir essa camada para incluir abas/atalhos, *pace*, tabela de sessões e tela de ajuda/transparência (estilo `gputaskman`, também em Textual/MIT) exige esforço **baixo**.
- **Camada Compacta Ubuntu/GNOME (esforço baixo-médio):**
  - *Statusline / `tmux`:* esforço **muito baixo** (formatação textual de snapshot JSON cacheado).
  - *System Tray (`AppIndicator` / SNI):* esforço **baixo-médio** via D-Bus `StatusNotifierItem` (ex.: `libayatana-appindicator` / GTK ou crate `ksni` em Rust / `systray` em Go), exibindo ícone dinâmico + resumo curto + menu nativo com ação *"Abrir painel detalhado"*. Evita totalmente o custo e a fragilidade de uma extensão GNOME Shell.
- **Camada Analítica Detalhada (esforço médio):**
  - Um **Dashboard Web Local** servido em `127.0.0.1` (somente loopback, sem dependências de nuvem) permite reutilizar componentes HTML/CSS/SVG leves ou bibliotecas permissivas de gráficos sem o peso de empacotar Electron/Qt, entregando acessibilidade nativa (zoom, leitor de tela, alto contraste) e funcionamento via SSH.
  - Aplicativos desktop completos (Tauri 2 + WebKitGTK, GTK4/Libadwaita ou Qt 6) trazem maior custo de build, empacotamento e manutenção multi-distro, só se justificando se o PRD exigir integração profunda de janela nativa de desktop.

---

## 8. Recomendações Fundamentadas e Decisões em Aberto para o PRD

### Recomendações de Design para o PRD
1. **Projetar a UI orientada a contrato desacoplado (núcleo headless → snapshot JSON):** garante independência entre coleta e superfície visual, permitindo evoluir do compacto ao detalhado sem reescrita.
2. **Adotar "transparência epistemológica" como requisito obrigatório de UX:** codificar visualmente (símbolo + texto + cor) os estados *atual*, *antigo*, *desconhecido*, *estimado*, *indisponível* e *bloqueado*, mantendo separação rigorosa entre *franquia*, *custo estimado* e *faturamento efetivo*.
3. **Priorizar compatibilidade nativa com Ubuntu/GNOME Wayland:** descartar overlays `wlr-layer-shell`/`gtk-layer-shell`; se houver monitoramento permanente no desktop, preferir **AppIndicator/SNI + notificações nativas (`Gio.Notification`)** (com degradação graciosa caso a extensão de tray esteja desativada) ou **`tmux`/statusline** para perfis centrados em terminal.
4. **Aplicar revelação progressiva:** manter a visão permanente estritamente focada em *glanceability* (gargalo atual, reset, *pace*, saúde do provedor) e reservar histórico, decomposição de tokens/cache, comparação de modelos e atribuição por projeto para a superfície detalhada.
5. **Cumprir acessibilidade WCAG AA (≥ 4.5:1) e operação teclado-primeiro desde a v1**, evitando dependência exclusiva de cor e respeitando temas claro/escuro do sistema.

### Decisões Que Permanecem em Aberto para o PRD
1. **Superfície do MVP:** começar apenas com **TUI evoluída + CLI/statusline** (Modelo 1) ou incluir já no MVP a combinação **AppIndicator (compacta) + Dashboard Web Local ou TUI (detalhada)** (Modelo 2)?
2. **Perfil prioritário de uso no Ubuntu/GNOME:** desenvolvedor predominantemente em terminal/`tmux`/SSH ou usuário de desktop GNOME que deseja indicador persistente na Top Bar?
3. **Profundidade analítica na v1:** quais visualizações entram no MVP (franquias + *pace* + Statuspage) vs. fase 2 (histórico de tokens/custos estimados, sessões vivas, atribuição por projeto)?
4. **Política de notificações padrão:** quais alertas vêm ligados por padrão (ex.: crítico ≤ 10%, incidente de provedor, reset de janela) e qual intervalo mínimo de histerese?

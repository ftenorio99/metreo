# MET-P04 — Consolidação Estratégica para Concepção e PRD do METREO

| Campo | Valor |
|---|---|
| **Documento** | `MET-P04` |
| **Data** | 2026-12-06 |
| **Status** | Concluído — entrada formal para a elaboração do PRD (`/fabrica:prd` / skill `prd`) |
| **Base de Evidências** | [MET-P01](MET-P01-inteligencia-competitiva.md) · [MET-P02](MET-P02-engenharia-e-reaproveitamento.md) · [MET-P03](MET-P03-experiencia-e-design.md) |
| **Ferramentas-alvo prioritárias** | Claude Code, OpenAI Codex CLI, Google Antigravity, OpenCode |

---

## 1. Propósito e Taxonomia de Maturidade

Este documento consolida os resultados das pesquisas de mercado ([MET-P01](MET-P01-inteligencia-competitiva.md)), engenharia e código-fonte ([MET-P02](MET-P02-engenharia-e-reaproveitamento.md)) e experiência de utilização ([MET-P03](MET-P03-experiencia-e-design.md)) em uma síntese estratégica pronta para fundamentar o PRD do **METREO**, sem antecipar arquitetura física, topologia de processos ou stack definitiva.

Para evitar confusão entre decisões já tomadas e hipóteses técnicas, todo item deste documento usa a seguinte taxonomia:

- **`[Aprovado]`** — decisão explicitamente aprovada pelo operador humano.
- **`[Recomendação]`** — diretriz fundamentada nas pesquisas, recomendada para adoção no PRD.
- **`[Hipótese]`** — premissa de valor, comportamento ou engenharia a confirmar.
- **`[Sujeito a Validação / PoC]`** — capacidade, integração ou contrato que exige prova de conceito empírica antes de compromisso definitivo.

---

## 2. Visão do Produto e Proposta de Valor

- **Identidade e independência `[Aprovado]` / `[Recomendação]`:** o **METREO** (*AI Resource Intelligence*) é um **produto independente** voltado ao monitoramento, mensuração e inteligência de consumo de recursos de inteligência artificial para desenvolvedores que operam múltiplos *coding agents* em paralelo. **O METREO não deverá exigir a instalação ou execução da Fábrica Next para funcionar** (embora utilize a metodologia Fábrica Next em seu ciclo de desenvolvimento e herde aprendizados técnicos da baseline local do Resource Monitor).
- **Problema central (`MET-P01` §2, `MET-P02` §9, `MET-P03` §4):** desenvolvedores que alternam entre **Claude Code, Codex CLI, Google Antigravity e OpenCode** enfrentam fragmentação severa: ferramentas focadas em franquias ignoram tokens/custos ou saúde dos provedores; ferramentas de tokens/custos ignoram janelas de assinatura; e diversas soluções populares são macOS-first ou recorrem a mecanismos frágeis (cookies de navegador, engenharia reversa, PTYs residentes ou overlays incompatíveis com GNOME Wayland).
- **Proposta de valor `[Hipótese]`:** oferecer em um único produto local-first, leve e nativo ao cotidiano Linux (Ubuntu/GNOME) a visibilidade unificada e honesta de **franquias, ritmo de consumo, saúde dos provedores, tokens e custos estimados**, apoiando decisões imediatas no dia a dia (*"qual harness tem folga agora?"*, *"minha janela vai esgotar antes do reset?"*, *"a lentidão é limite meu ou incidente do provedor?"*) sem sacrificar segurança, privacidade ou estabilidade operacional.

---

## 3. Decisões Explicitamente Aprovadas e Diretriz Estratégica

### 3.1 Decisões do Operador Humano `[Aprovado]`

| # | Dimensão | Decisão Aprovada | Classificação | Rastreabilidade |
|---|---|---|---|---|
| **D1** | **Público-alvo** | Desenvolvedor individual (*local-first*) | `[Aprovado]` | `MET-P01` §7, `MET-P02` §9.2 |
| **D2** | **Plataforma prioritária** | Linux-first, com foco em **Ubuntu / GNOME** | `[Aprovado]` | `MET-P02` §6, `MET-P03` §2 |
| **D3** | **Experiência inicial** | **TUI + indicador GNOME + CLI** | `[Aprovado]` | `MET-P03` §§3, 5 |
| **D4** | **Escopo do MVP** | **Franquias, ritmo de consumo, saúde dos provedores, tokens e custos estimados** | `[Aprovado]` | `MET-P01` §7, `MET-P02` §8, `MET-P03` §§4, 6 |
| **D5** | **Política de coleta** | Priorizar **mecanismos nativos e seguros** | `[Aprovado]` | `MET-P02` §4, `MET-P01` §5 |
| **D6** | **Licenciamento** | **Repositório privado inicialmente**, licença definitiva em aberto | `[Aprovado]` | `MET-P01` §6.3, `MET-P02` §§1.1, 9.2 |

### 3.2 Diretriz Estratégica de Construção `[Recomendação]`

- **Alternativa C — Composição Modular `[Recomendação]`** (`MET-P02` §9.1): construir o METREO preservando os **quatro coletores nativos próprios** da baseline (com hardening) e avaliando o reaproveitamento desacoplado de componentes e padrões permissivos existentes — em especial `ccusage` (`[Sujeito a Validação / PoC]`) e APIs públicas de Statuspage — concentrando desenvolvimento próprio nas lacunas reais (correlação, ritmo de consumo, transparência epistemológica e integração Linux/GNOME).
- **Fronteira arquitetural preservada `[Recomendação]`:** manter **independência lógica** entre quatro responsabilidades — **(1) núcleo de coleta**, **(2) persistência**, **(3) inteligência operacional** e **(4) interfaces (TUI, indicador GNOME, CLI)** — **sem impor arquitetura física, múltiplos processos, microserviços ou stack definitiva** nesta etapa.
- **Ressalva explícita (`MET-P02` §9):** a cobertura completa das dimensões planejadas na Alternativa C é um **objetivo futuro incremental**, e não capacidade já implementada.

---

## 4. Escopo e Não-Escopo do MVP

### 4.1 Escopo do MVP (Marcos M1–M4)
- **Franquias e limites simultâneos `[Aprovado]`:** cobertura dos 4 harnesses alvo (Claude Code, Codex CLI, Google Antigravity, OpenCode Go) preservando os 4 mecanismos nativos da baseline (`statusline`, `codex app-server --stdio`, `agy usage --json`, endpoint bearer do OpenCode Go) com hardening de segurança e portabilidade (`MET-P02` §§2, 4).
- **Ritmo de consumo (*pace*) `[Aprovado]`:** indicador qualitativo e projeção heurística de esgotamento frente ao horário de renovação da janela (`MET-P03` §4.1), sempre rotulado como estimativa sujeita a variância.
- **Saúde dos provedores `[Aprovado]`:** monitoramento passivo de disponibilidade via endpoints públicos de Statuspage (ex.: `/api/v2/status.json` / `summary.json`) sem consumir tokens (`MET-P01` §4.4, `MET-P02` §8, `MET-P03` §4.4).
- **Tokens e custos estimados `[Aprovado]` / `[Sujeito a Validação / PoC]`:** consolidação local de tokens (input, output, cache read/write, reasoning quando disponível) e **custo estimado API-equivalente (*shadow cost*)** para os 4 harnesses, avaliando integração com `ccusage` via PoC (`MET-P02` §§3.5, 5, 7).
- **Três superfícies iniciais `[Aprovado]`:** **CLI** (incluindo saída estruturada `--json` e formatos leves para statusline/`tmux`), **TUI** (painel interativo teclado-primeiro) e **indicador GNOME** compatível com Ubuntu/GNOME Wayland (AppIndicator/SNI + notificações nativas, `MET-P03` §§2, 3).
- **Persistência local e histórico básico `[Recomendação]`:** registro local com permissões restritivas (`0o700`/`0o600`), escrita atômica e política definida de retenção/poda (corrigindo o crescimento ilimitado em memória da baseline, `MET-P02` §2.3).

### 4.2 Não-Escopo do MVP (Pós-MVP e Anti-Escopo)
- **Pós-MVP (planejado, fora da v1):** observabilidade de sessões vivas em tempo real, ingestão opcional via **OpenTelemetry (OTLP)** e reconciliação anti-duplicação OTel + logs locais (`[Sujeito a Validação / PoC]`), analytics avançado (atribuição refinada por projeto/repositório, tendências longas, modo apresentação) e eventual dashboard web local.
- **Fora do escopo inicial do MVP por política de risco `[Aprovado]` / `[Recomendação]`:**
  - **Fallbacks OAuth não oficiais** (ex.: `api/oauth/usage` com tokens de terceiros, `chatgpt.com/backend-api/wham/usage`, extração de segredos de binários ou cookies de navegador): **fora do escopo inicial do MVP**; eventual inclusão futura dependerá de avaliação formal de segurança e autorização humana específica.
  - **Overlays flutuantes / notch via `wlr-layer-shell` / `gtk-layer-shell`:** descartados para Ubuntu/GNOME Wayland por incompatibilidade estrutural com o compositor Mutter (`MET-P03` §2).
  - **Substituição de coletores nativos por engenharia reversa** (`.proto` reverso de `language_server`, PTY residente do `agy`, scraping de console web via cookies, `MET-P02` §4).
  - **Gateways/proxies de inferência no caminho crítico**, mascotes animados/cosméticos, faturamento exato sem fonte oficial de billing e consolidação multi-usuário/equipe na v1 (`MET-P01` §7, `MET-P02` §5, `MET-P03` §6).

---

## 5. Princípios Obrigatórios de Produto, UX e Engenharia

1. **Transparência epistemológica com atributos independentes `[Recomendação]`** (`MET-P02` §5, `MET-P03` §4.5):
   - Tratar **atualidade** (*atual* | *antigo*), **disponibilidade** (*disponível* | *aguardando/desconhecido* | *indisponível/erro*), **precisão** (*medido/nativo* | *estimado* | *parcial*), **procedência** (identificação explícita da fonte/coletor) e **bloqueio** (*livre* | *bloqueado/esgotado*) como **atributos ortogonais e combináveis** de cada métrica.
   - Assim, uma métrica pode ser simultaneamente **antiga e estimada**, ou **atual, nativa e bloqueada**, sem que um estado apague ou mascare outro e **sem jamais converter ausência ou erro em `0%`**.
2. **Separação semântica rigorosa de grandezas `[Recomendação]`** (`MET-P02` §5):
   - Nunca misturar **consumo de franquia** (% de janela), **custo estimado API-equivalente** (*shadow cost*) e **faturamento efetivo** (*billing*) num único indicador.
   - **Não comparabilidade direta de percentuais de franquia (`MET-P03`):** percentuais restantes entre harnesses distintos (Claude Code, Codex, Antigravity, OpenCode Go) não representam volumes equivalentes nem devem ser somados ou colapsados num índice único enganoso.
3. **Privacidade local-first e segurança de credenciais `[Recomendação]`** (`MET-P01` §2, `MET-P02` §§2.3, 4):
   - Prompts, código-fonte, saídas de ferramentas e caminhos sensíveis nunca devem sair da máquina; credenciais não podem ser expostas em `argv`/lista de processos (corrigindo o `curl` da baseline) nem arquivos de credenciais de terceiros devem ser sobrescritos pelo METREO.
   - Qualquer ferramenta externa avaliada em PoC (ex.: `ccusage`) deve operar sem envio de telemetria externa.
4. **Adequação nativa ao Ubuntu/GNOME Wayland `[Aprovado]` / `[Recomendação]`** (`MET-P03` §§2, 3):
   - Projetar o indicador GNOME respeitando o compositor Mutter (sem depender de `wlr-layer-shell`/posicionamento absoluto), assumindo as capacidades reais do `StatusNotifierItem`/AppIndicator (ícone + rótulo curto + menu nativo + acionamento da TUI/CLI) e garantindo **degradação graciosa** caso a extensão `ubuntu-appindicators` esteja ausente ou desativada, complementado por notificações nativas (`Gio.Notification`) e calma visual (< 1 Hz).
5. **Acessibilidade qualificada e sujeita a validação efetiva `[Recomendação]`** (`MET-P03` §4.6):
   - Distinguir explicitamente requisitos de **contraste de texto** (WCAG 2.1 AA: mínimo 4.5:1 para texto normal e 3:1 para texto grande) e **contraste de componentes não textuais** (WCAG 2.1 AA: mínimo 3:1 para barras de progresso, ícones de estado, bordas e indicadores gráficos).
   - Garantir **independência de cor** (combinar sempre símbolo + rótulo textual + cor), navegação integral por teclado e suporte a temas claro, escuro e alto contraste.
   - **Ressalva obrigatória:** a adoção de qualquer framework (TUI, GTK ou outro) **não presume conformidade WCAG**; a acessibilidade deverá ser **validada efetivamente** por testes práticos (contraste medido, uso exclusivo por teclado e leitor de tela como Orca quando aplicável).
6. **Governança de transição do Resource Monitor em operação `[Aprovado]` / `[Recomendação]`:**
   - O Resource Monitor atual permanece intocado durante concepção e desenvolvimento.
   - Qualquer **substituição ou desativação do Resource Monitor existente** fica estritamente condicionada a quatro portões: **(1) homologação da equivalência funcional**, **(2) validação de segurança**, **(3) procedimento documentado e testado de rollback** e **(4) autorização humana explícita**.

---

## 6. Alternativas Descartadas e Justificativas

| Alternativa Descartada | Motivo Baseado em Evidência | Rastreabilidade |
|---|---|---|
| **Alternativa B — Fork ou adoção de projeto open-source como base** (`openusage`, `CodexBar`, `quota`, `clanker-usage`, `agent-console`) | Nenhum projeto reúne coletores nativos não invasivos para os 4 alvos + 4 dimensões + baixa fricção Linux/GNOME. `openusage` encapsula código sob `internal/`, usa CGO e cookies/scraping e não tem Statuspage/OTel; `CodexBar` é Swift/macOS-first com Qt no Linux, PTY residente do `agy` e inventário pendente do SDK estático; `quota` e `clanker-usage` cobrem só franquias com coletores mais frágeis; `agent-console` apresentou indisponibilidade observada (HTTP 404, causa desconhecida). | `MET-P02` §§3, 4, 6, 7, 9 |
| **Alternativa A pura — Evoluir a baseline reescrevendo tudo do zero** | Desperdiçaria esforço reimplementando parsers locais de 4 harnesses e tabelas de preços já resolvidos no ecossistema permissivo, atrasando M3 sem ganho diferenciador. | `MET-P02` §§7, 9 |
| **Overlays flutuantes / notch (`wlr-layer-shell` / `gtk-layer-shell`) no GNOME** | Rejeitado estruturalmente pelo GNOME Mutter em Wayland; gera experiência quebrada ou não portável no Ubuntu Desktop. | `MET-P03` §§2, 3 |
| **Substituição de coletores nativos por engenharia reversa / cookies / mutação de credenciais** | Aumenta risco de quebra por WAF/mudanças internas e superfície de segurança sem benefício comprovado sobre `statusline`, `codex app-server` e `agy usage --json`. | `MET-P02` §4 |

---

## 7. Dependências Candidatas e Estratégia de Reaproveitamento

| Componente / Padrão | Modalidade | Licença Verificada | Status | Papel Previsto e Ressalvas |
|---|---|---|---|---|
| **4 coletores nativos da baseline** (`claude` statusline, `codex app-server`, `agy usage --json`, OpenCode Go API) | Incorporação refatorada | Própria | `[Recomendação]` (hardening em M1) | Núcleo de franquias; estabilidade longitudinal ainda não comprovada; OpenCode Go sem SLA contratual (`MET-P02` §§2, 4). |
| **`ccusage` v20.1.2 (`--json --offline`)** | Execução de ferramenta existente (ou referência de dados/parsers) | MIT (`6ba68ce3`) | `[Sujeito a Validação / PoC]` (M3) | Candidata prioritária para tokens e *shadow cost* nos 4 harnesses; PoC obrigatória para validar schema JSON, desempenho, desabilitação do ping anônimo e leitura real de Antigravity/OpenCode (`MET-P02` §§3.5, 7). |
| **APIs públicas Statuspage** (`/api/v2/status.json`, `/api/v2/summary.json`) | Integração HTTP padrão | Público (sem licença de código) | `[Recomendação]` (M2) | Saúde oficial de provedores sem gastar tokens; validar endpoints exatos e tratamento de cache/timeout por provedor (`MET-P01` §4.4, `MET-P03` §4.4). |
| **Catálogos abertos de preços (`models.dev` / LiteLLM)** | Referência de dados (direta ou via `ccusage`) | Permissiva | `[Sujeito a Validação / PoC]` (M3) | Base para *shadow cost* caso não se use `ccusage` em runtime (`MET-P01` §6.1, `MET-P02` §5). |
| **Padrões conceituais selecionados** (`UsagePace`, `CostProvenance`, `dedup.go`, `shapes.py`, ajuda/limites `gputaskman`, anéis/limiares `HaloBattery`) | Referência conceitual | MIT (`CodexBar`, `openusage`, `clanker-usage`, `gputaskman`, `HaloBattery`) | `[Recomendação]` | Reaproveitamento de design sem acoplamento de código ou fork (`MET-P02` §7, `MET-P03` §§1.1, 4). |

---

## 8. Riscos Consolidados, Ressalvas e Mitigações

| Risco / Ressalva | Origem | Impacto | Mitigação Prevista |
|---|---|---|---|
| **Estabilidade longitudinal dos coletores nativos não comprovada** (análise estática + evidência operacional pontual ≠ garantia futura) | `MET-P02` §4 | Quebra silenciosa após upgrade de CLI | Testes de contrato/*schema drift* (padrão `shapes.py`) + degradação honesta por coletor. |
| **Ausência de SLA contratual no OpenCode Go** (coexistência de 3 rotas HTTP observadas) | `MET-P02` §§2.2, 4 | Falha na coleta de franquia do OpenCode Go | Isolar rota atrás de adaptador resiliente e diagnóstico claro sem afetar demais harnesses. |
| **Integração do `ccusage` ainda não validada em runtime** (schema JSON, ping opt-out, cobertura real de `.db` Antigravity/OpenCode) | `MET-P02` §§3.5, 7 | Atraso ou necessidade de parser próprio em M3 | Executar PoC dedicada antes de travar dependência no M3; manter interface de ingestão desacoplada. |
| **Indisponibilidade de upstream** (ilustrada pela indisponibilidade observada HTTP 404 de causa desconhecida do `Agent Console`) | `MET-P02` §3.6 | Quebra de cadeia de dependência | Não adotar projetos terceiros como base estrutural; manter contratos internos independentes. |
| **Sobreposição e dupla contabilização OTel vs. logs locais** (cobertura e reconciliação OTel ainda não validadas) | `MET-P02` §5 | Métricas infladas ou inconsistentes | Adiar OTel para Pós-MVP com PoC obrigatória de cobertura e chave canônica de deduplicação. |
| **Custos operacionais são estimativas estáticas, não benchmarks** | `MET-P02` §6 | Consumo imprevisto de CPU/RAM/spawn (ex.: `codex app-server`, `agy`) | Medir latência, memória e frequência de spawn na validação de M1–M4; aplicar backoff/timeouts. |
| **Limites de previsão de esgotamento (*pace*)** | `MET-P03` §4.1 | Falsa sensação de precisão em uso em rajadas | Apresentar como projeção heurística (`~`) com indicador de incerteza e janela de referência. |
| **Não comparabilidade direta de percentuais de franquia** | `MET-P03` §4.1 | Decisão distorcida ao comparar 50% entre provedores distintos | Exibir por harness/janela com contexto (duração, reset, ritmo), sem agregação artificial. |
| **Limites da atribuição de consumo por projeto** (franquia é de conta; `cwd`/Git varia por harness) | `MET-P03` §4.3 | Atribuição incompleta ou ambígua | Tratar atribuição por projeto como estimativa baseada em logs locais com categoria explícita *não atribuído* (validar em M3/Pós-MVP). |
| **Restrições do Ubuntu/GNOME Wayland e acessibilidade** | `MET-P03` §§2, 4.6 | Indicador invisível sem `ubuntu-appindicators` ou contraste insuficiente | Validar SNI/AppIndicator no Ubuntu alvo, prever degradação graciosa e testar contraste/teclado/Orca. |

---

## 9. Roadmap Preliminar por Marcos `[Recomendação]`

| Marco | Foco | Escopo Preliminar | Validações / Portões Principais |
|---|---|---|---|
| **M1 — Fundação e equivalência funcional** | Núcleo de coleta + persistência local + CLI/TUI base | Refatorar os 4 coletores nativos da baseline com hardening (sem token em `argv`, sem `fnm` fixo, checagem de contrato), contrato de snapshot com atributos epistemológicos independentes, persistência local segura com retenção e equivalência funcional em CLI/TUI. | Homologação de equivalência funcional vs. baseline, validação de segurança, procedimento de rollback e testes de acessibilidade base. |
| **M2 — Inteligência de franquias e saúde dos provedores** | Ritmo (*pace*), alertas e Statuspage | Projeção heurística de esgotamento, detecção de janelas críticas/bloqueio, monitoramento de Statuspage dos provedores, correlação básica com erros locais e notificações com histerese. | Validação de clareza visual (estados combinados + não comparabilidade de franquias) e ausência de fadiga de alertas. |
| **M3 — Inteligência de consumo, tokens e custos estimados** | Tokens, *shadow cost* e histórico | **PoC prévia do `ccusage`** (`--json --offline`, sem telemetria) vs. parsers próprios; decomposição de tokens (incl. cache) e custo estimado API-equivalente claramente separado de franquia e billing; visão histórica básica e avaliação de atribuição por projeto. | Aprovação da PoC de coleta de tokens/custos; verificação anti-confusão semântica (*franquia* vs. *est. API* vs. *billing*). |
| **M4 — Integração GNOME, distribuição e release do MVP** | Indicador GNOME + empacotamento + entrega v1 | Indicador Ubuntu/GNOME (AppIndicator/SNI com degradação graciosa + atalho para TUI/CLI), notificações `Gio.Notification`, validação efetiva de acessibilidade (contraste texto/não-texto, teclado, temas claro/escuro), empacotamento Linux e documentação de instalação/operação. | Validação em Ubuntu/GNOME Wayland real, auditoria de acessibilidade e segurança; **substituição do Resource Monitor somente após portões da Seção 5.6 + autorização humana explícita**. |
| **Pós-MVP** | Expansão observável e analítica | Observabilidade de sessões vivas, ingestão **OpenTelemetry (OTLP)** opcional com PoC de cobertura/reconciliação anti-duplicação, analytics avançado (atribuição aprofundada por projeto, modo apresentação) e eventual dashboard web local. | PoCs dedicadas antes de cada capacidade; manutenção do núcleo leve e local-first. |

---

## 10. Objetivos Preliminares de Sucesso `[Recomendação]`

*(Qualitativos e verificáveis sem metas numéricas arbitrárias; eventuais limiares quantitativos deverão ser definidos no PRD somente com base em medições reais.)*

1. **Equivalência funcional:** cobrir integralmente os 4 harnesses e janelas monitorados pela baseline antes de qualquer desativação do Resource Monitor atual.
2. **Segurança:** eliminar vazamento de credenciais em `argv`, nunca sobrescrever credenciais de terceiros, manter permissões restritivas em disco e manter fallbacks OAuth não oficiais fora do MVP.
3. **Confiabilidade:** operar com degradação isolada por coletor (falha em um harness não interrompe os demais), detecção de *schema drift* e resiliência a indisponibilidade de rede/provedor.
4. **Eficiência operacional:** manter baixa pegada percebida no cotidiano Linux, evitando processos pesados desnecessários (sem PTY residente, sem navegador embutido obrigatório) e validando empiricamente o overhead de polling/spawn antes do release.
5. **Privacidade:** garantir processamento estritamente local-first, sem envio de prompts, código, caminhos privados ou telemetria de uso para serviços externos.
6. **Usabilidade:** permitir leitura rápida do estado de franquias e saúde dos provedores no cotidiano multi-harness (TUI, indicador GNOME e CLI) com acessibilidade efetivamente validada (contraste textual e não textual, independência de cor e operação por teclado).
7. **Transparência:** tornar sempre visíveis os atributos independentes de cada dado (atualidade, disponibilidade, precisão, procedência e bloqueio) e a distinção entre franquia, custo estimado e faturamento efetivo.
8. **Manutenibilidade:** preservar separação lógica entre coleta, persistência, inteligência e interfaces, mantendo o produto independente da Fábrica Next e protegido contra indisponibilidade de projetos de terceiros.
9. **Reaproveitamento:** aproveitar os 4 coletores nativos da baseline e validar via PoC o reaproveitamento desacoplado de componentes permissivos maduros (como `ccusage` e padrões abertos de Statuspage) em vez de duplicar trabalho já resolvido.

---

## 11. Decisões Ainda em Aberto para o PRD e Especificações Posteriores

As questões abaixo permanecem **explicitamente abertas** para deliberação no PRD ou nas especificações técnicas subsequentes:

1. **Stack e linguagem definitiva** (ex.: evolução em Python/Textual vs. migração para Go/Rust ou modelo híbrido para o indicador GNOME).
2. **Arquitetura física e modelo de processos** (execução sob demanda vs. serviço local leve de cache/polling compartilhado entre CLI, TUI e indicador GNOME).
3. **Formato definitivo de persistência e política de retenção/poda** do histórico local (JSONL rotacionado vs. SQLite local).
4. **Decisão pós-PoC sobre `ccusage` em M3** (execução do binário externo `--json --offline` vs. incorporação/implementação própria de parsers e tabela de preços).
5. **Política detalhada de notificações e histerese** (quais alertas ativos por padrão e regras de silenciamento).
6. **Estratégia de distribuição e empacotamento no Ubuntu** (pacote Python/pipx/uv, binário único, `.deb`, AppImage ou equivalente).
7. **Licença definitiva do produto** (mantido em repositório privado inicialmente conforme decisão D6).
8. **Critérios formais para eventual avaliação futura de fallbacks OAuth** (fora do MVP; exige avaliação de segurança e autorização humana específica).

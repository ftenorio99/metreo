# ADR 0002: Coordenação de estado compartilhado em disco local sem daemon obrigatório no M1

**Status:** proposto · **Data:** 2026-12-07 · **Origem:** issue #3

## Contexto
O PRD do METREO (`docs/prd.md`, Requisitos não funcionais e F3/F4/F5/F12) exige que TUI, indicador GNOME, CLI e integrações de statusline/`tmux` consumam **informações compartilhadas**, evitando polling redundante, processos duplicados, condições de corrida e escritas concorrentes, sem que leituras de exibição precisem disparar novas coletas a cada invocação. Ao mesmo tempo, o produto prioriza baixa pegada operacional em Linux *local-first* e não impõe um daemon residente obrigatório na arquitetura inicial.

## Decisão
Adotar **estado compartilhado em disco local sob `$XDG_STATE_HOME/metreo/`** (com fallback `~/.local/state/metreo/`, diretório com permissão `0o700` e arquivos `0o600`), coordenado por:
1. **Escrita atômica** (`tempfile` no mesmo diretório + `fsync` + `os.replace`) para garantir que leitores concorrentes (CLI, TUI, indicador GNOME, snippets statusline/`tmux`) nunca observem arquivos parcialmente escritos;
2. **Trava cooperativa de arquivo (`fcntl.flock`)** para serializar escritas no estado compartilhado e coordenar ciclos de atualização entre processos concorrentes;
3. **Política de TTL e *single-flight*** por coletor: leitores de exibição (como CLI/statusline/`tmux`) leem diretamente o último snapshot persistido sem disparar coleta; quando uma atualização é solicitada, apenas o processo que obtém a trava e encontra o snapshot fora do TTL executa os coletores ativos, evitando polling redundante e corridas.

O formato físico exato dos arquivos de snapshot/histórico e os parâmetros de retenção/poda permanecem delegados às specs de F2 (#4) e F3 (#9). A camada `metreo.storage` encapsulará o acesso atrás de contratos internos para que uma eventual evolução futura para serviço/daemon local (ex.: via `systemd --user` em pós-MVP) não exija reescrever coletores, inteligência ou interfaces.

## Alternativas consideradas
| Alternativa | Por que não |
|---|---|
| Daemon residente obrigatório (socket Unix ou HTTP local `127.0.0.1`) | Acrescenta ciclo de vida de serviço (`systemd --user`, inicialização, reconexão, supervisão de falhas e superfície IPC) já no M1, elevando complexidade operacional sem necessidade comprovada antes da validação empírica de desempenho. |
| Cada superfície (CLI, TUI, indicador GNOME) coletar de forma independente em memória | Gera polling redundante, subprocessos duplicados de `codex app-server` e `agy`, divergência entre telas e risco de notificações duplicadas. |
| Banco cliente-servidor externo | Viola o princípio *local-first* leve para desenvolvedor individual. |

## Consequências
- **Mais fácil:** operar com zero processos residentes quando nenhuma interface está aberta; permitir que CLI e snippets de statusline/`tmux` leiam o estado em milissegundos sem disparar subprocessos; manter permissões restritivas ao usuário local e recuperação simples em disco.
- **Mais difícil:** atualizações em segundo plano só ocorrem quando alguma superfície ativa (TUI ou futuro indicador GNOME) ou um comando explícito de coleta/refresh aciona o ciclo de atualização (no M4, o indicador GNOME ou um timer opcional do usuário poderá manter o estado aquecido sem impor daemon proprietário no M1).
- **Passa a ser obrigatório:** toda leitura/escrita de estado compartilhado nas issues F2/F3/F4/F5/F12 deve passar por `metreo.storage` respeitando permissões restritivas (`0o700`/`0o600`), escrita atômica, `fcntl.flock` e política de TTL/*single-flight*, preservando sempre a última leitura válida em caso de falha.

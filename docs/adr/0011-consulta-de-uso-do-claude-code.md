# ADR 0011: Consulta de uso do Claude Code

**Status:** proposto · **Data:** 2026-12-29 · **Origem:** issue #86

## Contexto

A franquia do Claude Code chegava só pela `statusLine`, com uma sessão aberta. O PRD (F1) e o usuário pedem o limite de 5 horas e o de 7 dias atualizados com a TUI ou o indicador abertos, sem mandar mensagem a modelo, sem ler a credencial e sem gravar conversa. O Claude Code responde o uso pelo protocolo de controle (`get_usage`), que é experimental. O ADR 0007 dizia que o indicador só lê.

## Decisão

- **Consulta:** `metreo claude collect` abre `claude -p` em stream-json e manda só `initialize` e `get_usage` com `skip_behaviors`; um pedido vindo do processo é recusado.
- **Isolamento:** diretório próprio do estado, ambiente por lista de variáveis, `--safe-mode`, sem configurações, MCP, ferramentas nem persistência de sessão. O METREO não abre o `.credentials.json` nem guarda a resposta.
- **Quem dispara:** a TUI (ao abrir, a cada 60 s e no `r`) e o indicador (ao abrir e a cada 120 s), que deixa de "só ler". Uma trava permite uma consulta por vez, com intervalo de 90 s depois de um sucesso e de 300 s depois de uma falha.
- **Encerramento:** fecha o stdin e espera a saída normal antes de `SIGTERM` e `SIGKILL`, para não interromper uma renovação de credencial do próprio Claude Code.
- **Estado:** as duas fontes gravam no mesmo `capture.json`; vale a leitura mais recente de cada janela. O campo `source` continua `claude_statusline`, que passa a significar "Claude Code, por qualquer das duas".
- **Alertas:** a consulta não os avalia, porque isso consultaria o cofre a cada 2 minutos.

## Alternativas consideradas

- Daemon próprio: o ADR 0002 o dispensa.
- Arquivo separado para a consulta: a `statusLine` refaria o snapshot com valores velhos.
- Valor novo em `source`: mudaria o `--json` e quebraria leitores antigos.
- Herdar o ambiente do usuário: chaves de API mudariam a conta consultada.

## Consequências

O formato de `get_usage` pode mudar; a falha preserva a última leitura, e a `statusLine` continua. Quem usa proxy só pelas configurações do Claude Code, ou entra só por variável de ambiente, fica sem a consulta. `metreo claude uninstall` remove só a `statusLine`: com a TUI ou o indicador abertos, a leitura volta pela consulta.

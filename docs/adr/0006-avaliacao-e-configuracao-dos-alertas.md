# ADR 0006: Avaliação e configuração dos alertas

**Status:** proposto · **Data:** 2026-12-22 · **Origem:** issue #17

## Contexto

O ADR 0005 separa avaliar (`refresh`, que grava) de ler (`read`), sem dizer quem faz cada um. A CLI e a TUI precisam mostrar os mesmos alertas, sem daemon (ADR 0002), e o alerta de ritmo depende de um limiar que todas as avaliações precisam usar.

## Decisão

As coletas (`codex`, `antigravity`, `opencode-go` e `health`) avaliam os alertas uma vez ao terminar, já com a trava de coleta solta. As consultas (`metreo alerts`, `metreo status`, a statusline e o processo da TUI) só leem ou nem isso. A TUI roda as coletas em subprocessos, então elas também avaliam.

Uma falha da avaliação avisa no stderr e não muda o código de saída da coleta.

O limiar é gravado em `alerts/settings.json`, no diretório de estado, com escrita atômica e trava própria, por dois caminhos: o comando `metreo alerts pace`, que avalia os alertas em seguida, e a tela de configurações da TUI (#69), que só grava, e o valor vale na próxima coleta. Ausente significa desligado.

As interfaces não chamam `dedup.claim`: a reivindicação é de quem notifica.

## Alternativas consideradas

- Avaliar em `metreo alerts`: faria a consulta gravar e deixaria o estado parado enquanto ninguém consultasse.
- Avaliar na captura da statusline do Claude Code: a consulta ao cofre atrasaria a linha.
- Variável de ambiente para o limiar: poderia diferir entre processos.
- Arquivo em `$XDG_CONFIG_HOME`: criaria um segundo local e formato.

## Consequências

Sem nenhuma coleta, os alertas não mudam, inclusive os do Claude Code. As coletas passam a consultar o cofre de segredos e podem demorar mais.

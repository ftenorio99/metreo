# ADR 0005: Estado do motor de alertas

**Status:** proposto · **Data:** 2026-12-22 · **Origem:** issue #16

## Contexto

A F8 exige um alerta por ocorrência, mesmo com várias interfaces abertas e entre reinicializações, sem daemon (ADR 0002). Detectar transições (bloqueio, incidente, renovação) exige o estado anterior. A deduplicação da SPEC-9 (`dedup.json`) guarda identificadores por 30 dias, menos do que um incidente ou uma janela podem durar.

## Decisão

O motor guarda o estado das condições em arquivos próprios, `alerts/quota.json` e `alerts/incidents.json`, ambos sob `alerts/state.lock`. Cada arquivo grava condições e eventos juntos. Uma interface avalia (`refresh`) e qualquer uma lê (`read`) os alertas ativos e os eventos das últimas 24 h.

O evento é separado da notificação: quem avalia gera o evento, e só a interface que conseguir `dedup.claim(event.id, now)` notifica.

As identidades são pseudonimizadas com a chave HMAC do histórico (ADR 0004). Sem a chave, só as franquias deixam de ser avaliadas, porque os incidentes não dependem de identidade privada. Título e link de incidente não são gravados.

As regras ficam em `intelligence` e a persistência em `storage`, que recebe as funções de avaliação como argumento, pois as duas camadas não se importam.

## Alternativas consideradas

- Só `dedup.json`, com um identificador derivado da condição: não representa transições, e a retenção de 30 dias repetiria alertas longos.
- Aumentar a retenção do `dedup`: mudaria também o histórico.
- Um único arquivo: a perda da chave ou uma corrupção suspenderia franquias e incidentes juntos.
- Devolver o evento só a quem o detectou: ele se perderia se a CLI avaliasse antes do notificador.

## Consequências

Sem daemon, o que começa e termina entre duas avaliações não gera evento. Apagar os arquivos faz as condições ainda em vigor alertarem mais uma vez. O estado de uma condição não vista por mais de 90 dias é apagado.

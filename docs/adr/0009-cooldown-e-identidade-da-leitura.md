# ADR 0009: Cooldown de 429 e identidade da leitura

**Status:** proposto · **Data:** 2026-12-28 · **Origem:** issue #70

## Contexto

Os coletores HTTP do METREO (a saúde de cada provedor e o OpenCode Go) já têm prazos, intervalos mínimos, limite de corpo e não seguem redirecionamentos. Faltavam o tratamento do HTTP 429 e a garantia de que uma leitura do OpenCode Go não é atribuída a outra chave ou a outro endpoint.

## Decisão

- **Cooldown:** um 429 suspende por 300 s as requisições daquele coletor, com ou sem `--force`. O `Retry-After` não é lido.
- **Onde fica:** `cooldown.json`, no diretório do coletor, com o SHA-256 das URLs e o instante do 429. O fim é calculado, e um início no futuro não bloqueia. O motivo no snapshot e na saúde continua `http_error`, e o `metreo status --json` ganha o campo `cooldown`.
- **Identidade:** `opencode_go/source.json` guarda `HMAC-SHA256(sal, endpoint e chave)`, com um sal aleatório no próprio arquivo. A chave nunca é gravada.
- **Troca de chave ou endpoint:** a leitura gravada é descartada antes da requisição e a `generation` avança. O snapshot é gravado antes do `source.json`, para que uma interrupção repita o descarte.
- **Exceção ao ADR 0003:** o descarte troca um valor válido por "nada", porque ele é de outra conta. Uma leitura sem `source.json` válido também é descartada, porque a origem não pode ser provada.
- **Falhas:** `cooldown.json` corrompido vale como ausente. Erro do sistema nele ou no `source.json` encerra a coleta antes da rede.

## Alternativas consideradas

- Seguir o `Retry-After` com teto: o limite deixaria de ser previsível.
- `--force` ignorar o cooldown: a issue pede nenhuma requisição durante o período.
- `rate_limited` como motivo de falha: exigiria novo `schema_version`.
- Pseudônimo em `account`: mudaria a chave das séries.
- Sal na chave do histórico, no Secret Service: a coleta precisa funcionar sem cofre.
- Cooldown por chave: o limite pode ser do IP.

## Consequências

A primeira coleta depois da atualização descarta a leitura existente do OpenCode Go. Quem ler o `source.json` (`0600`) pode testar palpites de uma chave fraca. O histórico e os alertas não são separados por conta.

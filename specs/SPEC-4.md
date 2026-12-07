# SPEC-4: Contrato de snapshot com identidade de franquia, atributos ortogonais, obsolescência, última leitura válida e schema drift

**Issue:** #4 · **PRD:** F2 · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-07

## Contexto
O item 2 do fatiamento (`docs/prd.md`, M1) define o contrato que os coletores (#5 a #8) produzem e que a persistência (#9) e as interfaces (#10 a #12) consomem. A fundação (#3) criou `metreo.core`, ainda vazio, como camada de contratos neutros ([ADR 0001](../docs/adr/0001-stack-python-ubuntu-gnome.md)).

## Objetivo
`metreo.core` passa a oferecer um modelo de snapshot validado e serializável que nunca converte ausência ou erro em `0%` nem descarta a última leitura válida numa falha.

## Comportamento esperado

### Identidade da franquia
- **Série:** `harness`, `account` (ou ausente), `limit_group` e `window`. É a chave que liga leituras da mesma franquia.
- **Ciclo:** a série mais `resets_at` (ou ausente).
- Conta ausente é diferente de qualquer conta nomeada.

### Atributos de cada métrica
| Atributo | Valores | Origem |
|---|---|---|
| atualidade | `current`, `stale` | calculada na leitura |
| disponibilidade | `available`, `waiting`, `unavailable` | registrada |
| precisão | `native`, `estimated` | registrada |
| completude | `complete`, `partial`, `unknown` | registrada |
| procedência | identificador do coletor | registrada |
| bloqueio | `free`, `blocked`, `unknown` (inclui não aplicável) | registrada, nunca inferida |

- `available` exige `remaining_percent`; `waiting` não tem valor; `unavailable` pode ter o último valor válido ou nenhum.
- `remaining_percent` é um número finito de 0 a 100, inclusive.
- `0%` com bloqueio não informado continua `unknown`.

### Estado do coletor
| Estado | Significado | `last_attempt_at` | Métricas anteriores |
|---|---|---|---|
| `ok` | coleta concluída | atualiza | substituídas (ver combinação) |
| `waiting` | ainda sem leitura (ex.: Claude sem sessão) | atualiza | mantidas |
| `failed` | falha de coleta, com motivo | atualiza | mantidas, `unavailable` |
| `absent` | harness não instalado | atualiza | mantidas, `unavailable` |
| `disabled` | desabilitado pelo usuário (não houve tentativa) | não muda | mantidas, `unavailable` |

### Combinação com a leitura anterior
- Em qualquer estado diferente de `ok`, valor, bloqueio, precisão, completude e `observed_at` das métricas anteriores e o `last_success_at` não mudam.
- Em `ok` com listagem completa, as métricas novas substituem as anteriores; séries que sumiram saem do snapshot (o histórico é da #9).
- Em `ok` com listagem incompleta, as séries que não vieram são mantidas como `unavailable`.
- Um resultado com `attempted_at` anterior ao `last_attempt_at` guardado é ignorado; com horário igual, é aplicado.
- Sair de `failed` limpa o motivo da falha.

### Obsolescência
Uma leitura é `stale` quando qualquer condição vale, e `current` nos demais casos:
1. `resets_at` conhecido e `now >= resets_at` (o instante da renovação já conta);
2. o coletor tem idade máxima e `now - observed_at > idade máxima` (exatamente o limite ainda é atual);
3. `observed_at > now` (relógio inconsistente).

| Coletor | Idade máxima |
|---|---|
| Claude Code | 180 s |
| Codex CLI, Antigravity, OpenCode Go | sem prazo por idade até as issues deles definirem |

### Schema drift
Cada coletor declara o formato esperado da fonte, e o verificador compara uma resposta com ele.

| Situação | Resultado |
|---|---|
| campo obrigatório ausente, tipo errado (booleano não é número) ou `null` não permitido | quebra: o coletor registra `failed` com motivo `schema_drift` |
| campo desconhecido | aviso: a coleta segue |
| campo opcional ausente | nada |

Os achados trazem caminho, categoria e tipos, nunca valores. Chaves dinâmicas de mapas aparecem como `*`; o nome de um campo desconhecido só aparece se casar com `[A-Za-z0-9_.-]{1,64}`, senão vira `?`.

## Telas
nenhuma (Interface: não)

## Critérios de aceite
| ID | Critério | Verificação |
|---|---|---|
| CA1 | Identidades que diferem em harness, conta (inclusive ausente × nomeada), grupo ou janela são séries diferentes; mesma série com `resets_at` diferente é a mesma série e outro ciclo | unitário `tests/core/test_snapshot.py` |
| CA2 | Os seis atributos combinam livremente (ex.: `stale` + `estimated` + `blocked`), respeitada só a relação entre disponibilidade e valor | unitário `test_snapshot.py` |
| CA3 | `remaining_percent` aceita 0 e 100 e rejeita negativo, acima de 100, NaN, infinito e booleano; `available` sem valor e `waiting` com valor são rejeitados | unitário `test_snapshot.py` |
| CA4 | `0%` não vira `blocked`, e valor ausente nunca vira `0` em nenhuma operação do contrato, inclusive serialização | unitário `test_snapshot.py`, `test_serialization.py` |
| CA5 | Datas sem fuso são rejeitadas | unitário `test_snapshot.py` |
| CA6 | `waiting`, `failed`, `absent` e `disabled` são estados distintos e seguem a tabela "Estado do coletor"; motivo de falha existe se, e só se, o estado é `failed` | unitário `test_merge.py` |
| CA7 | Falha após sucesso preserva as métricas e `last_success_at`, atualiza `last_attempt_at` e registra o motivo; o sucesso seguinte limpa o motivo | unitário `test_merge.py` |
| CA8 | Primeira coleta com falha produz snapshot sem métricas e sem `last_success_at` | unitário `test_merge.py` |
| CA9 | Listagem completa remove séries que sumiram; listagem incompleta as mantém como `unavailable` | unitário `test_merge.py` |
| CA10 | Resultado mais antigo que a última tentativa é ignorado; com horário igual, é aplicado | unitário `test_merge.py` |
| CA11 | Claude Code: 180 s é `current`, acima de 180 s é `stale` | unitário `test_staleness.py` |
| CA12 | Em todos os coletores, `now >= resets_at` é `stale`; sem `resets_at` e sem idade máxima, é `current` | unitário `test_staleness.py` |
| CA13 | `observed_at` no futuro é `stale` | unitário `test_staleness.py` |
| CA14 | Serializar e desserializar devolve um snapshot igual, com `schema_version` 1 e sem campo de atualidade | unitário `test_serialization.py` |
| CA15 | Versão desconhecida, campo extra, campo ausente ou valor inválido levantam `SnapshotContractError` sem incluir o valor recebido na mensagem | unitário `test_serialization.py` |
| CA16 | O verificador classifica os casos da tabela "Schema drift", inclusive em objetos, listas e mapas aninhados | unitário `test_drift.py` |
| CA17 | Com um segredo sintético em valores e em nomes de chaves de mapa, nenhum achado o contém | unitário `test_drift.py` |
| CA18 | `make lint` e `make test` passam, `metreo.core` respeita a fronteira de camadas e o projeto segue sem dependências de runtime | comandos + leitura de `pyproject.toml` |

## Fora de escopo
- Gravação em disco, travas, histórico, retenção e poda (#9).
- Coletores reais, formato esperado de cada fonte, detecção de instalação e idade máxima de Codex, Antigravity e OpenCode Go (#5 a #8).
- Onde o usuário desabilita um harness (configuração), CLI `--json` e TUI (#10 a #12).
- ICS, saúde dos provedores e alertas (M2).

## Desenho técnico
**Arquivos e módulos** (novos, salvo indicação; hoje não há consumidores):
- `src/metreo/core/snapshot.py`: enums, `QuotaIdentity`, `QuotaMetric`, `CollectorSnapshot`, `SnapshotContractError`.
- `src/metreo/core/merge.py`: `CollectionResult` e `merge_snapshot`.
- `src/metreo/core/staleness.py`: `StalenessPolicy`, políticas por harness e `evaluate_freshness`.
- `src/metreo/core/serialization.py`: `to_dict` e `from_dict`.
- `src/metreo/core/drift.py`: descrição de formato e `check_shape`.
- `tests/core/test_{snapshot,merge,staleness,serialization,drift}.py`.

**Dados:** nenhuma gravação. A forma serializada é um dicionário compatível com JSON, com datas ISO 8601 em UTC.

**Interfaces:**
- `QuotaIdentity(harness, account, limit_group, window, window_duration, resets_at)`, com `series_key` e `cycle_key`. `window_duration` é opcional, positiva quando presente e não faz parte das chaves. `resets_at` é truncado para segundos.
- `QuotaMetric(identity, remaining_percent, availability, precision, completeness, source, blocking, observed_at)`.
- `CollectorSnapshot(harness, status, metrics, last_attempt_at, last_success_at, failure_reason)`, sem séries repetidas e só com métricas do próprio harness.
- `merge_snapshot(previous | None, result) -> CollectorSnapshot`; `result` traz `harness`, `status`, `attempted_at`, `metrics`, `complete_listing` e `failure_reason`.
- `evaluate_freshness(metric, policy, now) -> Freshness`.
- `check_shape(payload, shape) -> tuple[DriftFinding, ...]`; cada achado diz se é quebra.
- `Harness`: `claude_code`, `codex_cli`, `antigravity`, `opencode_go`.
- `FailureReason`: `timeout`, `process_error`, `network_error`, `auth_error`, `http_error`, `invalid_response`, `schema_drift`, `internal_error`.

**Decisões:**
- Contrato em `metreo.core` (recomendação da triagem), porque o ADR 0001 reserva a camada para contratos neutros. Alternativa descartada: `metreo.collectors`, que `storage` e `intelligence` não podem importar.
- Esta issue define modelo, serialização e combinação; o disco fica na #9 (recomendação da triagem), conforme o fatiamento e o ADR 0002. Alternativa descartada: gravar aqui.
- O verificador de drift é testado com formatos sintéticos; os reais entram nas issues dos coletores (recomendação da triagem). Alternativa descartada: fixar os quatro agora.
- Cada coletor declara a obsolescência; Claude usa 180 s, como a baseline (recomendação da triagem, `MET-P02` §2.2, `MET-P03` §4.5). Alternativa descartada: prazo único.
- Seis atributos do PRD, com `partial` só em completude (recomendação da triagem). Alternativa descartada: os cinco do `MET-P04`.
- Atualidade é calculada na leitura e não é gravada, porque muda com o relógio sem nova coleta. Alternativa descartada: campo persistido, que envelheceria errado.
- Motivo da falha é um código fechado, sem texto livre, para que segredo nenhum chegue ao snapshot. Alternativa descartada: mensagem redigida por filtro, que pode deixar passar.
- `dataclasses` imutáveis e `enum` da biblioteca padrão, mantendo `dependencies = []`. Alternativa descartada: `pydantic`.

**Fontes da documentação:**
- Python 3.14, só biblioteca padrão (`dataclasses`, `enum`, `datetime`, `math`) — não verificada.

**ADR:** [docs/adr/0003-contrato-de-snapshot.md](../docs/adr/0003-contrato-de-snapshot.md) (proposto).

## Testes
Testes unitários com relógio passado por parâmetro e dados sintéticos, conforme a tabela de critérios. `tests/test_architecture.py` já cobre os módulos novos. Comandos: `make lint`, `make test`.

## Passos de produção
nenhum

## Riscos e dúvidas
- Os formatos reais podem exigir campos novos; a mudança sobe `schema_version` se alterar a forma serializada depois que a #9 gravar dados.
- Uma fonte que informe a renovação como "faltam N segundos" pode gerar `resets_at` oscilante; o coletor precisa estabilizar o valor.
- `account` não pode receber token nem credencial; cabe a cada coletor usar só um identificador da fonte.

## Histórico
- 2026-12-07: criação.

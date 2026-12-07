# SPEC-4: Contrato de snapshot com identidade de franquia, atributos ortogonais, obsolescência, última leitura válida e schema drift

**Issue:** #4 · **PRD:** F2 · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-07

## Contexto
O item 2 do fatiamento (`docs/prd.md`, M1) define o contrato que os coletores (#5 a #8) produzem e que a persistência (#9) e as interfaces (#10 a #12) consomem. A fundação (#3) criou `metreo.core`, ainda vazio, como camada de contratos neutros ([ADR 0001](../docs/adr/0001-stack-python-ubuntu-gnome.md)).

## Objetivo
`metreo.core` passa a oferecer um modelo de snapshot validado e serializável que nunca converte ausência ou erro em `0%` nem troca um valor válido por "nada"; a única remoção é a de séries que sumiram de uma listagem completa.

## Comportamento esperado

### Identidade da franquia
| Campo | Obrigatório | Regra |
|---|---|---|
| `harness` | sim | `claude_code`, `codex_cli`, `antigravity`, `opencode_go` |
| `account` | não | `[A-Za-z0-9_.@+-]{1,128}`; vazio é rejeitado |
| `limit_group` | sim | `[A-Za-z0-9_.-]{1,64}`; fonte sem grupo usa `default` |
| `window` | sim | duração canônica ou um nome: `rolling`, `weekly`, `monthly`, `unknown` |
| `window_kind` | sim | `fixed`, `rolling`, `unknown` |
| `window_duration` | depende | segundos inteiros, positivos (ver pares abaixo) |
| `resets_at` | não | data com fuso, normalizada para UTC e truncada para segundos |

- **Duração canônica:** `<n>m`, `<n>h` ou `<n>d`, com `n` inteiro positivo, sem zero à esquerda, na maior unidade exata (`5h`, `7d`, `1d`; `05h`, `300m`, `10080m` e `24h` são rejeitados).
- **Pares válidos:** o nome só é usado quando a fonte não informa uma duração estável.

| `window` | `window_duration` | `window_kind` |
|---|---|---|
| duração canônica | obrigatória e igual à de `window` | qualquer |
| `rolling` | ausente | `rolling` |
| `weekly` | ausente (com duração conhecida, usa-se `7d`) | qualquer |
| `monthly` | opcional (o mês de calendário varia) | qualquer |
| `unknown` | ausente | qualquer |

- Duas janelas de nome igual no mesmo grupo seriam a mesma série: o coletor as distingue por `limit_group`.
- **Série:** `harness`, `account` (ou ausente), `limit_group` e `window`. Liga as leituras da mesma franquia. Conta ausente é diferente de qualquer conta nomeada.
- **Ciclo:** só existe em janela `fixed` com `resets_at`: a série mais `resets_at`. Nas demais, `cycle_key` é ausente, porque a renovação móvel ou de tipo desconhecido não delimita um ciclo.
- `account` só recebe identificador de conta fornecido pela fonte, nunca token ou credencial.

### Atributos de cada métrica
| Atributo | Valores | Origem |
|---|---|---|
| atualidade | `current`, `stale`, ou nenhuma quando não há valor | calculada na leitura |
| disponibilidade | `available`, `waiting`, `unavailable` | registrada |
| precisão | `native`, `estimated` | registrada |
| completude | `complete`, `partial`, `unknown` | registrada |
| procedência | `claude_statusline`, `codex_app_server`, `agy_usage`, `opencode_go_api`, compatível com o harness | registrada |
| bloqueio | `free`, `blocked`, `unknown` (inclui não aplicável) | registrada, nunca inferida |

- `remaining_percent` é um número finito de 0 a 100, inclusive. Booleano não é número.
- `available` exige valor; `waiting` não tem valor; `unavailable` pode ter o último valor válido ou nenhum.
- `observed_at` existe se, e só se, há valor. É o instante em que a **fonte produziu** o dado (na statusline do Claude, o da captura, não o da leitura do arquivo).
- Precisão, completude, procedência e bloqueio são obrigatórios também sem valor.
- Bloqueio **informado** é `free` ou `blocked`; ele pode vir sem percentual.

### Resultado de uma coleta
`CollectionResult` é a entrada da combinação. `attempted_at` é o **início** da tentativa; em `disabled`, o instante da desativação. `generation` é a do snapshot lida no início da tentativa (0 sem snapshot).

| Estado | Significado | Métricas no resultado | Motivo |
|---|---|---|---|
| `ok` | coleta concluída | pelo menos uma, com ou sem valor | proibido |
| `waiting` | ainda sem leitura (ex.: Claude sem sessão) | proibidas | proibido |
| `failed` | falha de coleta | proibidas | obrigatório |
| `absent` | harness não instalado | proibidas | proibido |
| `disabled` | desabilitado pelo usuário | proibidas | proibido |

- Em `ok`, cada métrica é `available` com valor, ou `waiting`/`unavailable` sem valor. `unavailable` com valor só nasce da combinação.
- `ok` sem nenhuma métrica é inválido. Séries listadas sem percentual são `ok`, quer seja uma, quer sejam todas.
- Série repetida no mesmo resultado é rejeitada.
- `complete_listing` é falso por padrão. Só pode ser verdadeiro quando a resposta da fonte enumera todos os limites da conta; cada spec de coletor justifica quando isso vale.
- **Valor fora do contrato** (ex.: 101%): o coletor entrega a série **sem valor**, com o bloqueio informado se houver, e as demais seguem normalmente. Se nenhuma série da resposta tiver valor válido nem bloqueio informado por causa disso, a coleta é `failed` com `invalid_response`. Se a identidade de uma série for inválida, ela é omitida e `complete_listing` fica falso. Arredondamento de fronteira (ex.: `100.0000001`) é tratado e justificado na spec de cada coletor.

### Desativação do harness
Uma coleta iniciada antes da desativação nunca reativa o harness, nem que ele seja reabilitado enquanto ela corre. A garantia não depende do relógio:

- O snapshot tem `generation`, inteiro que começa em 0. **Todo** resultado `disabled` combinado soma 1, também quando o snapshot já está `disabled`.
- Um resultado que não é `disabled` só é aplicado se `result.generation == previous.generation`.
- Reabilitar não muda o snapshot: ele segue `disabled` até o resultado de uma coleta iniciada depois.

Obrigações de quem integra, verificadas nas issues que implementarem a gravação (#9) e a desativação:
- desativar grava a configuração e combina `disabled` **no mesmo trecho sob a trava curta de escrita** (ADR 0002), sem esperar a trava de coleta;
- iniciar uma coleta lê, **juntas e sob a mesma trava**, a configuração de habilitado e a `generation`; harness desabilitado não inicia coleta;
- combinar usa `previous` e `now` lidos depois de obter a trava.

### Combinação com a leitura anterior
`merge_snapshot(previous, result, now)` aplica, nesta ordem:

1. `result.harness` diferente de `previous.harness` é rejeitado.
2. `disabled` é sempre aplicado, sem as verificações 3 e 4.
3. **Desativação:** o resultado é ignorado quando `result.generation != previous.generation`.
4. **Ordem:** o resultado é ignorado quando `attempted_at < previous.status_at <= now`. Com horário igual, é aplicado. Se `previous.status_at > now` (o relógio esteve adiantado), o resultado é aplicado.
5. `status`, `status_at` (= `attempted_at`) e `failure_reason` passam a ser os do resultado.
6. `last_attempt_at` passa a ser `attempted_at`, exceto em `disabled`, que o mantém.
7. As métricas seguem a tabela abaixo.

Resultado ignorado devolve `previous` sem mudança.

| Situação | Métricas e `last_success_at` |
|---|---|
| `ok`, série que veio com valor | substituída (ver renovação oscilante) |
| `ok`, série que veio sem valor e já tinha valor | mantém identidade, valor, `observed_at`, precisão, completude e procedência; vira `unavailable`; adota o bloqueio novo se informado, senão mantém o anterior |
| `ok`, série sem valor antes e agora | substituída; se o bloqueio novo é `unknown`, mantém o anterior |
| `ok` com `complete_listing`, série que não veio | sai do snapshot (o histórico é da #9) |
| `ok` sem `complete_listing`, série que não veio | mantida como `unavailable` |
| `ok` | `last_success_at` = maior `observed_at` entre os valores recebidos; sem nenhum valor, não muda |
| `waiting` | métricas e `last_success_at` sem mudança |
| `failed`, `absent`, `disabled` | métricas mantidas como `unavailable`; o resto e `last_success_at` sem mudança |

- Sem leitura anterior, o resultado é aplicado e o snapshot nasce com a `generation` dele (1 se for `disabled`). `last_success_at` fica ausente fora de `ok`, e `last_attempt_at` fica ausente em `disabled`.
- **Renovação oscilante:** vale quando a série vem com valor, a janela é `fixed` antes e agora, há `resets_at` guardado e ele é **posterior** ao `observed_at` novo. Nesse caso o guardado é mantido se o novo está ausente ou difere dele em até 60 s, para mais ou para menos, inclusive. Fora dessas condições vale o novo.

### Snapshot válido
Estas regras valem na construção de `CollectorSnapshot` e em `from_dict`, e são distintas das do resultado:
- `failure_reason` presente se, e só se, `status` é `failed`;
- séries sem repetição, só do próprio harness, com procedência compatível;
- `generation` inteiro de 0 em diante, e de 1 em diante quando `status` é `disabled`;
- em `failed`, `absent` e `disabled`, toda métrica é `unavailable`;
- `last_attempt_at` só é ausente quando `status` é `disabled`;
- em `ok`, nenhum achado de drift é de quebra; nos demais estados, quaisquer achados guardados são aceitos.

### Obsolescência
Uma métrica sem valor não tem atualidade. Com valor, é `stale` quando qualquer condição vale, e `current` nos demais casos:
1. `resets_at` conhecido e `now >= resets_at` (o instante da renovação já conta), em qualquer tipo de janela;
2. `now - observed_at > idade máxima` (exatamente o limite ainda é atual);
3. `observed_at > now` (relógio inconsistente).

| Coletor | Idade máxima provisória |
|---|---|
| Claude Code | 180 s |
| Codex CLI | 180 s |
| Antigravity | 180 s |
| OpenCode Go | 180 s |

- Todo coletor tem idade máxima positiva; zero, negativa ou ausente é rejeitada.
- Os 180 s são **provisórios**: a origem é a captura do Claude na baseline (`MET-P02` §2.2, `MET-P03` §4.5), e a spec de cada coletor (#5 a #8) valida ou troca o valor.
- A política é configurável por coletor: `evaluate_freshness` recebe a política, e os padrões de um coletor podem ser sobrepostos sem afetar os outros. Um arquivo de configuração para o usuário não faz parte desta issue.

### Schema drift
Cada coletor declara o formato esperado da fonte com quatro tipos de nó:

| Nó | Aceita |
|---|---|
| `Obj` | objeto com campos declarados, cada um obrigatório ou opcional; nomes em `[A-Za-z0-9_.-]{1,64}` |
| `ListOf` | lista de um nó; vazia é válida |
| `MapOf` | objeto de chaves dinâmicas com valores de um nó; vazio é válido |
| `Scalar` | um ou mais de `string`, `integer`, `number`, `boolean` |

Qualquer nó pode permitir `null`. `integer` não aceita booleano nem decimal; `number` aceita inteiro ou decimal finito; NaN e infinito são tipo errado.

| Situação (inclusive na raiz) | Categoria | Efeito |
|---|---|---|
| campo obrigatório ausente | `missing` | quebra |
| tipo errado | `wrong_type` | quebra |
| `null` não permitido | `null_not_allowed` | quebra |
| campos não declarados num `Obj` | `unknown_fields` | aviso |
| campo opcional ausente | — | nada |

- `DriftFinding(path, category, expected, found, count)`. `path` é uma tupla de segmentos: nomes declarados, `*` para chave de mapa e `[]` para item de lista; a raiz é a tupla vazia.
- Tipos esperados: `object`, `list`, `string`, `integer`, `number`, `boolean`. Tipos encontrados: os mesmos, mais `null` e `non_finite`. Um decimal onde se espera `integer` é encontrado como `number`.

| Categoria | `expected` | `found` |
|---|---|---|
| `missing` | tipos do nó, em ordem alfabética | ausente |
| `wrong_type` | tipos do nó, em ordem alfabética | tipo encontrado |
| `null_not_allowed` | tipos do nó, em ordem alfabética | `null` |
| `unknown_fields` | ausente | ausente |

- **Agregação:** há um achado por combinação de `path`, categoria, `expected` e `found`. `count`, sempre de 1 em diante, soma as ocorrências (em `unknown_fields`, os campos não declarados). A saída é ordenada por `path`, categoria e `found`.
- Nenhum achado contém valor, chave de mapa ou **nome de campo desconhecido**.
- Com quebra, o coletor registra `failed` com `schema_drift` e leva os achados no resultado. Sem quebra, segue com `ok` e leva os avisos.
- O resultado tem `drift_findings`, guardado no snapshot para a CLI e a TUI sinalizarem. `ok` e `failed` por `schema_drift` substituem a lista (vazia limpa); os demais estados a mantêm. **No resultado**, são rejeitados: achado de quebra em `ok` e achados em outro estado ou motivo.

### Erros do contrato
Toda entrada inválida, na construção dos objetos, na combinação ou na desserialização, levanta `SnapshotContractError`. A mensagem cita só nomes de campos do próprio contrato. O traceback formatado inteiro, com exceções encadeadas, não contém valor recebido; em `from_dict`, também não contém nome de chave recebido. Um argumento nomeado inexistente na construção direta é erro de programação (`TypeError` do Python) e fica fora desta regra.

### Forma serializada
- Dicionário compatível com JSON, com `schema_version` no topo. Todas as chaves estão sempre presentes; ausente é `null`.
- Todas as datas são normalizadas para UTC e mantêm **microssegundos**; só `resets_at` é truncado para segundos. Formato único: `2026-12-07T15:00:00.000000Z`.
- Durações em segundos inteiros (`window_duration_seconds`).
- `from_dict` exige `schema_version` 1 e rejeita campo extra ou ausente.
- Depois do merge desta issue, **qualquer** mudança na forma serializada sobe `schema_version`.

```json
{
  "schema_version": 1,
  "harness": "claude_code",
  "generation": 0,
  "status": "ok",
  "status_at": "2026-12-07T15:00:00.000000Z",
  "last_attempt_at": "2026-12-07T15:00:00.000000Z",
  "last_success_at": "2026-12-07T14:59:30.000000Z",
  "failure_reason": null,
  "drift_findings": [
    {"path": ["rate_limits"], "category": "unknown_fields", "expected": null, "found": null, "count": 1}
  ],
  "metrics": [
    {
      "account": null,
      "limit_group": "default",
      "window": "5h",
      "window_kind": "fixed",
      "window_duration_seconds": 18000,
      "resets_at": "2026-12-07T18:00:00.000000Z",
      "remaining_percent": 40.0,
      "availability": "available",
      "precision": "native",
      "completeness": "complete",
      "source": "claude_statusline",
      "blocking": "unknown",
      "observed_at": "2026-12-07T14:59:30.000000Z"
    }
  ]
}
```

**Forma de exibição:** `to_display_dict(snapshot, policies, now)` devolve a forma serializada acrescida de `generated_at` no topo e de `freshness` (`current`, `stale` ou `null`) em cada métrica. É a base do `--json` da #10, só de saída: `from_dict` a rejeita e ela nunca é gravada.

## Telas
nenhuma (Interface: não)

## Critérios de aceite
| ID | Critério | Verificação |
|---|---|---|
| CA1 | Identidades que diferem em harness, conta (inclusive ausente × nomeada), grupo ou janela são séries diferentes; `cycle_key` muda com `resets_at` em janela `fixed` e é ausente em `rolling`, `unknown` ou sem `resets_at` | unitário `tests/core/test_snapshot.py` |
| CA2 | Matriz parametrizada: cada disponibilidade com valor combina com todos os valores de precisão, completude e bloqueio, e a atualidade é calculada sem alterar nenhum deles | unitário `test_snapshot.py`, `test_staleness.py` |
| CA3 | `remaining_percent` aceita 0 e 100 e rejeita negativo, acima de 100, NaN, infinito e booleano; `available` sem valor, `waiting` com valor e `observed_at` sem valor (ou valor sem `observed_at`) são rejeitados | unitário `test_snapshot.py` |
| CA4 | Na construção, combinação, serialização, desserialização e exibição, valor ausente permanece ausente e o bloqueio nunca é inferido: só muda com um bloqueio entregue pela fonte, na combinação (`0%` com `unknown` continua `unknown`) | unitário `test_snapshot.py`, `test_merge.py`, `test_serialization.py` |
| CA5 | Cada regra de "Identidade da franquia" e cada par válido de `window` tem casos aceitos e rejeitados, inclusive `""`, `05h`, `300m`, `24h`, `rolling` com `fixed`, `weekly` com duração, `window_duration` zero, negativa ou divergente, e procedência de outro harness | unitário `test_snapshot.py` |
| CA6 | Datas sem fuso são rejeitadas; com outro fuso, são normalizadas para UTC; as datas mantêm microssegundos, exceto `resets_at`, truncado para segundos | unitário `test_snapshot.py` |
| CA7 | Snapshot com série repetida ou métrica de outro harness, e combinação com harness diferente, são rejeitados | unitário `test_snapshot.py`, `test_merge.py` |
| CA8 | São rejeitados: cada combinação proibida da tabela "Resultado de uma coleta", `ok` sem métricas, série repetida, `unavailable` com valor, achado de quebra em `ok` e achados em estado ou motivo indevido | unitário `test_merge.py` |
| CA9 | Falha após sucesso preserva métricas e `last_success_at`, atualiza `last_attempt_at` e registra o motivo; o sucesso seguinte limpa o motivo | unitário `test_merge.py` |
| CA10 | Série em 40% que volta sem valor num `ok` mantém 40% e o `observed_at`, como `unavailable`, tanto sozinha quanto com todas as séries sem valor; `blocked` informado substitui `free` e `unknown` não o apaga; `last_success_at` não muda sem valores | unitário `test_merge.py` |
| CA11 | Listagem completa remove séries que sumiram; incompleta (o padrão) as mantém como `unavailable` | unitário `test_merge.py` |
| CA12 | `waiting`, `failed`, `absent` e `disabled`, com e sem leitura anterior, produzem os campos das tabelas de combinação | unitário `test_merge.py` |
| CA13 | `last_success_at` é o maior `observed_at` recebido, também em listagem incompleta; ler agora uma captura de ontem registra ontem | unitário `test_merge.py` |
| CA14 | Na mesma `generation`, resultado anterior a `status_at` é ignorado, com horário igual é aplicado e com `status_at` no futuro é aplicado | unitário `test_merge.py` |
| CA15 | Renovação oscilante: -60 s e +60 s mantêm o guardado, 61 s adota o novo; `resets_at` novo ausente mantém o guardado; guardado já vencido no `observed_at` novo ou mudança de `window_kind` adotam o novo | unitário `test_merge.py` |
| CA16 | Nos quatro coletores, 180 s é `current` e acima disso é `stale`; sobrepor a política de um não altera os outros; idade máxima zero, negativa ou ausente é rejeitada | unitário `test_staleness.py` |
| CA17 | `now >= resets_at` e `observed_at` no futuro são `stale`; métrica sem valor não tem atualidade | unitário `test_staleness.py` |
| CA18 | Serializar e desserializar devolve um snapshot igual; a saída tem as chaves do exemplo, todas presentes, sem `freshness` | unitário `test_serialization.py` |
| CA19 | `to_display_dict` acrescenta só `generated_at` e `freshness`, e `from_dict` rejeita essa forma | unitário `test_serialization.py` |
| CA20 | Versão desconhecida, campo extra, campo ausente ou valor inválido levantam `SnapshotContractError`; o traceback formatado não contém um segredo sintético usado como valor (construção e `from_dict`) nem como nome de campo (`from_dict`) | unitário `test_serialization.py`, `test_snapshot.py` |
| CA21 | O verificador classifica cada linha das tabelas de "Schema drift" nos quatro nós, aninhados e na raiz, com `expected`, `found`, `count`, agregação e ordem como especificados | unitário `test_drift.py` |
| CA22 | Um segredo curto alfanumérico como valor, como chave de mapa e como nome de campo desconhecido não aparece em nenhum achado | unitário `test_drift.py` |
| CA23 | Os `drift_findings` são guardados, limpos e mantidos conforme a regra, e sobrevivem à serialização | unitário `test_merge.py`, `test_serialization.py` |
| CA24 | `make lint` e `make test` passam, `metreo.core` respeita a fronteira de camadas e o projeto segue sem dependências de runtime | comandos + leitura de `pyproject.toml` |
| CA25 | Coleta iniciada antes da desativação é ignorada, com resultado `ok` ou `failed`: sem reabilitar; reabilitando durante a coleta; depois de uma coleta nova já aplicada; após desativar duas vezes; sem snapshot anterior; e com o relógio atrasado em relação a `status_at` | unitário `test_merge.py` |
| CA26 | `disabled` é sempre aplicado e soma 1 em `generation`; coleta iniciada depois da reabilitação é aplicada | unitário `test_merge.py` |
| CA27 | Cada regra de "Snapshot válido" é rejeitada quando violada, na construção e em `from_dict` | unitário `test_snapshot.py`, `test_serialization.py` |
| CA28 | Numa resposta com uma série de valor inválido entregue sem valor, as outras são atualizadas e a anterior é preservada | unitário `test_merge.py` |

## Fora de escopo
- Gravação em disco, travas, histórico, retenção e poda (#9).
- Coletores reais, formato esperado de cada fonte, detecção de instalação, uso de `complete_listing` e validação da idade máxima (#5 a #8).
- Onde o usuário desabilita um harness, arquivo de configuração, comando `--json` e TUI (#10 a #12).
- ICS, saúde dos provedores e alertas (M2).

## Desenho técnico
**Arquivos e módulos** (todos novos; hoje não há consumidores):
- `src/metreo/core/snapshot.py`: enums, `QuotaIdentity`, `QuotaMetric`, `CollectorSnapshot`, `SnapshotContractError`.
- `src/metreo/core/merge.py`: `CollectionResult` e `merge_snapshot`.
- `src/metreo/core/staleness.py`: `StalenessPolicy`, `DEFAULT_POLICIES` e `evaluate_freshness`.
- `src/metreo/core/serialization.py`: `to_dict`, `from_dict` e `to_display_dict`.
- `src/metreo/core/drift.py`: nós de formato, `DriftFinding` e `check_shape`.
- `tests/core/test_{snapshot,merge,staleness,serialization,drift}.py`.

**Dados:** nenhuma gravação.

**Interfaces** (`?` = pode ser ausente):
- `QuotaIdentity(harness, account?, limit_group, window, window_kind, window_duration?, resets_at?)`, com `series_key` e `cycle_key?`.
- `QuotaMetric(identity, remaining_percent?, availability, precision, completeness, source, blocking, observed_at?)`.
- `CollectionResult(harness, status, attempted_at, generation, metrics=(), complete_listing=False, failure_reason?, drift_findings=())`.
- `CollectorSnapshot(harness, generation, status, status_at, metrics, last_attempt_at?, last_success_at?, failure_reason?, drift_findings)`.
- `merge_snapshot(previous?, result, now) -> CollectorSnapshot`.
- `evaluate_freshness(metric, policy, now) -> Freshness?`.
- `check_shape(payload, shape) -> tuple[DriftFinding, ...]`; a categoria diz se é quebra.
- `FailureReason`: `timeout`, `process_error`, `network_error`, `auth_error`, `http_error`, `invalid_response`, `schema_drift`, `internal_error`.

**Decisões:**
- Contrato em `metreo.core` (recomendação da triagem), porque o ADR 0001 reserva a camada para contratos neutros. Alternativa descartada: `metreo.collectors`, que `storage` e `intelligence` não podem importar.
- Esta issue define modelo, serialização e combinação; o disco fica na #9 (recomendação da triagem). A #9 deve combinar sob a trava de escrita (ADR 0002). Alternativa descartada: gravar aqui.
- O verificador de drift é testado com formatos sintéticos; os reais entram nas issues dos coletores (recomendação da triagem). Alternativa descartada: fixar os quatro agora.
- Idade máxima obrigatória, 180 s provisórios nos quatro, configurável por coletor e validada nas specs deles (pedido do usuário). Alternativa descartada: sem prazo nos três coletores ativos, que mostraria dado de dias como atual.
- Os padrões ficam em `core`, porque `intelligence` e as interfaces precisam deles e não podem depender dos coletores para isso; as #5 a #8 alteram essa tabela se a validação pedir. Alternativa descartada: política declarada dentro de cada coletor.
- Seis atributos do PRD, com `partial` só em completude (recomendação da triagem). Alternativa descartada: os cinco do `MET-P04`.
- Atualidade calculada na leitura, fora do disco e presente na forma de exibição. Alternativa descartada: campo persistido, que envelheceria errado.
- Nenhum resultado troca um valor por "nada" e `ok` sem métricas é inválido; a exceção é a remoção por listagem completa. Alternativa descartada: substituição integral.
- Bloqueio informado entra mesmo sem percentual, para não esconder um esgotamento. Alternativa descartada: preservar o bloqueio antigo junto do valor.
- Valor fora do contrato invalida só a própria série. Alternativa descartada: falhar a coleta inteira, que congelaria as franquias válidas.
- Desativação protegida por `generation`, porque horários não bastam com relógio corrigido ou reabilitação durante a coleta. Alternativa descartada: só comparar `status_at`.
- Ciclo só em janela `fixed`. Alternativa descartada: ciclo por qualquer `resets_at`, que numa janela móvel mudaria a cada coleta.
- Listagem completa remove séries que sumiram, para não acumular franquias extintas ou de contas antigas. Alternativa descartada: manter sempre.
- Tolerância de 60 s em `resets_at` de janela fixa, aplicada na combinação, que é onde há leitura anterior. Alternativa descartada: deixar a estabilização com o coletor.
- Motivo da falha e procedência são códigos fechados. Alternativa descartada: texto livre filtrado, que pode deixar passar segredo.
- `dataclasses` imutáveis e `enum` da biblioteca padrão, mantendo `dependencies = []`. Alternativa descartada: `pydantic`.

**Fontes da documentação:**
- Python 3.14, só biblioteca padrão (`dataclasses`, `enum`, `datetime`, `math`, `re`) — não verificada.

**ADR:** [docs/adr/0003-contrato-de-snapshot.md](../docs/adr/0003-contrato-de-snapshot.md) (proposto).

## Testes
Testes unitários com relógio passado por parâmetro e dados sintéticos, conforme a tabela de critérios. `tests/test_architecture.py` já cobre os módulos novos. Comandos: `make lint`, `make test`.

## Passos de produção
nenhum

## Riscos e dúvidas
- Os formatos reais das quatro fontes não foram observados nesta issue e podem exigir ajuste do contrato nas #5 a #8.
- Sem daemon, leituras com mais de 180 s aparecem como `stale` quando nada coleta; é intencional, mas precisa ser validado no uso.
- A restrição de caracteres de `account` não distingue um identificador de um token; a garantia depende de cada coletor e dos testes dele.
- Renovação informada como "faltam N segundos" que oscile mais de 60 s ainda gera ciclos falsos.
- Janelas `rolling` e `unknown` não têm `cycle_key`: o alerta crítico "por ciclo de janela" (F8, #16) precisará de outro critério para elas, como a histerese.
- Se a fonte passar a informar a duração de uma janela antes nomeada, a série muda e o histórico se divide.
- Um bloqueio adotado sem percentual não tem horário próprio: a atualidade mostrada continua a do percentual preservado.
- A proteção da desativação depende das três obrigações de integração, e nenhuma issue do backlog cita hoje a ação de desativar um harness: ela precisa ser atribuída a uma delas, ou a uma nova, antes de existir na interface. Se o estado for perdido por corrupção, a #9 decide como recuperar a `generation`.

## Histórico
- 2026-12-07: criação.
- 2026-12-07: ajuste pedido pelo usuário após revisão independente (B1, B2, I1 a I11 e S1 a S5). Idade máxima de 180 s provisória nos quatro coletores, configurável por coletor e sujeita à validação nas specs deles. CAs renumerados (CA1 a CA24).
- 2026-12-07: ajuste pedido pelo usuário após a segunda revisão (N1 a N12). Em N3, coleta iniciada antes da desativação não reativa o harness, inclusive com reabilitação durante a coleta (`generation`). CAs incluídos: CA25 a CA28.

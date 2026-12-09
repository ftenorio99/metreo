# SPEC-9: Persistência local compartilhada

**Issue:** #9 · **PRD:** F3, F2 · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-09

## Contexto

F3 exige snapshots, histórico básico e estado de deduplicação persistentes, privados e limitados. A SPEC-4 define snapshots e merge; o ADR 0002 define diretório local, escrita atômica e travas. Os coletores Codex, Antigravity e OpenCode Go já escrevem snapshots independentes; Claude Code mantém captura própria e produz `CollectionResult` na leitura.

## Objetivo

Disponibilizar em `metreo.storage` operações locais seguras e limitadas para snapshots existentes, histórico de franquia e deduplicação de alertas, com recuperação explícita e sem dependência de daemon.

## Comportamento esperado

- Manter `files.state_dir()` e os caminhos e schema dos snapshots atuais; seus consumidores e o merge da SPEC-4 continuam compatíveis. Preservar separação entre `collect.lock` e `snapshot.lock`; nunca manter trava durante rede ou subprocesso. Claude continua usando captura passiva e seu contrato atual.
- Histórico fica em `<state>/<harness>/history.json`, com `history.lock` por harness. Versão 1 contém `schema_version` e lista `entries`; cada entrada é um objeto contendo somente identidade e os campos serializados da métrica da SPEC-4, inclusive `observed_at`, sem resposta bruta, credencial, prompt ou texto arbitrário. Aceitar somente métricas com valor e horário, validadas por `QuotaMetric` e compatíveis com o harness. A chave de deduplicação é `(series_key, observed_at)`; repetição idêntica é ignorada, repetição com dados diferentes é erro sem alterar o arquivo.
- A gravação do histórico é explícita pela API de armazenamento, não acoplada automaticamente aos coletores nesta issue. O consumidor fornece observações normalizadas; a escrita de snapshot e a de histórico são operações separadas, sem garantia transacional entre elas. Uma falha no histórico não desfaz snapshot confirmado. Os futuros consumidores podem repetir uma entrada com segurança.
- Reter entradas com `observed_at >= now - 30 dias`, inclusive o limite, e no máximo as 10.000 mais recentes por harness; ordenar por horário e chave estável para empate. O instante `now` é UTC injetável. Rejeitar observações futuras e entradas inválidas sem alteração. A poda ocorre na gravação sob trava; leituras filtram pelo mesmo limite sem alterar disco. Lista vazia é válida.
- Deduplicação fica em `<state>/alerts/dedup.json` com `dedup.lock`, schema versão 1. API recebe identificador de evento hexadecimal minúsculo de 64 caracteres, calculado pelo chamador a partir de identidade canônica, sem texto ou credencial, e instante UTC. `claim` faz leitura, poda, teste e inserção sob a mesma trava: devolve `True` apenas à primeira chamada para o identificador, inclusive entre processos e reinicializações; duplicata devolve `False` e não renova o instante. Não aceita instantes futuros. A issue #16 define o significado dos eventos, os identificadores canônicos e a histerese; esta API apenas persiste e disputa identificadores.
- Reter identificadores por 30 dias, inclusive o limite. Purgar os mais antigos antes de inserir; ao atingir 10.000 entradas ainda válidas, rejeitar nova inserção com erro, sem remover identificadores válidos. No instante imediatamente posterior ao limite, o identificador expirado pode ser reivindicado novamente. As garantias de deduplicação duram somente esse período; a issue #16 deve respeitar essa janela.
- Diretórios criados pelo armazenamento são `0700`, arquivos e travas `0600`, inclusive sob `umask` permissiva. Arquivos novos são gravados com temporário no mesmo diretório, `fsync` e `os.replace`, sem truncar o anterior. Limpar temporários órfãos apenas sob a trava correspondente. `history.lock` e `dedup.lock` têm prazo de 5 s monotônicos, incluindo o próprio limite; timeout e erro de sistema propagam erro sanitizado, sem gravar dados parciais.
- Ausência de histórico ou deduplicação significa coleção vazia. JSON inválido, schema desconhecido, dados inválidos ou tamanho superior a 8 MiB produzem erro explícito sanitizado; leitura e escrita preservam o arquivo e não o reinicializam automaticamente. Um arquivo corrompido de um domínio não altera os demais. Para recuperar, o usuário pode mover o arquivo danificado fora do diretório de estado e reiniciar o domínio vazio; o histórico ou deduplicação anteriores não são recuperados automaticamente.
- Snapshot ausente mantém o comportamento atual. Snapshot inválido ou desconhecido continua retornando `None` na API legada; a nova API de armazenamento deve expor erro distinto para impedir sobrescrita automática de snapshot corrompido. Na perda de um snapshot, não reconstruir `generation` pelo histórico: bloquear atualização daquele harness até recuperação explícita. Recuperação administrativa exige que o usuário pare coletores, mova o snapshot danificado e reinicie o estado; a geração anterior não pode ser comprovada e coletas antigas devem ter terminado antes da reinicialização. Não alterar arquivos de credenciais de terceiros.

## Telas

nenhuma (Interface: não)

## Critérios de aceite

| ID | Critério | Verificação |
|---|---|---|
| CA1 | Os quatro coletores preservam seus contratos e snapshots existentes da SPEC-4 continuam legíveis; leitura não dispara coleta | testes de integração dos coletores e armazenamento |
| CA2 | Histórico valida harness, identidade, valor e UTC, preserva atributos da métrica e não grava campos arbitrários | testes unitários de histórico e dados sintéticos secretos |
| CA3 | Repetição idêntica é idempotente; mesma série/instante com dados diferentes falha sem mudança; séries e contas distintas não colidem | testes de histórico |
| CA4 | Retenção inclui exatamente 30 dias, exclui mais antigo, rejeita futuro e limita a 10.000 com desempate determinístico | testes com relógio injetável e limites |
| CA5 | `claim` retorna uma única vitória por identificador entre processos e reinicializações; duplicata não renova prazo | testes de concorrência multiprocesso |
| CA6 | Deduplicação mantém o limite de 30 dias inclusivo, rejeita futuro e falha sem perda ao atingir 10.000 identificadores válidos | testes de fronteira e limite |
| CA7 | Arquivos e diretórios privados, gravação atômica e limpeza de temporários sob trava resistem a falha injetada e processos simultâneos | testes de sistema de arquivos e subprocessos |
| CA8 | Travas isoladas por domínio, com prazo de 5 s, não ficam ocupadas por operações externas; escritas concorrentes não perdem entradas | testes multiprocesso e relógio monotônico |
| CA9 | Ausência, corrupção, versão desconhecida, excesso de 8 MiB e erro de sistema seguem o contrato sem apagar ou vazar conteúdo; demais domínios continuam legíveis | testes de recuperação e isolamento |
| CA10 | Snapshot corrompido não é substituído automaticamente; recuperação explícita e pré-condição de coletores parados ficam documentadas; a geração nunca é inferida do histórico | testes e leitura da documentação |
| CA11 | `make lint` e `make test` passam; fronteiras de camadas permanecem e nenhuma dependência de runtime é adicionada | comandos e teste arquitetural |

## Fora de escopo

- Motor de alertas, histerese e geração de identidade de evento (#16); integração visual (#10 a #12 e #17).
- Instalação de daemon, migração de credenciais, coleta adicional ou histórico de tokens e custos.

## Desenho técnico

**Arquivos e módulos:** manter `src/metreo/storage/files.py` e `snapshots.py`; acrescentar módulos de histórico e deduplicação em `src/metreo/storage/`, validação e testes em `tests/`. Adaptar as interfaces dos três coletores ativos para distinguir snapshot inválido de ausente sem mudar protocolo externo; preservar `src/metreo/interfaces/cli/claude.py` e seu arquivo `capture.json`. Atualizar a documentação de recuperação no `README.md`. O pacote `src/metreo` já é incluído pelo hatchling em `pyproject.toml`.

**Dados:** JSON UTF-8 versionado; registros de histórico limitados por harness e identificadores de alerta limitados globalmente. Não gravar dados de origem brutos. Snapshot existente mantém schema versão 1.

**Interfaces:** `read_history(harness, now)` retorna tupla ordenada de métricas válidas; `append_history(harness, metrics, now)` valida e atualiza atomicamente; `claim(event_id, now)` retorna booleano. Erros específicos de corrupção, limite e trava distinguem falhas sem incluir entrada recebida. Não expor caminhos fornecidos por dados de entrada.

**Decisões:**
- Arquivos privados com `flock` e substituição atômica, particionados por domínio (recomendação da triagem), como no ADR 0002. Alternativa: banco cliente-servidor.
- Histórico e deduplicação com janela de 30 dias e teto de 10.000 (recomendação da triagem); recusas protegem deduplicação ainda vigente. Alternativa: crescimento ilimitado ou descarte silencioso de identificadores ativos.
- Não prometer transação entre snapshot e histórico: leitores e integrações atuais mantêm seu contrato e registros históricos são idempotentes. Alternativa: migração de todos os estados para banco único.
- Snapshot inválido é erro na API nova e não é sobrescrito, para evitar ressuscitar `generation` sem evidência. Alternativa: tratar corrupção como ausência e aceitar coleta antiga.

**Fontes da documentação:**
- Python 3.14 — [`os.replace`](https://docs.python.org/3.14/library/os.html#os.replace) e [`fcntl.flock`](https://docs.python.org/3.14/library/fcntl.html#fcntl.flock); primitivas disponíveis no Linux, travas cooperativas entre processos participantes.
- `gh` 2.106.0 — documentação local de `gh issue comment --help`, `gh issue edit --help` e `gh api --help` para publicação.

**ADR:** `docs/adr/0004-persistencia-historico-alertas.md` (proposto).

## Testes

Exercitar entradas válidas, inválidas e dados sintéticos sensíveis, relógios controlados, fronteiras de retenção, corrupção e falhas injetadas. Processos independentes disputam escrita, leitura e `claim`. Executar `make lint` e `make test` e manter os testes atuais dos coletores.

## Passos de produção

nenhum

## Riscos e dúvidas

- Operações em domínios distintos não são atômicas em conjunto; o histórico pode não incluir a última leitura quando a aplicação falha entre as duas operações.
- A validade de 30 dias da deduplicação precisa ser considerada pela futura issue #16.
- Recuperação de snapshot corrompido exige parar os coletores antes de reiniciar a geração.

## Histórico

- 2026-12-09: criação.

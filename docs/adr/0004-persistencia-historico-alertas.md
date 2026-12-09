# ADR 0004: Persistência de histórico e deduplicação

**Status:** proposto · **Data:** 2026-12-09 · **Origem:** issue #9

## Contexto

F3 exige histórico limitado e estado compartilhado de deduplicação, além dos snapshots existentes. As superfícies futuras precisam acessar esses dados sem daemon e sem depender da implementação dos coletores.

## Decisão

Usar arquivos JSON versionados sob o diretório de estado local, particionados por harness para histórico e em um arquivo próprio para deduplicação. Atualizações fazem leitura, validação, poda e substituição atômica sob trava cooperativa própria. Os snapshots existentes continuam no formato da SPEC-4 e usam suas travas atuais. A SPEC-9 define limites, contratos e tratamento de corrupção.

## Alternativas consideradas

- SQLite: oferece transações entre registros, mas exigiria migração e outro protocolo de coordenação para dados que já usam arquivos e `flock`.
- Arquivos de log append-only: simplificam a inserção, mas exigem compactação e recuperação de registros parciais.

## Consequências

A solução mantém a instalação sem dependências adicionais e permite leitores sem daemon. Cada arquivo tem limites de tamanho e contagem para limitar a reescrita; não existe transação entre arquivos distintos.

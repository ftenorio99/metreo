# ADR 0004: Persistência de histórico e deduplicação

**Status:** proposto · **Data:** 2026-12-09 · **Origem:** issue #9

## Contexto

F3 exige histórico limitado e estado compartilhado de deduplicação, além dos snapshots existentes. As superfícies futuras precisam acessar esses dados sem daemon e sem depender da implementação dos coletores.

## Decisão

Usar arquivos JSON versionados sob o diretório de estado local, particionados por harness para histórico e em um arquivo próprio para deduplicação. Atualizações fazem leitura, validação, poda e substituição atômica sob trava cooperativa própria. Os snapshots existentes continuam no formato da SPEC-4 e usam suas travas atuais. A SPEC-9 define limites, contratos e tratamento de corrupção.

As identidades textuais no histórico usam HMAC-SHA256 com chave aleatória persistida no Secret Service local e domínios separados por campo. O histórico pode ser consultado usando a identidade original ou a pseudonimizada; snapshots mantêm o formato atual. O adaptador do Secret Service fica em `metreo/secret_store.py`, na raiz do pacote, e não em `metreo/storage` como sugeria o desenho da SPEC-9: assim `storage` e `collectors` o importam sem que um dependa do outro, e os caminhos antigos continuam como reexport. Sem a chave, o histórico existente não pode ser associado a novas observações e não se gera uma chave substituta silenciosamente.

## Alternativas consideradas

- SQLite: oferece transações entre registros, mas exigiria migração e outro protocolo de coordenação para dados que já usam arquivos e `flock`.
- Arquivos de log append-only: simplificam a inserção, mas exigem compactação e recuperação de registros parciais.
- Hash sem chave ou identidade literal: permitem adivinhar identidades de baixa entropia ou podem registrar credenciais em texto plano.

## Consequências

A solução mantém a instalação sem dependências adicionais e permite leitores sem daemon. Cada arquivo tem limites de tamanho e contagem para limitar a reescrita; não existe transação entre arquivos distintos. Um horário gravado posterior ao relógio atual (relógio que regrediu) não é tratado como corrupção: a leitura o oculta até o relógio alcançá-lo e a escrita o preserva; só observações novas no futuro são recusadas.

O acesso ao histórico depende de um cofre Secret Service disponível e do backup da chave. O HMAC reduz exposição em arquivos de estado, mas quem obtiver a chave pode testar identidades candidatas.

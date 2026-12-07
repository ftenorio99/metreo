# ADR 0003: Contrato de snapshot versionado em `metreo.core`

**Status:** proposto · **Data:** 2026-12-07 · **Origem:** issue #4

## Contexto
Coletores, persistência, inteligência e interfaces precisam trocar leituras de franquia sem importar uns aos outros ([ADR 0001](0001-stack-python-ubuntu-gnome.md)). O PRD (F2) exige identidade inequívoca, atributos ortogonais, preservação da última leitura válida e detecção de *schema drift*.

## Decisão
O contrato vive em `metreo.core`, com `dataclasses` imutáveis da biblioteca padrão e forma serializada com `schema_version`. A atualidade é calculada na leitura e aparece só na forma de exibição. Nenhum resultado de coleta troca um valor válido por "nada" (a exceção é a série que sumiu de uma listagem completa), cada desativação avança um contador `generation` que invalida as coletas em andamento, o motivo de falha e a procedência são códigos fechados e o bloqueio nunca é inferido do percentual.

As políticas padrão de obsolescência ficam em `core`, uma por coletor, com idade máxima obrigatória e sobreponível individualmente. O valor inicial de 180 s nos quatro é **provisório**. Os detalhes estão em [SPEC-4](../../specs/SPEC-4.md).

## Alternativas consideradas
| Alternativa | Por que não |
|---|---|
| Dicionários livres entre as camadas | Sem validação, ausência ou erro poderiam virar `0%` sem ninguém notar. |
| `pydantic` | Acrescenta a primeira dependência de runtime para uma validação pequena. |
| Atualidade gravada no snapshot | Ficaria errada com a passagem do tempo sem nova coleta. |
| Coletor sem idade máxima | Um dado de dias apareceria como atual quando nada coleta. |
| Política declarada dentro de cada coletor | `intelligence` e as interfaces não deveriam depender dos coletores para avaliar uma leitura. |

## Consequências
- **Mais fácil:** testar coletores e interfaces isoladamente contra o mesmo contrato.
- **Mais difícil:** depois do merge da #4, qualquer mudança na forma serializada exige subir `schema_version`.
- **Passa a ser obrigatório:** todo coletor produzir o contrato, declarar o formato esperado da fonte, justificar quando marca a listagem como completa e, na própria spec, validar ou trocar a idade máxima provisória. Quem desativa um harness e quem inicia uma coleta o faz sob a trava curta de escrita do [ADR 0002](0002-coordenacao-estado-compartilhado-local.md), conforme a SPEC-4. Isso amplia o uso dessa trava, que o ADR 0002 previa só para a escrita: ela passa a cobrir também a leitura conjunta da configuração com a `generation` e a leitura que antecede a combinação.

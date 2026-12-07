# ADR 0003: Contrato de snapshot versionado em `metreo.core`

**Status:** proposto · **Data:** 2026-12-07 · **Origem:** issue #4

## Contexto
Coletores, persistência, inteligência e interfaces precisam trocar leituras de franquia sem importar uns aos outros ([ADR 0001](0001-stack-python-ubuntu-gnome.md)). O PRD (F2) exige identidade inequívoca, atributos ortogonais, preservação da última leitura válida e detecção de *schema drift*.

## Decisão
O contrato vive em `metreo.core`, com `dataclasses` imutáveis da biblioteca padrão e forma serializada com `schema_version`. A atualidade é calculada na leitura, o motivo de falha é um código fechado e o bloqueio nunca é inferido do percentual. Os detalhes estão em [SPEC-4](../../specs/SPEC-4.md).

## Alternativas consideradas
| Alternativa | Por que não |
|---|---|
| Dicionários livres entre as camadas | Sem validação, ausência ou erro poderiam virar `0%` sem ninguém notar. |
| `pydantic` | Acrescenta a primeira dependência de runtime para uma validação pequena. |
| Atualidade gravada no snapshot | Ficaria errada com a passagem do tempo sem nova coleta. |

## Consequências
- **Mais fácil:** testar coletores e interfaces isoladamente contra o mesmo contrato.
- **Mais difícil:** mudar a forma serializada exige subir `schema_version`.
- **Passa a ser obrigatório:** todo coletor produzir o contrato e declarar a própria política de obsolescência e o formato esperado da fonte.

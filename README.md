# METREO

**AI Resource Intelligence**

Produto independente, *local-first* e focado em Linux (Ubuntu/GNOME) voltado ao monitoramento, mensuração e inteligência de consumo de recursos de inteligência artificial.

Desenvolvido utilizando a metodologia Fábrica Next (sem exigir sua instalação ou execução para funcionar).

## Estado do projeto

Fundação do marco M1 em construção (Python 3.14 + `uv`, fronteira lógica entre camadas verificada em testes, `Makefile` e CI).

- Especificação do produto: [docs/prd.md](docs/prd.md)
- Decisões de arquitetura:
  - [ADR 0001 — Stack Python 3.14, uv e fronteira de 4 camadas](docs/adr/0001-stack-python-ubuntu-gnome.md)
  - [ADR 0002 — Coordenação de estado compartilhado em disco local](docs/adr/0002-coordenacao-estado-compartilhado-local.md)

## Estrutura inicial

```text
src/metreo/
├── __init__.py          # Metadados do pacote (__version__)
├── __main__.py          # Entrada `python -m metreo`
├── core/                # Contratos neutros e utilitários compartilhados
├── collectors/          # Camada de coleta de dados
├── storage/             # Camada de persistência e coordenação local
├── intelligence/        # Camada de inteligência operacional
└── interfaces/          # Agregador neutro de superfícies (headless)
    ├── cli/             # Interface de linha de comando (`metreo`)
    ├── tui/             # Espaço reservado para a TUI (M1/F5)
    └── gnome/           # Espaço reservado para o indicador GNOME (M4/F12)
```

## Desenvolvimento

Pré-requisitos: Python 3.14 (`.python-version`) e [`uv`](https://docs.astral.sh/uv/).

```bash
make install   # Sincroniza o ambiente a partir de uv.lock (uv sync --frozen)
make lint      # Executa ruff check e ruff format --check
make test      # Executa a suíte pytest (estrutura, fronteiras AST e CLI)
```

Execução mínima da CLI:

```bash
uv run metreo --version
uv run python -m metreo --version
```

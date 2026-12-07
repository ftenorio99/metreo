# SPEC-3: Estrutura inicial do projeto, fronteira lógica entre camadas (coleta, persistência, inteligência, interfaces) e registro da decisão de stack e coordenação de estado compartilhado considerando a futura integração GNOME e distribuição Ubuntu

**Issue:** #3 · **PRD:** base (M1 · item 1) · **Fonte do escopo:** — · **Classe:** implementacao-complexa · **Tamanho:** G
**Status:** rascunho · **Atualizada em:** 2026-12-07

## Contexto
O METREO (*AI Resource Intelligence*) é um produto independente, *local-first* e focado em Linux (Ubuntu/GNOME) para monitoramento, mensuração e inteligência de consumo de recursos de inteligência artificial (`docs/prd.md`). Esta issue corresponde ao item 1 do fatiamento do marco M1 e estabelece a fundação técnica da qual dependem todas as entregas seguintes (F1–F14): a escolha definitiva da stack, o modelo de coordenação de estado compartilhado, a estrutura de código com fronteira lógica verificável entre as 4 camadas, o `Makefile` e o CI do PR. As decisões aqui especificadas consolidam os achados de engenharia de `docs/pesquisas/MET-P02-engenharia-e-reaproveitamento.md` (§2.1 e §9) e respondem às duas primeiras perguntas em aberto do `docs/prd.md`.

## Objetivo
O repositório passa a contar com o esqueleto instalável do pacote Python 3.14 (`src/metreo/`) com fronteira lógica de 4 camadas verificada automaticamente em testes, os dois ADRs de stack e coordenação de estado compartilhado, o `Makefile` (`install`, `lint`, `test`) e o workflow de CI em GitHub Actions verdes.

## Comportamento esperado
1. **Estrutura modular em 4 camadas + núcleo compartilhado:** o pacote `src/metreo/` expõe os subpacotes `core/`, `collectors/`, `storage/`, `intelligence/` e `interfaces/` (com `interfaces/cli/`, `interfaces/tui/` e `interfaces/gnome/`), prontos para receber as implementações de F1–F14 sem acoplamento indevido e sem qualquer dependência da Fábrica Next.
2. **Verificação automática de fronteiras arquiteturais:** a suíte de testes (`tests/test_architecture.py`) analisa a AST de todos os módulos `.py` sob `src/metreo/` (tratando imports absolutos e relativos) e falha se ocorrer qualquer violação da matriz de dependências abaixo:

| Camada / Módulo | Pode importar (dentro de `metreo`) | Proibido importar |
|---|---|---|
| `metreo` (`__init__.py`) | apenas `metreo` raiz | `core`, `collectors`, `storage`, `intelligence`, `interfaces` |
| `metreo.__main__` | `metreo` raiz, `metreo.interfaces.cli` | `core`, `collectors`, `storage`, `intelligence`, `interfaces.tui`, `interfaces.gnome` |
| `metreo.core` | `metreo` raiz, `metreo.core` | `collectors`, `storage`, `intelligence`, `interfaces` |
| `metreo.collectors` | `metreo` raiz, `metreo.core`, `metreo.collectors` | `storage`, `intelligence`, `interfaces` |
| `metreo.storage` | `metreo` raiz, `metreo.core`, `metreo.storage` | `collectors`, `intelligence`, `interfaces` |
| `metreo.intelligence` | `metreo` raiz, `metreo.core`, `metreo.intelligence` | `collectors`, `storage`, `interfaces` |
| `metreo.interfaces` (`__init__.py`) | `metreo` raiz, `metreo.core` | `interfaces.cli`, `interfaces.tui`, `interfaces.gnome`, `collectors`, `storage`, `intelligence` |
| `metreo.interfaces.cli` | `metreo` raiz, `core`, `collectors`, `storage`, `intelligence`, `interfaces.cli` | `interfaces.tui`, `interfaces.gnome` |
| `metreo.interfaces.tui` | `metreo` raiz, `core`, `collectors`, `storage`, `intelligence`, `interfaces.tui` | `interfaces.cli`, `interfaces.gnome` |
| `metreo.interfaces.gnome` | `metreo` raiz, `core`, `collectors`, `storage`, `intelligence`, `interfaces.gnome` | `interfaces.cli`, `interfaces.tui` |

3. **Ponto de entrada mínimo da CLI:** executar `uv run metreo --version` ou `uv run python -m metreo --version` imprime `metreo <versão>` (lida de `metreo.__version__`) em `stdout` com código de saída `0`, sem exigir sessão gráfica ou bibliotecas GTK/GI. Invocar `metreo` sem argumentos imprime a ajuda/uso em `stdout` e retorna `0`. Passar um argumento desconhecido (ex.: `metreo --invalido`) retorna código de saída `2` (diferente de zero) com mensagem de erro/uso em `stderr`.
4. **Automação local e CI:** `make install` sincroniza o ambiente a partir de `uv.lock` (`uv sync --frozen`), `make lint` valida lint e formatação com `ruff`, `make test` roda `pytest`, e `.github/workflows/ci.yml` executa esses mesmos comandos a cada `pull_request` e `push` na `main`.
5. **Registro arquitetural e governança:** os ADRs `0001` (stack/Ubuntu/GNOME/camadas) e `0002` (coordenação de estado compartilhado em disco local) ficam versionados em `docs/adr/`, `AGENTS.md` passa a documentar a stack e os comandos reais na seção "Projeto", e o Resource Monitor atual permanece intocado.

## Telas
nenhuma (Interface: não)

## Critérios de aceite
| ID | Critério | Verificação |
|---|---|---|
| CA1 | O pacote `src/metreo/` contém `core/`, `collectors/`, `storage/`, `intelligence/` e `interfaces/` (`cli/`, `tui/`, `gnome/`), é instalável via `pyproject.toml` (`hatchling`) e não contém dependência nem referência operacional à Fábrica Next. | unitário (`tests/test_package_structure.py` via `make test`) |
| CA2 | O verificador arquitetural em `tests/test_architecture.py` valida toda a matriz de fronteiras da tabela de Comportamento esperado em todos os arquivos `.py` de `src/metreo/` (incluindo `__init__.py`, `__main__.py` e `interfaces/__init__.py`), cobrindo imports absolutos (`import ...`, `from metreo... import ...`) e relativos (`from ..storage import ...`) tanto em módulos comuns (`is_package=False`) quanto em pacotes (`is_package=True`), e falha ao detectar violações. | unitário (`tests/test_architecture.py` com casos positivo e negativos sintéticos — absoluto e relativo, pacote e módulo — via `make test`) |
| CA3 | `uv run metreo --version` e `uv run python -m metreo --version` imprimem `metreo <versão>` (consistente com `metreo.__version__`) em `stdout` e retornam código `0` em ambiente headless; `metreo` sem argumentos imprime a ajuda em `stdout` e retorna `0`; um argumento inválido retorna código `2` (diferente de `0`) com mensagem em `stderr`. | unitário (`tests/test_cli.py` cobrindo `main()`, `python -m metreo` e o console script `metreo` via `make test`) |
| CA4 | `.python-version` fixa `3.14`, `pyproject.toml` declara `requires-python = ">=3.14"`, build backend `hatchling`, grupo de desenvolvimento (`ruff`, `pytest`) e entrypoint `metreo`, e `uv.lock` está versionado e sincronizável com `uv sync --frozen`. | manual (leitura de `.python-version`, `pyproject.toml` e `uv.lock`) e execução de `make install` |
| CA5 | `Makefile` define os alvos `install`, `lint` (`ruff check .` e `ruff format --check .`) e `test` (`pytest`), e todos terminam com código `0` na árvore limpa. | manual (execução de `make install`, `make lint` e `make test` na worktree da issue) |
| CA6 | `.github/workflows/ci.yml` executa em `pull_request` e `push` para `main` com `permissions: contents: read`, `concurrency` com `cancel-in-progress: true`, ações de terceiros fixadas por SHA completo (`actions/checkout` e `astral-sh/setup-uv`), instalação via `make install` e execução de `make lint` e `make test`, sem uso de secrets. | manual (leitura de `.github/workflows/ci.yml` e execução verde do workflow `CI` no PR da issue) |
| CA7 | `docs/adr/0001-stack-python-ubuntu-gnome.md` e `docs/adr/0002-coordenacao-estado-compartilhado-local.md` documentam respectivamente a decisão de stack/Ubuntu/GNOME/fronteira de camadas e o modelo de coordenação de estado compartilhado (`$XDG_STATE_HOME/metreo/`, zero segredos em disco, escrita atômica, separação entre trava *single-flight* por coletor com `LOCK_NB` e trava curta de escrita, sem daemon obrigatório no M1), com alternativas consideradas e consequências; ambos são atualizados de `proposto` para `aceito` no PR de implementação após `spec-aprovada`. | manual (leitura de `docs/adr/0001-stack-python-ubuntu-gnome.md` e `docs/adr/0002-coordenacao-estado-compartilhado-local.md`) |
| CA8 | `.gitignore` ignora `.venv/`, caches Python/Ruff/Pytest, artefatos de build e `.env*` (exceto `.env.example`); `AGENTS.md` atualiza a seção "Stack e comandos" com os comandos reais da fundação; `README.md` descreve a estrutura inicial e como instalar/rodar lint e testes; nenhum arquivo do Resource Monitor atual é alterado. | manual (leitura de `.gitignore`, `AGENTS.md`, `README.md` e `git diff`) |

## Fora de escopo
- Contrato de snapshot, atributos epistemológicos e verificação de *schema drift* (F2, issue #4).
- Implementação dos 4 coletores nativos (Claude Code, Codex CLI, Antigravity, OpenCode Go — F1, issues #5, #6, #7 e #8).
- Implementação física da camada de persistência, trava `flock`, retenção/poda e recuperação de corrupção (F3, issue #9).
- Comandos completos da CLI (`--json`, snippets statusline/`tmux` — F4, issue #10) e interface TUI com Textual (F5, issues #11 e #12).
- Motor de ICS, saúde de provedores, alertas, ingestão de tokens/custos, indicador GNOME/notificações e empacotamento `.deb`/AppImage (M2–M4).
- Qualquer alteração ou desativação do Resource Monitor atual em operação.

## Desenho técnico
**Arquivos e módulos:**
- **Criar:**
  - `.python-version` — fixa `3.14`.
  - `.gitignore` — ignora `.venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.ruff_cache/`, `dist/`, `build/`, `*.egg-info/`, `.coverage`, `.env`, `.env.*` (preservando `!.env.example`).
  - `pyproject.toml` — metadados do pacote `metreo` (`0.1.0`), `requires-python = ">=3.14"`, build-system `hatchling`, `[project.scripts] metreo = "metreo.interfaces.cli.main:main"`, `[dependency-groups] dev` (`ruff`, `pytest`), configuração `[tool.ruff]` e `[tool.pytest.ini_options]`.
  - `uv.lock` — lockfile reproduzível gerado por `uv lock`.
  - `Makefile` — alvos `.PHONY: install lint test` usando `uv sync --frozen`, `uv run ruff check .`, `uv run ruff format --check .` e `uv run pytest`.
  - `.github/workflows/ci.yml` — workflow de CI adaptado do modelo da fábrica para Python/`uv`, com `actions/checkout` e `astral-sh/setup-uv` fixados por SHA.
  - `src/metreo/__init__.py` — expõe `__version__ = "0.1.0"`.
  - `src/metreo/__main__.py` — delega para `metreo.interfaces.cli.main:main`.
  - `src/metreo/core/__init__.py` — camada neutra de contratos e utilitários compartilhados.
  - `src/metreo/collectors/__init__.py` — camada de coleta.
  - `src/metreo/storage/__init__.py` — camada de persistência e coordenação local.
  - `src/metreo/intelligence/__init__.py` — camada de inteligência operacional.
  - `src/metreo/interfaces/__init__.py` — camada de interfaces.
  - `src/metreo/interfaces/cli/__init__.py` e `src/metreo/interfaces/cli/main.py` — ponto de entrada mínimo `main(argv: Sequence[str] | None = None) -> int` usando `argparse` (somente `--version` nesta fundação).
  - `src/metreo/interfaces/tui/__init__.py` — espaço reservado da TUI (M1/F5).
  - `src/metreo/interfaces/gnome/__init__.py` — espaço reservado do indicador GNOME (M4/F12); notificações nativas independentes do indicador poderão residir em subpacote próprio (ex.: `src/metreo/interfaces/notifications/`) quando M4 for especificado.
  - `tests/test_package_structure.py` — valida existência e importabilidade das camadas e ausência de acoplamento à Fábrica Next.
  - `tests/test_architecture.py` — verificador AST de fronteiras de importação (absolutos e relativos) + testes negativos sintéticos.
  - `tests/test_cli.py` — valida `metreo --version`, `python -m metreo --version` e erro em argumento inválido.
  - `docs/adr/0001-stack-python-ubuntu-gnome.md` — ADR de stack e fronteira lógica (já criado nesta spec).
  - `docs/adr/0002-coordenacao-estado-compartilhado-local.md` — ADR de coordenação de estado compartilhado (já criado nesta spec).
- **Alterar:**
  - `AGENTS.md` — atualizar a linha "Stack e comandos" da seção "Projeto" com Python 3.14, `uv`, `ruff`, `pytest`, `make install`, `make lint`, `make test` e CI do PR.
  - `README.md` — atualizar o estado do projeto com a fundação, estrutura de camadas e comandos básicos de desenvolvimento.

**Dados:** nenhum nesta issue (contrato de snapshot em F2/#4 e persistência local em F3/#9; diretrizes arquiteturais registradas no ADR 0002).

**Interfaces:**
- `metreo.__version__: str` — versão semântica do pacote (`"0.1.0"`).
- `metreo.interfaces.cli.main.main(argv: Sequence[str] | None = None) -> int` — ponto de entrada CLI usando `argparse`, capturando `SystemExit` (ou tratando `--version` sem disparar `SystemExit`) para garantir retorno `int` em chamadas programáticas: `--version` → imprime `metreo 0.1.0\n` em `stdout` e retorna `0`; sem argumentos → imprime ajuda em `stdout` e retorna `0`; argumento desconhecido → imprime erro/uso em `stderr` e retorna `2`. Tanto `src/metreo/__main__.py` quanto o console script `metreo` (via wrapper `cli_entry()` ou retorno de `main()`) encerram o processo com o código retornado por `main()`.
- `tests.test_architecture.find_boundary_violations(source: str, module_name: str, *, is_package: bool = False) -> list[str]` — função pura que resolve imports absolutos e relativos (considerando `is_package` para calcular corretamente `node.level` em `__init__.py` vs. módulos comuns) e retorna a lista de violações com origem e destino proibido.

**Decisões:**
- **Stack e linguagem definitiva em Python 3.14 com `uv`/`pyproject.toml`, `ruff`, `pytest`, Textual (M1/F5) e PyGObject/GI (M4/F12)** *(recomendação da triagem)* — reaproveita os 4 coletores nativos comprovados na baseline sem reescrita e alinha-se ao Python 3.14 nativo do Ubuntu 26.04 LTS para integração com `python3-gi`/AppIndicator em M4. Alternativa descartada: Go ou Rust (maior atrito com GNOME/GTK/AppIndicator e perda do reaproveitamento direto da baseline Python) e Python 3.15 (ainda não é o Python do sistema no Ubuntu 26.04 LTS).
- **Coordenação de estado compartilhado em disco local (`$XDG_STATE_HOME/metreo/`) com escrita atômica, `fcntl.flock` e política de TTL/*single-flight*, sem daemon residente obrigatório no M1** *(recomendação da triagem)* — atende ao requisito não funcional de estado compartilhado sem polling redundante nem corridas, mantendo pegada mínima. Alternativa descartada: daemon residente obrigatório via socket Unix/HTTP local.
- **Inclusão do `Makefile` (`install`, `lint`, `test`) e `.github/workflows/ci.yml` adaptado do modelo da fábrica na fundação** *(recomendação da triagem)* — destrava o ciclo de verificação da fábrica desde o primeiro PR de código. Alternativa descartada: postergar CI e `Makefile` para outra issue.
- **Build backend `hatchling` com layout `src/`** — padrão leve e sem boilerplate compatível com `uv` e empacotamento Python moderno. Alternativa descartada: `setuptools` legado ou `poetry-core`.
- **Validação de fronteira lógica por análise estática via `ast` da biblioteca padrão em `tests/test_architecture.py`** — zero dependências externas adicionais, rápida e capaz de validar tanto imports absolutos quanto relativos com testes negativos próprios. Alternativa descartada: adicionar `import-linter` como dependência externa extra já na fundação.

**Fontes da documentação:**
- Python `3.14` (local `3.14.4` no Ubuntu 26.04.1 LTS; Python `3.15.2` é o *bugfix* mais recente upstream) — `devguide.python.org/versions/` (consultado em 2026-12-07). Python 3.14 está em fase *bugfix* com EOL em 2030-10.
- `uv` `0.13.13` — release oficial Astral (consultado em 2026-12-07).
- `ruff` `0.17.6` — PyPI (consultado em 2026-12-07).
- `pytest` `9.2.0` — PyPI (consultado em 2026-12-07).
- `hatchling` `1.33.0` — PyPI (consultado em 2026-12-07).
- `textual` `8.2.8` (prevista para M1/F5, não adicionada como dependência nesta issue) — PyPI (consultado em 2026-12-07).
- `astral-sh/setup-uv` `v10.4.2` (`36300bab3f61b84e19f32b6bd26b7897f3c7e951`) — GitHub API `repos/astral-sh/setup-uv/releases/latest` (consultado em 2026-12-07).
- `actions/checkout` `v7.0.1` (`3d3c42e5aac5ba805825da76410c181273ba90b1`) — modelo `templates/workflows/ci.yml` da fábrica.

**ADR:** `docs/adr/0001-stack-python-ubuntu-gnome.md` e `docs/adr/0002-coordenacao-estado-compartilhado-local.md`

## Testes
Todos os testes automatizados rodam com `make test` (`uv run pytest`) e o lint/formatação com `make lint` (`uv run ruff check . && uv run ruff format --check .`):
- `tests/test_package_structure.py` (CA1): importa `metreo`, `metreo.core`, `metreo.collectors`, `metreo.storage`, `metreo.intelligence`, `metreo.interfaces`, `metreo.interfaces.cli`, `metreo.interfaces.tui` e `metreo.interfaces.gnome`, verifica `metreo.__version__` não vazio e valida objetivamente que `pyproject.toml` e todos os arquivos `.py` em `src/metreo/` não declaram dependência nem referência operacional à Fábrica Next (`fabrica`).
- `tests/test_architecture.py` (CA2): percorre todos os arquivos `.py` sob `src/metreo/` (incluindo `__init__.py`, `__main__.py` e `interfaces/__init__.py`) passando `is_package=(path.name == "__init__.py")` e validando a matriz completa de fronteiras (zero violações no repositório); executa testes negativos sintéticos verificando que imports proibidos — absolutos (`from metreo.storage import x`, `import metreo.interfaces.tui`) e relativos (`from ..storage import x`, `from ..gnome import y`) em módulos comuns (`is_package=False`) e em pacotes (`is_package=True`) — são rejeitados com mensagem clara contendo origem e destino proibido.
- `tests/test_cli.py` (CA3): testa `main(["--version"])` (`stdout` = `metreo <versão>`, retorno `0`), `main([])` (`stdout` contém ajuda/uso, retorno `0`), `main(["--invalido"])` (retorno `2`, mensagem em `stderr`), além da execução em subprocesso tanto de `python -m metreo --version` quanto do console script instalado `metreo --version` (`Path(sys.executable).parent / "metreo"`).

## Passos de produção
nenhum

## Riscos e dúvidas
- **Pré-requisito de `uv` no ambiente local:** `uv` não está instalado ainda no ambiente local desta máquina; será necessário instalá-lo antes de executar `make install`/`make lint`/`make test` na etapa de implementação (no CI, `astral-sh/setup-uv` instala automaticamente).
- **Dependências futuras de sistema para GNOME (M4):** quando `interfaces/gnome` for implementado em M4, o ambiente de desenvolvimento e testes do indicador precisará dos pacotes de sistema `python3-gi` e `gir1.2-ayatanaappindicator3-0.1`, mantendo a CLI e o núcleo desacoplados dessa dependência.

## Histórico
- 2026-12-07: criação.
- 2026-12-07: ajuste após revisão independente — matriz completa de fronteiras (incluindo raiz, `__main__`, `interfaces/__init__.py` e isolamento entre `cli`/`tui`/`gnome`), parâmetro `is_package` em `find_boundary_violations`, separação de trava `LOCK_NB` por coletor e zero segredos no ADR 0002, contrato `main() -> int` com `argparse` e ampliação da cobertura de testes de CA1/CA3.

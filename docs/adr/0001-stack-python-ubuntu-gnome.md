# ADR 0001: Stack em Python 3.14 com uv e fronteira lógica de 4 camadas

**Status:** proposto · **Data:** 2026-12-07 · **Origem:** issue #3

## Contexto
O METREO é um produto independente, *local-first* e focado em Linux (Ubuntu/GNOME Wayland), destinado a consolidar franquias, ritmo de consumo sustentável (ICS), saúde de provedores, tokens e custos estimados dos *coding agents* Claude Code, OpenAI Codex CLI, Google Antigravity e OpenCode (`docs/prd.md`). A fundação do marco M1 (item 1 do fatiamento) precisa definir a linguagem, o gerenciador de ambiente, as ferramentas de qualidade e a organização modular do código considerando:
- o reaproveitamento direto e o endurecimento dos 4 coletores nativos comprovados na baseline Python do Resource Monitor (`docs/pesquisas/MET-P02-engenharia-e-reaproveitamento.md` §2.1 e §9.1);
- a futura entrega da TUI teclado-primeiro em M1 (F5) e do indicador GNOME nativo (`StatusNotifierItem`/AppIndicator + notificações nativas do desktop, com candidato `Gio.Notification`) e empacotamento para Ubuntu em M4 (F12 e F14);
- a independência lógica estrita entre coleta, persistência, inteligência operacional e interfaces, sem exigir a instalação ou execução da Fábrica Next.

## Decisão
Adotar **Python 3.14** como runtime base (fixado em `.python-version` com `requires-python = ">=3.14"` em `pyproject.toml`), gerenciamento de projeto e lockfile via **`uv`** (build backend **`hatchling`**), lint e formatação via **`ruff`** e suíte de testes via **`pytest`**.

Para as interfaces futuras nos marcos seguintes, a stack prevê **Textual** para a TUI (M1/F5) e **PyGObject (`gi`)** para o indicador GNOME AppIndicator/SNI e validação de `Gio.Notification` (M4/F12), mantendo a CLI e o núcleo totalmente independentes de bibliotecas gráficas. A escolha de **Python 3.14** (em manutenção ativa *bugfix* até outubro de 2030 e Python nativo do Ubuntu 26.04 LTS) evita incompatibilidade de ABI com os pacotes de sistema `python3-gi` e `gir1.2-ayatanaappindicator3-0.1` na distribuição Ubuntu, ao mesmo tempo em que permite empacotamento reproduzível via `uv`/wheel ou `.deb` em M4.

O código-fonte vive em `src/metreo/` com fronteira lógica verificável em testes estáticos (`ast`):
- `metreo` (`__init__.py`): metadados do pacote raiz (como `__version__`), sem importar nenhuma das 4 camadas;
- `metreo.__main__`: ponto de entrada `python -m metreo`, restrito ao pacote raiz e a `metreo.interfaces.cli`;
- `metreo.core`: contratos neutros e utilitários base (importa apenas o pacote raiz `metreo` e `metreo.core`; nunca importa as 4 camadas);
- `metreo.collectors`: núcleo de coleta (importa apenas `metreo` raiz, `metreo.core` e `metreo.collectors`);
- `metreo.storage`: persistência e coordenação local (importa apenas `metreo` raiz, `metreo.core` e `metreo.storage`);
- `metreo.intelligence`: inteligência operacional — ICS, saúde, alertas e custos (importa apenas `metreo` raiz, `metreo.core` e `metreo.intelligence`);
- `metreo.interfaces`: agregador neutro (`__init__.py` não importa `cli`, `tui` nem `gnome` para preservar o uso headless) contendo as superfícies `cli`, `tui` e `gnome`, que orquestram `core`, `collectors`, `storage` e `intelligence` sem que nenhuma camada importe `interfaces` e sem acoplamento entre as superfícies (`cli`, `tui` e `gnome` nunca importam umas às outras). Quando as notificações nativas independentes do indicador GNOME forem especificadas em M4 (F12), poderão residir em subpacote dedicado (ex.: `metreo.interfaces.notifications`) para preservar essa independência.

## Alternativas consideradas
| Alternativa | Por que não |
|---|---|
| Go (binário único + Bubbletea) | Perde o reaproveitamento direto da baseline Python, acrescenta atrito na integração nativa com GNOME/GTK/AppIndicator (`libayatana-appindicator` via CGO) e exige reescrita integral dos coletores já validados. |
| Rust (binário único + Ratatui/GTK-rs) | Curva de build e bindings GTK/AppIndicator/DBus mais custosos para o MVP, sem ganho comprovado para o perfil de I/O leve do METREO e perdendo o reaproveitamento imediato da baseline Python. |
| Python 3.15 (bugfix mais recente upstream) | Ainda não é o Python do sistema no Ubuntu 26.04 LTS (que distribui Python 3.14), exigindo compilação local de PyGObject/Cairo/GI fora dos pacotes da distribuição ao integrar o indicador GNOME em M4. |
| `pip` + `venv` + `requirements.txt` sem lockfile unificado | Menor reprodutibilidade entre máquina local e CI e instalação mais lenta comparada ao `uv` com `uv.lock`. |

## Consequências
- **Mais fácil:** reaproveitar e endurecer os 4 coletores nativos da baseline sem reescrita de linguagem; evoluir para Textual em M1 e PyGObject/AppIndicator em M4 usando os bindings nativos do Ubuntu; rodar lint e testes em segundos com `uv`, `ruff` e `pytest`.
- **Mais difícil:** distribuição como binário único estático sem runtime Python (em M4 será preciso escolher entre empacotamento Ubuntu via `.deb` usando o Python do sistema, `uv tool`/`pipx` ou empacotamento standalone).
- **Passa a ser obrigatório:** fixar a versão do runtime em `.python-version` e `pyproject.toml`, manter `uv.lock` sincronizado, respeitar as regras de importação entre camadas verificadas em `make test` e nunca introduzir dependência de `tui` ou `gnome` na CLI ou nas camadas de núcleo.

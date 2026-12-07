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

## Captura do Claude Code

O METREO lê a franquia de 5 horas e de 7 dias do JSON que o Claude Code entrega à `statusLine`. Funciona sem a Fábrica Next e preserva a statusline que você já tem. Contrato completo na [SPEC-5](specs/SPEC-5.md).

```bash
metreo claude install     # passa a entrada da statusLine pelo METREO
metreo claude uninstall   # devolve a statusLine anterior
```

Os dois alteram só o `settings.json` de `$CLAUDE_CONFIG_DIR` (sem a variável, `~/.claude`); configurações de projeto e gerenciadas ficam intocadas. O arquivo é regravado como JSON com 2 espaços. A captura fica em `$XDG_STATE_HOME/metreo/claude_code/` (sem a variável, `~/.local/state/metreo/claude_code/`).

**Primeira leitura:** logo depois de instalar, não há valor nenhum. A primeira execução da statusline vista em cada sessão do Claude Code só registra o ponto de partida, mesmo que já traga os limites, porque eles podem ser antigos. A leitura é gravada numa execução seguinte da mesma sessão, quando há uma nova resposta da API: basta enviar mais uma mensagem e esperar a resposta. Uma sessão aberta e parada aparece como antiga depois de 180 s.

**Limites:**
- Um perfil do Claude Code por vez. Para trocar de perfil, rode `uninstall` no atual.
- `pip install --user` não é suportado, porque o comando instalado roda o Python com `-I`.
- Uma `statusLine` de projeto ou `allowManagedHooksOnly` impedem a captura sem aviso.
- Se o Python ou o pacote sumirem, a statusline anterior continua, mas a captura para.

**Comandos anteriores não suportados** (a instalação recusa, sem alterar nada): com erro de sintaxe, com sintaxe exclusiva do `bash` (como `<(...)`), com `<<` ou terminados em `\`. O comando passa a rodar entre parênteses: no `dash`, um `alias` definido nele deixa de valer; no `bash`, `shopt -s extglob` seguido de um padrão extglob vira erro.

**O que a desinstalação remove:** o trecho do METREO no comando, o registro e a captura. Se não havia statusline antes, a chave `statusLine` sai inteira, inclusive campos que você tenha acrescentado nela.

**Restaurar à mão:** o seu comando anterior não é copiado para lugar nenhum; ele continua no próprio `statusLine.command`, entre a linha com `:` e o `)` final. Devolva esse trecho como valor de `command`. Se o comando instalado não tiver essas linhas, não havia comando anterior: apague a chave `statusLine`.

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

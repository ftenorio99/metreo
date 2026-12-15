# AGENTS.md

Regras deste projeto para os agentes de código. Ajustes específicos do projeto ficam na seção "Projeto", no fim do arquivo. Num projeto Next.js, o `next dev` mantém neste arquivo um bloco entre `<!-- BEGIN:nextjs-agent-rules -->` e `<!-- END:nextjs-agent-rules -->`: deixe as regras da fábrica fora dele.

## Fluxo da fábrica
O ciclo da issue roda pela Fábrica nativa do Claude Code (plugin `fabrica-cc`, repositório `fabrica-claude-code`), com os passos no `CLAUDE.md`. O ciclo completo tem duas aprovações humanas, a spec antes de qualquer código e o PR antes do merge; a trilha leve, para issue clara e não sensível, tem só a do PR. Sem `spec-aprovada` aplicada pelo usuário, ou `trilha-leve` aplicada pela triagem, não escreva código para a issue.

A Fábrica anterior (plugin `fabrica`, skills `/fabrica:*`) está aposentada: não a use neste repositório, porque as duas gerações usam as mesmas labels.

Documentos: `docs/prd.md` (produto) e `docs/adr/` (decisões de arquitetura). As specs ficam nos comentários das issues; `specs/` guarda as da Fábrica anterior.

## Idioma
- Código em **inglês**: nomes de variáveis, funções, classes, arquivos e pastas.
- Em **português**: comentários, documentação, issues, specs, PRs e descrições de commit.

## Git e GitHub
- A `main` nunca recebe commit ou push direto; toda mudança entra por PR a partir de uma branch da `main` atualizada.
- Branches: `<tipo>/<nº-da-issue>-<descricao-curta>`, em minúsculas e com hífens (ex.: `feat/12-tela-login`). Sem issue, omita o número.
- Todo `feat` e `fix` começa por uma issue. `chore`, `docs` e `style` pequenos podem ir sem issue.
- Commits no padrão Conventional Commits, prefixo em inglês e descrição em português, no imperativo, minúsculas e sem ponto final: `feat: adiciona tela de login`.
- Tipos: `feat`, `fix`, `docs`, `style`, `refactor`, `test`, `chore`, `build`, `ci`, `perf`.
- O título do PR segue o mesmo padrão (vira a mensagem do squash). Merge com squash, apagando a branch, só depois da confirmação do usuário.

## Segredos
- Nunca commitar credenciais, tokens ou `.env`. Versione um `.env.example` sem valores reais.
- `.env`, `.env.local`, `.env.development` e `.env.test` só têm valores de dev ou de homologação: o agente os lê. Os segredos de produção ficam no provedor (os secrets do deploy), nunca na máquina.
- Os hosts e os literais de produção (prefixos de chave, nomes de variáveis) ficam listados em `.fabrica/producao.txt`. As etapas de agente não rodam comando que os cite.
- Antes de cada commit, revise o que está em stage (`git diff --staged`).

## Versões e dependências
- Projeto novo nasce na **LTS mais recente** do runtime (ex.: Node) e na versão estável atual de cada dependência principal. Confira na hora, pela fonte oficial (ex.: `https://nodejs.org/dist/index.json`) ou pelo Context7; nunca use a versão de memória do modelo.
- Fixe a versão do runtime num lugar só, lido pelo CI e pelo Docker (ex.: `.nvmrc`), e repita a faixa em `engines` do `package.json`.
- Quando sair uma LTS nova, a atualização entra por um PR `chore` com lint, testes e build verdes.

## Projeto
- **Produto:** METREO (*AI Resource Intelligence*) — produto independente, *local-first* e focado em Linux (Ubuntu/GNOME) para monitoramento, mensuração e inteligência de consumo de recursos de inteligência artificial. Especificação do produto em `docs/prd.md`.
- **Independência da Fábrica Next:** o METREO utiliza a metodologia Fábrica Next em seu ciclo de desenvolvimento, mas **não exige a instalação nem a execução da Fábrica Next para funcionar**.
- **Stack e comandos:** Python 3.14 (`.python-version`) gerenciado com `uv` (`pyproject.toml` + `uv.lock`, build backend `hatchling`), lint/formatação com `ruff` e testes com `pytest` ([ADR 0001](docs/adr/0001-stack-python-ubuntu-gnome.md)); coordenação de estado compartilhado em disco local sob `$XDG_STATE_HOME/metreo/` sem daemon obrigatório no M1 ([ADR 0002](docs/adr/0002-coordenacao-estado-compartilhado-local.md)). Comandos da fundação: `make install` (`uv sync --frozen`), `make lint` (`uv run ruff check .` e `uv run ruff format --check .`), `make test` (`uv run pytest`). O CI do PR roda esses alvos em `.github/workflows/ci.yml`.
- **Fronteira lógica:** preservar independência lógica entre núcleo de coleta, persistência, inteligência operacional e interfaces (TUI, indicador GNOME, CLI).
- **Segurança e privacidade:** processamento estritamente *local-first*; zero credenciais persistidas em texto plano nos arquivos do METREO e zero exposição em `argv`, logs, snapshots, históricos, saídas JSON ou subprocessos.
- **Transição do Resource Monitor:** o Resource Monitor atual permanece intocado durante o desenvolvimento; qualquer substituição depende dos portões formais definidos em `docs/prd.md` e de autorização humana explícita.

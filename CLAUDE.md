@AGENTS.md

## Claude Code
As regras do projeto estão no `AGENTS.md`, importado acima. Este arquivo guarda só o que é do Claude Code, e vale sobre o `AGENTS.md` onde os dois diferem.

### Fluxo da fábrica no Claude Code
No Claude Code, o ciclo da issue roda pela Fábrica nativa (plugin `fabrica-cc`, repositório `fabrica-claude-code`); os passos abaixo detalham a seção "Fluxo da fábrica" do `AGENTS.md`. O ciclo completo tem duas aprovações humanas, a spec antes de qualquer código e o PR antes do merge; a trilha leve, para issue clara e não sensível, tem só a do PR. `/fabrica-cc:status <nº>` mostra em que ponto a issue está, e `/fabrica-cc:avancar <nº>` roda as etapas até o próximo portão.

1. Issue com a label `agente` → `/fabrica-cc:triagem <nº>`. Se faltar informação: perguntas na issue + `precisa-info`. Numa issue `P` ou `M` clara e não sensível, a triagem publica uma spec curta e aplica `trilha-leve`, e o fluxo segue direto para o passo 4.
2. `/fabrica-cc:spec <nº>`: a spec, com critérios de aceite, vai num comentário da issue que começa com `<!-- fabrica-cc:spec -->` → `spec-pronta`. As specs novas não vão para `specs/`, que guarda as da Fábrica anterior.
3. O usuário aplica `spec-aprovada`. Sem essa label, aplicada pelo usuário depois da última versão da spec, não escreva código para a issue. A exceção é a trilha leve: com `trilha-leve` aplicada pela triagem, a spec curta libera a implementação sem `spec-aprovada` (ADR 0018 da Fábrica).
4. `/fabrica-cc:implementar <nº>`: o subagente `implementador` trabalha numa worktree própria, escreve o teste de cada critério e roda `make lint` e `make test`. Falhou duas vezes → pare e reporte na issue com `escalonado`.
5. `/fabrica-cc:revisar <nº>`: um revisor novo a cada rodada, contra a spec (na trilha leve, sem revisor) → PR com `Fixes #<nº>` e evidência por critério → CI verde → `pronto-revisao`.
6. O usuário revisa e aprova o merge.

O agente fala com o GitHub pela identidade do GitHub App da Fábrica: `fabrica-cc-gh` no lugar de `gh` e `fabrica-cc-git` para `push`, `fetch` e `pull`. Não use as skills `/fabrica:*` da Fábrica anterior neste repositório: as duas gerações usam as mesmas labels.

### Testes na worktree com o sandbox
O `.venv` fica só no checkout principal, com o pacote em modo editável: usado direto, ele testa o código da `main`. Se o `uv` não rodar na worktree por causa do sandbox (cache ou rede), use o ambiente do checkout principal com o `src/` da worktree na frente, a partir da raiz dela:

```bash
venv="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.venv/bin"
PYTHONPATH=src "$venv/python" -m pytest
"$venv/ruff" check . && "$venv/ruff" format --check .
```

A suíte inteira leva de 1 a 3 minutos. Se a issue muda dependências, o que depender delas fica com o CI do PR.

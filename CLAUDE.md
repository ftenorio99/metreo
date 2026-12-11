@AGENTS.md

## Claude Code
As regras do projeto estão no `AGENTS.md`, importado acima. Este arquivo guarda só o que é do Claude Code, e vale sobre o `AGENTS.md` onde os dois diferem.

### Fluxo da fábrica no Claude Code
No Claude Code, o ciclo da issue roda pela Fábrica nativa (plugin `fabrica-cc`, repositório `fabrica-claude-code`), no lugar da seção "Fluxo da fábrica" do `AGENTS.md`. As duas aprovações humanas continuam: a spec antes de qualquer código e o PR antes do merge. `/fabrica-cc:status <nº>` mostra em que ponto a issue está, e `/fabrica-cc:avancar <nº>` roda as etapas até o próximo portão.

1. Issue com a label `agente` → `/fabrica-cc:triagem <nº>`. Se faltar informação: perguntas na issue + `precisa-info`. Numa issue pequena e clara, a triagem já publica uma spec curta e aplica `spec-pronta`.
2. `/fabrica-cc:spec <nº>`: a spec, com critérios de aceite, vai num comentário da issue que começa com `<!-- fabrica-cc:spec -->` → `spec-pronta`. As specs novas não vão para `specs/`, que guarda as da Fábrica anterior.
3. O usuário aplica `spec-aprovada`. Sem essa label, aplicada pelo usuário depois da última versão da spec, não escreva código para a issue.
4. `/fabrica-cc:implementar <nº>`: o subagente `implementador` trabalha numa worktree própria, escreve o teste de cada critério e roda `make lint` e `make test`. Falhou duas vezes → pare e reporte na issue com `escalonado`.
5. `/fabrica-cc:revisar <nº>`: um revisor novo a cada rodada, contra a spec → PR com `Fixes #<nº>` e evidência por critério → CI verde → `pronto-revisao`.
6. O usuário revisa e aprova o merge.

O agente fala com o GitHub pela identidade do GitHub App da Fábrica: `fabrica-cc-gh` no lugar de `gh` e `fabrica-cc-git` para `push`, `fetch` e `pull`. Não use as skills `/fabrica:*` da Fábrica anterior neste repositório: as duas gerações usam as mesmas labels.

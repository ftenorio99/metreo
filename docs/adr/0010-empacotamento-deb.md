# ADR 0010: Distribuição por pacote .deb

**Status:** proposto · **Data:** 2026-12-28 · **Origem:** issue #71

## Contexto

O METREO rodava só pelo checkout (`uv run metreo`). O ADR 0001 já previa um caminho de distribuição para Ubuntu. O código chama `sys.executable -I -m metreo`, o `settings.json` do Claude Code guarda o caminho do Python e o indicador roda pelo `/usr/bin/python3` (ADR 0007). O `uv.lock` trava as dependências, e o PRD deixa a licença como decisão do operador antes de qualquer distribuição pública.

## Decisão

- **Formato:** um `.deb` `Architecture: all` que usa o Python 3.14 do Ubuntu com um ambiente privado, porque instala, atualiza e remove com o `apt`, sem ferramenta extra.
- **Caminho:** fixo em `/usr/lib/metreo`, com `metreo` em `/usr/bin`, para o caminho guardado no `settings.json` sobreviver às atualizações.
- **Dependências:** as do `uv.lock`, levadas dentro do pacote, com o hash conferido e sem código compilado.
- **Código:** `src/metreo` é copiado do commit para o ambiente, porque o `hatchling` não está travado no `uv.lock` e um wheel poderia mudar entre builds.
- **Bytecode:** os `.pyc` vão no pacote, com `--invalidation-mode unchecked-hash`, `PYTHONHASHSEED=0` e caminhos reescritos para `/usr/lib/metreo`, porque o usuário comum não grava cache ali.
- **Versão:** a do projeto seguida de data e sha do commit, para o `apt` ordenar os builds enquanto não há processo de release.
- **Publicação:** o CI gera e verifica o pacote, sem publicar.
- **Desktop:** `.desktop` e autostart ficam só documentados (ADR 0007).
- **Arquivos do usuário:** o pacote nunca os toca, nem no `purge`, porque o estado é de cada usuário e o script de mantenedor roda como root.
- **Extras:** `python3-gi` e `libsecret-tools` são `Recommends`, e o AppIndicator é `Suggests`, porque a CLI e a TUI funcionam sem eles.
- **Verificação:** em contêiner sem rede, com `HOME` temporário e pseudo-terminal, conferindo que o estado é preservado.

## Alternativas consideradas

- `uv tool` ou `pipx`: exigem a ferramenta no uso.
- AppImage ou binário único: caminho instável ou runtime próprio.
- Um diretório por versão: quebraria o caminho guardado no `settings.json`.
- Depender de `python3-textual` e afins do Ubuntu: o projeto não controla as versões.
- `uv build --wheel`: o backend de build não está travado.
- Compilar os `.pyc` no `postinst`: deixa arquivos fora do controle do `dpkg`.
- Versão só `0.1.0`: dois builds diferentes ficariam indistinguíveis para o `apt`.
- Anexar o `.deb` a uma release: a licença não foi definida.
- Instalar o autostart em `/etc/xdg/autostart`: o ADR 0007 definiu início manual.
- Apagar o estado no `purge`: o script roda como root sobre dados de cada usuário.
- Testar só com `HOME` temporário no runner: ele tem `uv` e checkout.

## Consequências

Uma versão nova do Python do sistema (3.15) exige um pacote novo, e as correções de segurança das dependências embutidas também. O build precisa do PyPI, e a verificação, do Docker.

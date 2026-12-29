# ADR 0007: Indicador no painel do GNOME

**Status:** proposto · **Data:** 2026-12-27 · **Origem:** issue #67

## Contexto

O PRD (F12) pede um indicador nativo para Ubuntu/GNOME Wayland que consuma o estado compartilhado, sem daemon obrigatório (ADR 0002). O `gi` do Ubuntu é compilado para o Python do sistema, que não tem o METREO nem o Textual, e ler os alertas de franquia exige a chave do histórico, que está no cofre de segredos.

## Decisão

- **Mecanismo:** PyGObject com GTK 3 e AyatanaAppIndicator3 (StatusNotifierItem), ícones simbólicos do tema e menu com número fixo de itens, ocultos quando vazios e atualizados no lugar. Os itens informativos ficam habilitados e sem ação, para o teclado passar por eles.
- **Interpretador:** `metreo indicator` troca o processo por `/usr/bin/python3 -I`, que acrescenta a raiz do pacote ao fim de `sys.path`. Só `interfaces/gnome/backend.py` importa `gi`, e o indicador usa apenas a biblioteca padrão além dele. A TUI e a CLI abrem com o interpretador que chamou o comando.
- **Início:** manual, com autostart XDG só documentado. A instância única é um nome no D-Bus da sessão, que some com o processo.
- **Leitura:** o indicador só lê, a cada 30 s (o [ADR 0011](0011-consulta-de-uso-do-claude-code.md) substitui este "só lê": ele passa a disparar a consulta de uso do Claude Code). Os alertas são relidos quando um arquivo de alertas, snapshot ou saúde muda, ou a cada 5 min.
- **Cofre:** a chave é lida com `get_key(create=False)`, sem ser guardada entre leituras. Depois de uma falha, o cofre fica 10 min sem consulta, e o menu oferece tentar de novo.

## Alternativas consideradas

- Implementar SNI e `dbusmenu` direto sobre D-Bus: muito protocolo para manter.
- PyGObject no `pyproject.toml` ou `.venv` com `--system-site-packages`: levaria a dependência gráfica à CLI e ao CI.
- Recriar o menu a cada leitura: pode fechá-lo durante o uso.
- Focar uma janela já aberta: o Mutter no Wayland restringe o foco entre aplicativos.
- Unidade `systemd --user`: impõe um serviço.
- Ler os alertas em todo ciclo: um cofre bloqueado pode pedir a senha a cada consulta.
- Mostrar só os incidentes, sem a chave: os alertas de franquia são o principal.

## Consequências

Um processo de longa duração passa a ler um segredo. Com o cofre bloqueado, a primeira consulta pode abrir o pedido de senha do GNOME. A sonda do `secret_store` não funciona no Python do sistema: sem o item, ou com ele bloqueado, o resultado é chave indisponível. Sem coleta, TUI ou statusline rodando, o indicador mostra leituras antigas, marcadas como `antigo`. O CI não testa o backend real.

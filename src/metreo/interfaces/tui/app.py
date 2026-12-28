"""Painel Textual: quatro cartões lidos do estado compartilhado, operados por teclado."""

import asyncio
import re
import signal
import time
from collections.abc import Callable
from datetime import UTC, datetime

from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, VerticalScroll
from textual.content import Content
from textual.screen import Screen
from textual.widgets import Static

from metreo.core.presentation import HARNESS_NAMES
from metreo.core.provider_health import HARNESS_PROVIDER, Provider
from metreo.core.snapshot import Harness
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.storage import files
from metreo.storage.provider_health import HealthRead
from metreo.storage.provider_health import read_all as read_health
from metreo.storage.snapshots import SnapshotRead, read_all

from .alerts import AlertReader, Reading, block_content, block_title, load, screen_content
from .cards import card_text, format_when
from .collection import COMMANDS, Collections
from .settings import PaceSaver, SettingsScreen

CYCLE_SECONDS = 60.0
READ_SECONDS = 15.0
HEALTH_SECONDS = 180.0
# Ler os alertas pode executar o `secret-tool`, e eles só mudam numa avaliação.
ALERTS_SECONDS = 60.0
TICK_SECONDS = 0.2
# As quatro políticas têm a mesma idade máxima.
_MAX_AGE_SECONDS = max(p.max_age for p in DEFAULT_POLICIES.values()).total_seconds()
# Limites de largura da baseline (MET-P03).
TWO_COLUMNS_FROM = 104
# Colunas úteis do cartão a partir das quais a barra tem 20 células: com menos, a de 10 deixa
# a renovação e o gargalo na mesma linha da janela.
LONG_BAR_FROM = 64
# Maior recuo das linhas de um cartão: a coluna da janela.
_MAX_INDENT = 12

KEYS_HINT = "r atualizar · 1-4 focar · a alertas · c configurar · ? ajuda · q sair"
HELP_HINT = "? ou Esc voltar · q sair"
ALERTS_HINT = "a ou Esc voltar · q sair"
CLOSING = "encerrando coletas…"
_SIGNAL_CODES = {signal.SIGINT: 0, signal.SIGTERM: 143, signal.SIGHUP: 129}


# A cor só reforça o símbolo, que com o rótulo já diz o estado. O rótulo fica na cor normal do
# texto, porque o vermelho e o amarelo de várias paletas não chegam a 4,5:1 contra o fundo.
# `✓` (operacional) e `¿` (desconhecido) ficam sem destaque.
_TONES = {"ansi_green": "●▲=", "ansi_yellow": "◌○◷≈◐□?▼◇◒◑◆≡", "ansi_red": "✗■!✖"}

# O símbolo só vale onde o cartão o põe: no início da linha, com ou sem o recuo, ou depois de
# ` · `. No meio de um título de incidente, `!` e `?` são só pontuação.
_INDENTS = "|".join(f"(?<=^{' ' * width})" for width in range(_MAX_INDENT + 1))
_SYMBOL_PLACE = rf"(?:{_INDENTS}|(?<= · ))"

HELP_TEXT = f"""\
Teclas
  r              coleta agora, sem forçar
  1 a 4          foca o cartão e rola até ele
  a              abre e fecha os alertas
  c              abre e fecha as configurações
  setas          rolam o conteúdo
  PgUp, PgDn     rolam uma página
  ?              abre e fecha esta ajuda
  Esc            fecha esta ajuda
  q ou Ctrl+C    sai

Configurações (tecla c)
  Setas escolhem a ação e Enter a executa; c ou Esc volta.
  Ações: Alterar o limiar, Desligar o alerta de ritmo, Gravar a chave
  do OpenCode Go e Remover a chave do OpenCode Go.
  O limiar vale na próxima coleta, que o painel inicia a cada {CYCLE_SECONDS:.0f} s.
  A variável METREO_OPENCODE_GO_API_KEY, se definida, prevalece sobre o
  cofre: gravar ou remover não muda a chave em uso.
  Depois de uma coleta que falhou, a chave nova pode levar até 120 s
  para ser testada.

Leitura e limites de coleta

Claude Code
  Origem: statusline do Claude Code (coleta passiva).
  O `r` não coleta o Claude Code: a leitura chega quando a sessão responde.

Codex CLI
  Origem: app-server do Codex CLI.
  Intervalo mínimo entre coletas: 30 s (120 s depois de uma falha).

Antigravity
  Origem: comando /usage do agy.
  Intervalo mínimo entre coletas: 30 s (120 s depois de uma falha).

OpenCode Go
  Origem: API do OpenCode Go.
  Intervalo mínimo entre coletas: 30 s (120 s depois de uma falha).

Leitura do cartão
  No topo, em negrito, o gargalo: a janela mais restritiva do harness.
  Cada janela tem duas linhas. A primeira traz a janela, a barra, o %
  restante, o horário da renovação e quanto falta para ela. A segunda
  traz o ritmo sustentável.
  ◀ gargalo     a janela do destaque, quando há mais de uma
  ▸             nome do grupo de limites das janelas abaixo
  Uma marca igual em todas as janelas, como `bloqueio desconhecido`,
  sai uma vez só, depois de `todas as janelas`, no fim do cartão.
  O ano da data só aparece quando não é o ano corrente.

O painel coleta ao abrir e a cada {CYCLE_SECONDS:.0f} s.
Uma leitura fica `antigo` depois de {_MAX_AGE_SECONDS:.0f} s.

Ritmo sustentável (ICS)
  O ritmo que gastaria o que resta exatamente até a renovação.
  ┃ na barra marca o saldo ideal: o que restaria num gasto uniforme.
  ▲ folga       resta mais que o saldo ideal
  = equilíbrio  até 1 pp acima ou abaixo dele
  ▼ contenção   resta menos que o saldo ideal
  O ICS não garante consumo futuro. Uma taxa alta perto da
  renovação não é franquia adicional.

Saúde dos provedores
  Origem: páginas de status oficiais.
  O painel consulta ao abrir, a cada {HEALTH_SECONDS:.0f} s e no `r`.
  Intervalo mínimo entre consultas: 120 s.
  O cartão mostra o estado do provedor. Os incidentes ficam nos
  alertas: no bloco acima dos cartões e na tela da tecla `a`.
  Coincidência temporal não indica causa.
"""


def _toned(content: Content) -> Content:
    for color, symbols in _TONES.items():
        pattern = re.compile(rf"{_SYMBOL_PLACE}[{symbols}](?= [^·\n])", re.MULTILINE)
        content = content.highlight_regex(pattern, style=color)
    return content


class HelpScreen(Screen[None]):
    """Atalhos e limites de coleta."""

    CSS = """
    #help { height: 1fr; overflow-y: scroll; scrollbar-size-vertical: 1; padding: 0 1; }
    #help:focus { background-tint: transparent; }
    #help-footer { dock: bottom; height: auto; }
    """
    BINDINGS = [
        Binding("question_mark", "dismiss"),
        Binding("escape", "dismiss"),
    ]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="help"):
            yield Static(HELP_TEXT, markup=False)
        yield Static(HELP_HINT, id="help-footer", markup=False)

    def on_mount(self) -> None:
        self.query_one("#help").focus()


class AlertsScreen(Screen[None]):
    """Alertas ativos e eventos das últimas 24 h."""

    CSS = """
    #alerts-view { height: 1fr; overflow-y: scroll; scrollbar-size-vertical: 1; padding: 0 1; }
    #alerts-view:focus { background-tint: transparent; }
    #alerts-footer { dock: bottom; height: auto; }
    """
    BINDINGS = [
        Binding("a", "dismiss"),
        Binding("escape", "dismiss"),
    ]

    def __init__(self, content: Content) -> None:
        super().__init__()
        self._content = content

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="alerts-view"):
            yield Static(self._content, markup=False)
        yield Static(ALERTS_HINT, id="alerts-footer", markup=False)

    def on_mount(self) -> None:
        self.query_one("#alerts-view").focus()

    def show(self, content: Content) -> None:
        self._content = content
        if self.is_mounted:
            self.query_one("#alerts-view Static", Static).update(content)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class MetreoApp(App[None]):
    ENABLE_COMMAND_PALETTE = False
    ALLOW_SELECT = False
    # Só cores ANSI, para o painel herdar a paleta do terminal.
    CSS = """
    #scroll { height: 1fr; overflow-y: scroll; scrollbar-size-vertical: 1; }
    #scroll:focus { background-tint: transparent; }
    #header { height: auto; padding: 0 1; }
    #alerts { height: auto; padding: 0 1; border: round ansi_default; }
    #cards { layout: grid; grid-size: 1; grid-rows: auto; height: auto; }
    .card { height: auto; padding: 0 1; border: round ansi_default; }
    .card.-focused { border: heavy ansi_default; }
    #footer { dock: bottom; height: auto; }
    """
    BINDINGS = [
        Binding("r", "refresh_now"),
        Binding("question_mark", "help"),
        Binding("a", "alerts"),
        Binding("c", "settings"),
        *(Binding(str(number), f"focus_card({number - 1})") for number in range(1, 5)),
        Binding("q", "quit"),
        Binding("ctrl+c", "quit", priority=True),
        Binding("ctrl+q", "quit", priority=True),
    ]

    def __init__(
        self,
        collections: Collections,
        clock: Callable[[], datetime] = _utcnow,
        monotonic: Callable[[], float] = time.monotonic,
        read_alerts: Callable[[], Reading] | None = None,
    ) -> None:
        super().__init__(ansi_color=True)
        self.collections = collections
        self.saver = PaceSaver()
        self.failed = False
        self._clock = clock
        self._monotonic = monotonic
        self._reads: dict[Harness, SnapshotRead] = {}
        self._now = clock()
        self._next_cycle = self._next_read = self._next_health = self._next_alerts = 0.0
        self._reader = AlertReader(read_alerts or (lambda: load(self._clock)))
        self._alerts: Reading | None = None
        self._health: dict[Provider, HealthRead] = {}
        self._focused_card: int | None = None
        # `r` em andamento: `last_attempt_at` de cada harness na hora do pedido.
        self._requested: dict[Harness, datetime | None] = {}
        self._unchanged: set[Harness] = set()
        self._exit_code: int | None = None

    @property
    def _panel(self) -> Screen:
        """A tela do painel: com a ajuda aberta, `App.query` olha a tela do topo."""
        return self.screen_stack[0]

    def compose(self) -> ComposeResult:
        yield Static(id="header", markup=False)
        with VerticalScroll(id="scroll"):
            yield Static(block_content(None), id="alerts", markup=False)
            with Container(id="cards"):
                for harness in Harness:
                    yield Static(id=harness.value, classes="card", markup=False)
        yield Static(KEYS_HINT, id="footer", markup=False)

    def on_mount(self) -> None:
        self.theme = "ansi-dark"
        loop = asyncio.get_running_loop()
        for signum, code in _SIGNAL_CODES.items():
            loop.add_signal_handler(signum, self._close, code)
        self.query_one("#scroll").focus()
        self.query_one("#alerts", Static).border_title = block_title(None)
        self._lay_out(self.size.width)
        now = self._monotonic()
        self._next_read = now + READ_SECONDS
        # O que está gravado aparece antes de qualquer coleta.
        self._read()
        self._reader.request()
        self._cycle()
        self.collections.start_health()
        self._next_alerts = now + ALERTS_SECONDS
        self._next_cycle = now + CYCLE_SECONDS
        self._next_health = now + HEALTH_SECONDS
        self.set_interval(TICK_SECONDS, self.tick)

    def on_resize(self, event: events.Resize) -> None:
        self._lay_out(event.size.width)
        self._draw(event.size.width)

    def tick(self) -> None:
        """Recolhe as coletas terminadas e dispara o que venceu."""
        if self._exit_code is not None:
            if self._settled():
                self.exit(return_code=self._exit_code)
            return
        self._reap_settings()
        done = self.collections.reap()
        health_done = self.collections.reap_health()
        now = self._monotonic()
        read_due = now >= self._next_read
        if read_due:
            self._next_read = now + READ_SECONDS
        if done or health_done or read_due:
            self._read(done)
        reading = self._reader.reap()
        if reading is not None:
            self._alerts = reading
            self._draw_alerts()
        alerts_due = now >= self._next_alerts
        if alerts_due:
            self._next_alerts = now + ALERTS_SECONDS
        if done or health_done or alerts_due:
            self._reader.request()
        if now >= self._next_cycle:
            self._next_cycle = now + CYCLE_SECONDS
            self._cycle()
        if now >= self._next_health:
            self._next_health = now + HEALTH_SECONDS
            self.collections.start_health()

    def action_refresh_now(self) -> None:
        if self._exit_code is not None:
            return
        self._read()
        requested = {harness: self._last_attempt(harness) for harness in COMMANDS}
        self._cycle()
        self.collections.start_health()
        self._requested = requested

    def action_help(self) -> None:
        if self._exit_code is None and self.screen is self._panel:
            self.push_screen(HelpScreen())

    def action_alerts(self) -> None:
        if self._exit_code is None and self.screen is self._panel:
            self.push_screen(AlertsScreen(screen_content(self._alerts)))

    def action_settings(self) -> None:
        if self._exit_code is None and self.screen is self._panel:
            self.push_screen(SettingsScreen())

    def _reap_settings(self) -> None:
        """Entrega à tela de configurações a gravação e o processo de chave que terminaram."""
        saved = self.saver.reap()
        key = self.collections.reap_key()
        if isinstance(self.screen, SettingsScreen):
            if saved is not None:
                self.screen.pace_saved(saved)
            if key is not None:
                self.screen.key_finished(key)

    def _draw_alerts(self) -> None:
        block = self._panel.query_one("#alerts", Static)
        block.border_title = block_title(self._alerts)
        block.update(block_content(self._alerts))
        if isinstance(self.screen, AlertsScreen):
            self.screen.show(screen_content(self._alerts))

    def _settled(self) -> bool:
        """Coletas, chave, leitura dos alertas e gravação terminaram, ou o prazo acabou."""
        threads = self._reader.busy or self.saver.busy
        return self.collections.settled and (not threads or self.collections.expired)

    def action_focus_card(self, index: int) -> None:
        if self.screen is not self._panel:
            return
        self._focused_card = index
        self._draw()
        card = list(self._panel.query(".card"))[index]
        scroll = self._panel.query_one("#scroll", VerticalScroll)
        self.call_after_refresh(scroll.scroll_to_widget, card, animate=False, top=True)

    async def action_quit(self) -> None:
        self._close(0)

    def _close(self, code: int) -> None:
        if self._exit_code is not None:
            return
        self._exit_code = code
        self._reader.stop()
        self.collections.terminate()
        if isinstance(self.screen, SettingsScreen):
            self.screen.wipe()
        if self._settled():
            self.exit(return_code=code)
        else:
            # O aviso de encerramento é do painel.
            if self.screen is not self._panel:
                self.pop_screen()
            self._panel.query_one("#footer", Static).update(CLOSING)

    def _cycle(self) -> None:
        self._requested = {}
        self._unchanged = set()
        self.collections.start_all()
        self._draw()

    def _last_attempt(self, harness: Harness) -> datetime | None:
        snapshot = self._reads[harness].snapshot
        return None if snapshot is None else snapshot.last_attempt_at

    def _read(self, done: list[Harness] | None = None) -> None:
        state = files.state_dir()
        self._reads = read_all(state)
        self._health = read_health(state)
        self._now = self._clock()
        for harness in done or ():
            if harness in self._requested:
                if self._last_attempt(harness) == self._requested.pop(harness):
                    self._unchanged.add(harness)
        self._draw()

    def _lay_out(self, width: int) -> None:
        columns = 2 if width >= TWO_COLUMNS_FROM else 1
        self._panel.query_one("#cards").styles.grid_size_columns = columns

    def _draw(self, width: int | None = None) -> None:
        if self._exit_code is not None or not self._reads:
            return
        width = width or self.size.width
        columns = 2 if width >= TWO_COLUMNS_FROM else 1
        # Sobram as colunas menos a barra de rolagem, a borda e o espaçamento do cartão.
        inner = (width - 1) // columns - 4
        bar_cells = 20 if inner >= LONG_BAR_FROM else 10
        header = Content.assemble(
            Content.styled("METREO", "bold"),
            f" · leitura de {format_when(self._now, self._now)}",
            f" · coleta a cada {CYCLE_SECONDS:.0f} s",
        )
        self._panel.query_one("#header", Static).update(header)
        running = self.collections.running
        for index, harness in enumerate(Harness):
            text = card_text(
                harness,
                self._reads[harness],
                self._now,
                width=inner,
                bar_cells=bar_cells,
                collecting=harness in running,
                health=self._health[HARNESS_PROVIDER[harness]],
            )
            content = _toned(Content.styled(text.highlight, "bold"))
            if text.body:
                content = Content("\n\n").join([content, _toned(Content(text.body))])
            focused = index == self._focused_card
            card = self._panel.query_one(f"#{harness.value}", Static)
            card.set_class(focused, "-focused")
            marker = "▶ " if focused else ""
            card.border_title = f"{marker}{index + 1} {HARNESS_NAMES[harness]}"
            card.update(content)
        footer = KEYS_HINT
        if self._unchanged:
            names = ", ".join(HARNESS_NAMES[h] for h in COMMANDS if h in self._unchanged)
            footer += (
                f"\nsem nova coleta: {names} "
                "(coleta recente, em andamento em outro processo ou estado inacessível)"
            )
        self._panel.query_one("#footer", Static).update(footer)

    def _handle_exception(self, error: Exception) -> None:
        """Erro inesperado: fecha sem traceback nem texto da exceção, que pode citar o estado."""
        self.failed = True
        self._return_code = 1
        self.collections.terminate()
        self._close_messages_no_wait()

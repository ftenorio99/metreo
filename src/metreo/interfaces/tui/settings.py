"""Tela de configurações da TUI: limiar do alerta de ritmo e chave do OpenCode Go (#69).

O limiar usa a mesma configuração da CLI, gravada numa thread porque a trava pode demorar.
A chave é consultada, gravada e removida por subprocessos de `metreo opencode-go key`. A tela
não avalia alertas, não inicia coleta e nunca mostra a chave.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Input, Static

from metreo.collectors.opencode_go import ENV_VAR, valid_key
from metreo.intelligence.presentation import (
    ALERT_ERROR_TEXTS,
    INVALID_DEFICIT,
    PACE_UNAVAILABLE,
    pace_status_text,
)
from metreo.storage import alert_settings, files, records

from .collection import KeyResult

ACTIONS = (
    "Alterar o limiar",
    "Desligar o alerta de ritmo",
    "Gravar a chave do OpenCode Go",
    "Remover a chave do OpenCode Go",
)
_LIMIT, _OFF, _SET, _CLEAR = range(len(ACTIONS))

LIST_HINT = "↑↓ escolher · Enter executar · c ou Esc voltar · q sair"
FIELD_HINT = "Enter gravar · Esc cancelar · Ctrl+C sair"
CONFIRM_HINT = "s remover · n ou Esc cancelar · q sair"
SAVING_HINT = "gravando… aguarde · q sair"
KEY_HINT = "↑↓ escolher · Esc cancelar a operação · q sair"

SAVING = "◌ gravando o limiar…"
APPLIES_LATER = "✓ vale na próxima coleta, que o painel inicia a cada 60 s"
UNCHANGED = "✓ nada foi alterado"
CANCELLED = "! operação cancelada; confira a situação da chave"
QUERYING = "◌ consultando a chave…"
INTERNAL = "! erro interno do METREO"
INVALID_KEY = "! chave inválida"
CONFIRM = "! Remover a chave do OpenCode Go do cofre? s remove, n cancela."
VARIABLE_WARNING = (
    f"! {ENV_VAR} está definida e prevalece sobre o cofre: "
    "gravar ou remover não muda a chave em uso"
)
_KEY_PROGRESS = {"set": "◌ gravando a chave…", "clear": "◌ removendo a chave…"}
_PREFIX = "opencode-go: "
_RECOVERY = 'veja "Recuperação de estado local" no README'


def _pace_failure(error: str) -> str:
    return f"! {PACE_UNAVAILABLE}: {ALERT_ERROR_TEXTS[error]}; {_RECOVERY}"


def key_text(result: KeyResult) -> str:
    """O texto da CLI, sem o prefixo. Uma saída fora do formato nunca é exibida."""
    if result.code == 0:
        output = result.stdout
    elif result.code in (1, 2):
        output = result.stdout if result.action == "status" else result.stderr
    else:
        return INTERNAL
    lines = output.splitlines()
    if len(lines) != 1 or not lines[0].startswith(_PREFIX):
        return INTERNAL
    return f"{'✓' if result.code == 0 else '!'} {lines[0].removeprefix(_PREFIX)}"


@dataclass(frozen=True)
class Saved:
    """Uma gravação do limiar que terminou; `error` é o motivo de ela não ter acontecido."""

    error: str | None = None
    internal: bool = False


class PaceSaver:
    """Grava o limiar numa thread `daemon`; um pedido durante a gravação é ignorado."""

    def __init__(self, save: Callable[[float | None], None] | None = None) -> None:
        self._save = save
        self._thread: threading.Thread | None = None
        self._result = Saved()

    @property
    def pending(self) -> bool:
        """Há uma gravação em andamento ou ainda não recolhida."""
        return self._thread is not None

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, threshold: float | None) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, args=(threshold,), daemon=True)
        self._thread.start()

    def reap(self) -> Saved | None:
        if self._thread is None or self._thread.is_alive():
            return None
        self._thread = None
        return self._result

    def _run(self, threshold: float | None) -> None:
        try:
            (self._save or alert_settings.save)(threshold)
        except records.CorruptState:  # subclasse de `OSError`: vem antes
            self._result = Saved("corrupt_state")
        except files.LockTimeout:
            self._result = Saved("lock_timeout")
        except OSError:
            self._result = Saved("unreadable")
        except Exception:
            self._result = Saved(internal=True)
        else:
            self._result = Saved()


class KeyInput(Input):
    """Campo mascarado: a colagem é validada inteira, e nada sai para a área de transferência."""

    class Rejected(Message):
        """Uma colagem inválida foi recusada, e o campo, esvaziado."""

    def __init__(self, *, id: str) -> None:
        super().__init__(password=True, select_on_focus=False, id=id)

    def action_copy(self) -> None:
        pass

    def action_cut(self) -> None:
        pass

    def action_paste(self) -> None:
        if self.app.clipboard:
            self._insert_pasted(self.app.clipboard)

    def _on_paste(self, event: events.Paste) -> None:
        # Sem isto, o `_on_paste` do `Input` também roda e insere só a primeira linha.
        event.prevent_default()
        event.stop()
        self._insert_pasted(event.text)

    def _insert_pasted(self, text: str) -> None:
        for ending in ("\r\n", "\n", "\r"):
            if text.endswith(ending):
                text = text.removesuffix(ending)
                break
        if valid_key(text):
            self.replace(text, *self.selection)
        else:
            self.value = ""
            self.post_message(self.Rejected())


class SettingsScreen(Screen[None]):
    """Limiar do alerta de ritmo e chave do OpenCode Go, só pelo teclado."""

    AUTO_FOCUS = ""
    CSS = """
    #settings { height: 1fr; overflow-y: scroll; scrollbar-size-vertical: 1; padding: 0 1; }
    #settings Static { height: auto; }
    #settings Input {
        height: 1; border: none; padding: 0;
        color: ansi_default; background: ansi_default; background-tint: transparent;
    }
    #settings Input:focus { border: none; background-tint: transparent; }
    #settings Input > .input--cursor { color: ansi_default; text-style: reverse; }
    #settings-actions { margin: 1 0; height: auto; }
    #settings-footer { dock: bottom; height: auto; }
    """
    BINDINGS = [
        Binding("up", "move(-1)"),
        Binding("down", "move(1)"),
        Binding("enter", "execute"),
        Binding("escape", "back"),
        Binding("c", "leave"),
        Binding("s", "confirm"),
        Binding("n", "refuse"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._mode = "list"
        self._selected = _LIMIT

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="settings", can_focus=False):
            yield Static("Configurações", markup=False)
            yield Static(id="pace-status", markup=False)
            yield Static(id="key-status", markup=False)
            yield Static(VARIABLE_WARNING, id="variable", markup=False)
            with Vertical(id="settings-actions"):
                for index in range(len(ACTIONS)):
                    yield Static(id=f"action-{index}", markup=False)
            yield Static(id="prompt", markup=False)
            yield Input(id="limit-field", select_on_focus=False)
            yield KeyInput(id="key-field")
            yield Static(id="message", markup=False)
        yield Static(id="settings-footer", markup=False)

    def on_mount(self) -> None:
        self.query_one("#variable").display = self.app.collections.variable_defined
        self._show_pace()
        self._query_key()
        self._draw()

    def on_resize(self) -> None:
        self.call_after_refresh(self._reveal)

    def wipe(self) -> None:
        """Esvazia o campo da chave."""
        for field in self.query(KeyInput):
            field.value = ""

    # --- teclas --------------------------------------------------------------------------

    def action_move(self, step: int) -> None:
        if self._mode != "list":
            return
        self._selected = min(max(self._selected + step, 0), len(ACTIONS) - 1)
        self._draw()

    def action_execute(self) -> None:
        if self._mode != "list" or self._busy() is not None:
            return
        self._say("")
        if self._selected == _OFF:
            self._save(None)
        elif self._selected == _CLEAR:
            self._enter("confirm")
        else:
            self._enter("limit" if self._selected == _LIMIT else "key")

    def action_back(self) -> None:
        if self._mode != "list":
            self._give_up()
        elif self._busy() == "key":
            self.app.collections.cancel_key()
            self._say(CANCELLED)
        elif self._busy() is None:
            self.dismiss()

    def action_leave(self) -> None:
        if self._mode == "list" and self._busy() is None:
            self.dismiss()

    def action_confirm(self) -> None:
        if self._mode == "confirm":
            self._enter("list")
            self._operate("clear")

    def action_refuse(self) -> None:
        if self._mode == "confirm":
            self._give_up()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self._mode == "limit":
            threshold = alert_settings.parse(event.input.value.replace(",", "."))
            if threshold is None:
                self._say(f"! {INVALID_DEFICIT}")
                return
            self._say("")
            self._enter("list")
            self._save(threshold)
        elif self._mode == "key":
            key = event.input.value
            event.input.value = ""
            if not valid_key(key):
                self._say(INVALID_KEY)
                return
            self._say("")
            self._enter("list")
            self._operate("set", key)

    def on_key_input_rejected(self) -> None:
        self._say(INVALID_KEY)

    # --- operações -----------------------------------------------------------------------

    def pace_saved(self, saved: Saved) -> None:
        self._show_pace()
        if saved.internal:
            self._say(INTERNAL)
        elif saved.error is not None:
            self._say(_pace_failure(saved.error))
        else:
            self._say(APPLIES_LATER)
        self._draw()

    def key_finished(self, result: KeyResult) -> None:
        if result.action == "status":
            if not result.cancelled:
                self._set("#key-status", key_text(result))
        else:
            if not result.cancelled:
                self._say(key_text(result))
            self._query_key()
        self._draw()

    def _busy(self) -> str | None:
        """`pace` ou `key` com uma gravação ou remoção em andamento."""
        if self.app.saver.pending:
            return "pace"
        if self.app.collections.key_action in _KEY_PROGRESS:
            return "key"
        return None

    def _save(self, threshold: float | None) -> None:
        self.app.saver.start(threshold)
        self._say(SAVING)
        self._draw()

    def _operate(self, action: str, key: str | None = None) -> None:
        if self.app.collections.start_key(action, key):
            self._set("#key-status", _KEY_PROGRESS[action])
        else:
            self._say(INTERNAL)
        self._draw()

    def _query_key(self) -> None:
        started = self.app.collections.start_key("status")
        self._set("#key-status", QUERYING if started else INTERNAL)

    def _show_pace(self) -> None:
        threshold, error = alert_settings.read()
        text = f"✓ {pace_status_text(threshold)}" if error is None else _pace_failure(error.value)
        self._set("#pace-status", text)

    # --- desenho -------------------------------------------------------------------------

    def _give_up(self) -> None:
        self._enter("list")
        self._say(UNCHANGED)

    def _enter(self, mode: str) -> None:
        self._mode = mode
        for field in self.query(Input):
            field.value = ""
        self._draw()

    def _set(self, selector: str, text: str) -> None:
        self.query_one(selector, Static).update(text)

    def _say(self, text: str) -> None:
        message = self.query_one("#message", Static)
        message.update(text)
        message.display = bool(text)

    def _draw(self) -> None:
        for index, label in enumerate(ACTIONS):
            marker = "▶" if index == self._selected else " "
            self._set(f"#action-{index}", f"{marker} {label}")
        prompts = {
            "limit": "Limiar em pp, maior que 1 e no máximo 100:",
            "key": "Chave de API do OpenCode Go:",
            "confirm": CONFIRM,
        }
        prompt = self.query_one("#prompt", Static)
        prompt.update(prompts.get(self._mode, ""))
        prompt.display = self._mode in prompts
        for name, selector in (("limit", "#limit-field"), ("key", "#key-field")):
            field = self.query_one(selector, Input)
            field.display = self._mode == name
            if field.display:
                field.focus()
        if self._mode in ("list", "confirm"):
            self.set_focus(None)
        busy = self._busy()
        if busy == "pace":
            hint = SAVING_HINT
        elif busy == "key":
            hint = KEY_HINT
        else:
            hints = {"list": LIST_HINT, "confirm": CONFIRM_HINT}
            hint = hints.get(self._mode, FIELD_HINT)
        self._set("#settings-footer", hint)
        self.call_after_refresh(self._reveal)

    def _reveal(self) -> None:
        """Rola até a ação selecionada e, havendo, até o campo ou a confirmação."""
        if not self.is_attached:  # a saída da TUI já fechou a tela
            return
        targets = [f"#action-{self._selected}"]
        targets += {"limit": ["#limit-field"], "key": ["#key-field"], "confirm": ["#prompt"]}.get(
            self._mode, []
        )
        for selector in targets:
            self.query_one(selector).scroll_visible(animate=False, immediate=True)

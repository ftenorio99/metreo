"""Ciclo, diferença entre modelos, ações e avisos do indicador (issue #67)."""

from dataclasses import dataclass

from gnome_fakes import NOW, Loop, reading
from metreo.core.alerts import AlertError
from metreo.interfaces.gnome import indicator, menu
from metreo.interfaces.gnome.collection import ClaudeCollection
from metreo.interfaces.gnome.state import AlertsReading, Plan
from test_status_cli import metric, snapshot

KEY_MISSING = AlertsReading(quota_error=AlertError.KEY_UNAVAILABLE)


@dataclass
class Reader:
    """Devolve `result`, ou o levanta; `vault` diz se a próxima leitura consulta o cofre."""

    result: object = None
    vault: bool = True

    def __post_init__(self) -> None:
        self.result = self.result or reading()
        self.forced: list[bool] = []

    def plan(self, *, force=False) -> Plan:
        self.forced.append(force)
        return Plan(0.0, (), alerts=True, quota=force or self.vault)

    def read(self, plan):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def codex(value):
    found = metric(value=value, now=NOW)
    return reading(codex_cli=snapshot(found.identity.harness, found, now=NOW))


def test_reads_on_start_and_every_30_s_one_at_a_time() -> None:
    """CA10."""
    reader = Reader(codex(12.0))
    loop = Loop(reader)
    assert loop.backend.period == 30
    assert len(loop.threads) == 1 and loop.backend.label == "METREO: sem leitura"
    loop.backend.timer()
    assert len(loop.threads) == 1 and reader.forced == [False]
    loop.finish()
    assert loop.backend.label == "Codex 12% 5h"
    loop.backend.timer()
    assert len(loop.threads) == 1


def test_backend_only_receives_what_changed() -> None:
    """CA10."""
    reader = Reader(codex(12.0))
    loop = Loop(reader)
    loop.finish()
    loop.backend.calls.clear()
    loop.backend.timer()
    loop.finish()
    assert loop.backend.calls == []
    reader.result = codex(11.0)
    loop.backend.timer()
    loop.finish()
    changed = {call[0] if call[0] != "text" else call[1] for call in loop.backend.calls}
    assert changed >= {"label", "icon", "codex_cli"}
    assert "claude_code" not in changed and "quit" not in changed
    shown = loop.backend.shown()
    assert shown["codex_cli"].startswith("● Codex CLI · 11% 5h")


def test_unexpected_error_keeps_the_last_menu_until_a_good_cycle() -> None:
    """CA14."""
    reader = Reader(RuntimeError("segredo no texto"))
    loop = Loop(reader)
    loop.finish()
    shown = loop.backend.shown()
    assert shown["internal_error"] == menu.INTERNAL_ERROR
    assert shown["read_at"] == "estado ainda não lido"
    assert not any("segredo" in text for text in shown.values())

    reader.result = codex(12.0)
    loop.backend.timer()
    loop.finish()
    assert "internal_error" not in loop.backend.shown()

    reader.result = RuntimeError()
    loop.backend.timer()
    loop.finish()
    assert loop.backend.label == "Codex 12% 5h"
    assert loop.backend.shown()["internal_error"] == menu.INTERNAL_ERROR


def test_retry_item_forces_a_full_read() -> None:
    """CA12."""
    reader = Reader(reading(alerts=KEY_MISSING), vault=False)
    loop = Loop(reader)
    loop.finish()
    assert loop.backend.shown()["retry"] == "Tentar ler os alertas de franquia de novo"
    loop.backend.on_action(menu.Action.RETRY)
    assert reader.forced == [False, True] and len(loop.threads) == 1


def test_retry_during_a_read_without_the_vault_runs_once_afterwards() -> None:
    """CA12."""
    reader = Reader(reading(alerts=KEY_MISSING), vault=False)
    loop = Loop(reader)
    for _ in range(3):
        loop.backend.on_action(menu.Action.RETRY)
    assert len(loop.threads) == 1
    loop.finish()
    assert reader.forced == [False, True]


def test_retry_during_a_read_with_the_vault_is_served_by_it() -> None:
    """CA12."""
    reader = Reader(reading(alerts=KEY_MISSING), vault=True)
    loop = Loop(reader)
    loop.backend.on_action(menu.Action.RETRY)
    loop.finish()
    assert reader.forced == [False]


def test_terminal_error_stays_until_a_terminal_opens() -> None:
    """CA16."""
    opened = [False, True]
    failures = []

    def open_terminal(target, on_failure):
        failures.append(on_failure)
        return opened.pop(0)

    loop = Loop(Reader(), open_terminal)
    loop.finish()
    loop.backend.on_action(menu.Action.TUI)
    assert loop.backend.shown()["terminal_error"] == (
        "! não foi possível abrir um terminal; rode metreo tui ou metreo status"
    )
    loop.backend.timer()
    loop.finish()
    assert "terminal_error" in loop.backend.shown()
    loop.backend.on_action(menu.Action.STATUS)
    assert "terminal_error" not in loop.backend.shown()
    failures[-1]()
    loop.finish()
    assert "terminal_error" in loop.backend.shown()


def test_quit_stops_the_backend() -> None:
    """CA17."""
    loop = Loop(Reader())
    loop.backend.on_action(menu.Action.QUIT)
    assert loop.backend.stopped


def test_missing_panel_warns_once_per_drop() -> None:
    """CA19."""
    loop = Loop(Reader())
    loop.backend.panel(False)
    loop.backend.panel(False)
    assert loop.warnings == [indicator.NO_PANEL]
    assert "ubuntu-appindicators" in loop.warnings[0] and "metreo tui" in loop.warnings[0]
    loop.backend.panel(True)
    loop.backend.panel(False)
    assert len(loop.warnings) == 2
    loop.finish()
    assert loop.backend.shown()["quit"] == "Sair"


class Running:
    def __init__(self) -> None:
        self.waited = False

    def wait(self) -> None:
        self.waited = True


class Collection:
    def __init__(self) -> None:
        self.started: list[Running] = []

    def start(self):
        self.started.append(Running())
        return self.started[-1]


def test_collects_claude_on_open_and_every_120_s_without_blocking() -> None:
    """Issue #86, CA10: a espera vai para outra thread e o estado é relido no fim."""
    reader, collection = Reader(), Collection()
    loop = Loop(reader, collection=collection)
    assert set(loop.backend.timers) == {30, 120}
    assert len(collection.started) == 1 and not collection.started[0].waited
    loop.finish()
    assert collection.started[0].waited
    assert len(reader.forced) == 2
    loop.backend.timers[120]()
    assert len(collection.started) == 2
    loop.finish()
    assert len(reader.forced) == 3


def test_closing_ends_the_collection_it_started() -> None:
    """Issue #86, CA10: sessão própria, `SIGTERM` e espera de até 6 s."""
    calls: list = []

    class Child:
        code = None

        def __init__(self, argv, **kwargs) -> None:
            calls.append(("spawn", argv, kwargs))

        def poll(self):
            return self.code

        def terminate(self) -> None:
            calls.append(("terminate",))

        def wait(self, timeout=None) -> None:
            calls.append(("wait", timeout))

    environ = {"PATH": "/x", "METREO_OPENCODE_GO_API_KEY": "segredo"}
    collection = ClaudeCollection("/py", Child, environ)
    child = collection.start()
    assert collection.start() is None
    _, argv, kwargs = calls[0]
    assert argv == ["/py", "-I", "-m", "metreo", "claude", "collect"]
    assert kwargs["start_new_session"] and kwargs["env"] == {"PATH": "/x"}
    collection.close()
    assert calls[1:] == [("terminate",), ("wait", 6.0)]
    child.code = 0
    assert collection.start() is None

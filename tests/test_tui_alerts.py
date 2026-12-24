"""Alertas na TUI (issue #17): bloco, tela, leitura em segundo plano e sem duplicação."""

import asyncio
import json
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta

import pytest
from textual.containers import VerticalScroll
from textual.widgets import Static

from metreo.core.alerts import ActiveAlert, AlertError, AlertKind, AlertView
from metreo.core.provider_health import Provider, Severity
from metreo.core.snapshot import Harness
from metreo.intelligence.presentation import EVENTS_INCOMPLETE, NO_EVENTS
from metreo.interfaces.cli import alerts as cli
from metreo.interfaces.cli.main import main
from metreo.interfaces.tui.alerts import AlertReader, Reading, screen_content
from metreo.interfaces.tui.app import MetreoApp
from metreo.storage import alerts, dedup, files
from metreo.storage.snapshots import ReadError
from test_alerts_cli import event, incident, open_incident, quota, seed
from test_tui_app import PROCESSES, World, footer, screen_text


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    return files.state_dir()


class Panel(World):
    """O `World` da TUI com a leitura dos alertas injetada."""

    def __init__(self, read=None) -> None:
        super().__init__()
        if read is not None:
            self.app = MetreoApp(
                self.collections, lambda: self.now, lambda: self.seconds, read_alerts=read
            )


def drive(world, steps, size=(120, 40)) -> None:
    async def run() -> None:
        async with world.app.run_test(size=size) as pilot:
            await pilot.pause()
            await steps(pilot)

    asyncio.run(run())


async def settle(world, pilot, condition) -> None:
    """Recolhe leituras até a condição valer, sem avançar o relógio."""
    for _ in range(200):
        await world.advance(pilot, 0)
        if condition():
            return
        await pilot.pause(0.01)
    raise AssertionError("a leitura dos alertas não chegou")


def block(app) -> str:
    """O texto do bloco, sem as linhas da borda."""
    text = screen_text(app.screen_stack[0].query_one("#alerts", Static))
    return "\n".join(text.strip().splitlines()[1:])


def block_title(app) -> str:
    return app.screen_stack[0].query_one("#alerts", Static).border_title


def view_text(app) -> str:
    return str(app.screen.query_one("#alerts-view Static", Static).render())


def constant(view, pace_error=None):
    return lambda: Reading(view, pace_error)


def numbered(count):
    return tuple(quota(AlertKind.QUOTA_CRITICAL, window=f"w{n}") for n in range(count))


def test_block_above_the_cards_shows_up_to_five_alerts_in_order() -> None:
    """CA14."""
    release = threading.Event()
    active = (*numbered(5), ActiveAlert(kind=AlertKind.BLOCKED, current=True, harness="codex_cli"))

    def read():
        release.wait(5)
        return Reading(AlertView(active=active))

    world = Panel(read)

    async def steps(pilot) -> None:
        app = world.app
        assert block(app).strip() == "lendo alertas…"
        release.set()
        await settle(world, pilot, lambda: "lendo" not in block(app))
        lines = block(app).strip().splitlines()
        assert lines[0] == "■ bloqueio · Codex CLI"
        assert [line.split(" · ")[0] for line in lines[1:5]] == ["✖ franquia crítica"] * 4
        assert lines[5:] == ["e mais 1 · tecle a"]
        assert block_title(app) == "a Alertas · 6 ativos"
        cards = app.query_one("#cards")
        assert app.query_one("#alerts").region.bottom <= cards.region.y

    drive(world, steps)


def test_block_says_when_there_is_no_alert() -> None:
    """CA14."""
    world = Panel()

    async def steps(pilot) -> None:
        await settle(world, pilot, lambda: block(world.app).strip() == "nenhum alerta ativo")
        assert block_title(world.app) == "a Alertas"

    drive(world, steps)


def test_alerts_screen_opens_scrolls_updates_and_closes() -> None:
    """CA15."""
    views = [AlertView(active=numbered(40))]
    world = Panel(lambda: Reading(views[-1]))

    async def steps(pilot) -> None:
        app = world.app
        await settle(world, pilot, lambda: "crítica" in block(app))
        assert "a alertas" in footer(app)
        for closing in ("a", "escape"):
            await pilot.press("a")
            await pilot.pause()
            scroll = app.screen.query_one("#alerts-view", VerticalScroll)
            assert scroll.has_focus
            text = view_text(app)
            assert text.count("franquia crítica") == 40
            assert "Eventos das últimas 24 h\nnenhum evento nas últimas 24 h" in text
            for down, up in (("down", "up"), ("pagedown", "pageup")):
                before = scroll.scroll_target_y
                await pilot.press(down)
                await pilot.pause(0.3)
                assert scroll.scroll_target_y > before
                await pilot.press(up)
                await pilot.pause(0.3)
                assert scroll.scroll_target_y == before
            await pilot.press("question_mark")
            assert len(app.screen_stack) == 2 and app.screen.query("#alerts-view")
            await pilot.press(closing)
            await pilot.pause()
            assert len(app.screen_stack) == 1
        await pilot.press("a")
        views.append(AlertView(active=numbered(1)))
        await world.advance(pilot, 60)
        await settle(world, pilot, lambda: view_text(app).count("franquia crítica") == 1)
        await pilot.press("a", "question_mark")
        help_text = str(app.screen.query_one("#help Static", Static).render())
        assert "\n  a " in help_text
        await pilot.press("a")
        assert len(app.screen_stack) == 2 and app.screen.query("#help")

    drive(world, steps, size=(80, 20))


def test_every_item_has_symbol_and_text_and_titles_stay_literal() -> None:
    """CA16: 40 colunas, sem corte, e título sem cor própria."""
    title = "[red] falha ! total ■ da API · ! agora"
    view = AlertView(
        active=(
            open_incident(Severity.MINOR, data=incident(title), current=False),
            quota(AlertKind.PACE_DEFICIT),
        ),
        quota_error=AlertError.KEY_UNAVAILABLE,
    )
    world = Panel(constant(view))

    async def steps(pilot) -> None:
        app = world.app
        await settle(world, pilot, lambda: "incidente" in block(app))
        widget = app.query_one("#alerts", Static)
        content = widget.render()
        lines = content.plain.splitlines()
        assert [line.split(" ")[0] for line in lines] == ["!", "◆", "▼"]
        assert title in lines[1]
        assert "não confirmado pela leitura atual" in lines[1]
        colored = [(content.plain[s.start : s.end], str(s.style)) for s in content.spans]
        assert colored == [("!", "ansi_red"), ("◆", "ansi_yellow"), ("▼", "ansi_yellow")]
        drawn = "".join(screen_text(widget).split())
        for line in lines:
            assert "".join(line.split()) in drawn

    drive(world, steps, size=(40, 30))


def test_each_kind_has_its_own_symbol_and_text_on_the_screen() -> None:
    """CA16: os sete tipos na tela de alertas, em 40 colunas e sem corte."""
    fields = {
        "harness": None,
        "window": None,
        "identity": None,
        "provider": Provider.OPENAI,
        "incident_id": "abc",
        "severity": Severity.MINOR,
        "incident": incident(),
    }
    expected = {
        AlertKind.BLOCKED: "■ bloqueio",
        AlertKind.QUOTA_CRITICAL: "✖ franquia crítica",
        AlertKind.PACE_DEFICIT: "▼ déficit de ritmo",
        AlertKind.WINDOW_RENEWED: "● janela renovada",
        AlertKind.INCIDENT_OPENED: "◆ incidente aberto",
        AlertKind.INCIDENT_SEVERITY_CHANGED: "◇ incidente mudou de severidade",
        AlertKind.INCIDENT_RESOLVED: "✓ incidente resolvido",
    }
    assert set(expected) == set(AlertKind)
    events = tuple(
        event(number, kind, **(fields if "incident" in kind.value else {}))
        for number, kind in enumerate(expected)
    )
    world = Panel(constant(AlertView(events=events)))

    async def steps(pilot) -> None:
        app = world.app
        await settle(world, pilot, lambda: "nenhum" in block(app))
        await pilot.press("a")
        await pilot.pause()
        widget = app.screen.query_one("#alerts-view Static", Static)
        content = widget.render()
        colored = [content.plain[s.start : s.end] for s in content.spans if str(s.style) != "bold"]
        assert colored == ["◇", "◆", "●", "▼", "✖", "■"]  # o `✓` não tem cor
        lines = view_text(app).splitlines()
        shown = lines[lines.index("Eventos das últimas 24 h") + 1 :]
        assert [line.split(" · ")[0] for line in shown] == list(reversed(expected.values()))
        drawn = "".join(screen_text(widget).split())
        for line in shown:
            assert "".join(line.split()) in drawn

    drive(world, steps, size=(40, 50))


def test_end_of_the_health_check_alone_asks_for_one_read() -> None:
    """CA18: sem outra coleta terminando nem o prazo de 60 s."""
    reads = []
    world = Panel(lambda: reads.append(None) or Reading(AlertView()))

    async def steps(pilot) -> None:
        reader = world.app._reader
        await settle(world, pilot, lambda: reader._thread is None)
        assert len(reads) == 1
        await world.advance(pilot, 1)
        assert len(reads) == 1 and reader._thread is None
        world.finish("health")
        await world.advance(pilot, 1)
        await settle(world, pilot, lambda: len(reads) == 2 and reader._thread is None)
        await world.advance(pilot, 1)
        assert len(reads) == 2 and reader._thread is None

    drive(world, steps)


def test_panel_only_reads_and_never_evaluates(state, monkeypatch) -> None:
    """CA4: com uma franquia crítica ainda não avaliada, a TUI não a avalia."""
    seed(state)
    called = []
    monkeypatch.setattr(alerts, "refresh", lambda *args: called.append(None) or AlertView())
    world = Panel()

    async def steps(pilot) -> None:
        reader = world.app._reader
        for seconds in (0, 60):
            await world.advance(pilot, seconds)
            await settle(world, pilot, lambda: reader._thread is None)
            assert block(world.app).strip() == "nenhum alerta ativo"

    drive(world, steps)
    assert called == []
    assert not (state / "alerts" / "quota.json").exists()


def test_slow_read_does_not_block_the_interface_and_requests_are_merged() -> None:
    """CA17 e CA18: abre, fim de coleta e a cada 60 s; pedidos juntos viram uma leitura."""
    release = threading.Event()
    reads = []

    def read():
        reads.append(None)
        release.wait(5)
        return Reading(AlertView())

    world = Panel(read)

    async def steps(pilot) -> None:
        app = world.app
        assert len(reads) == 1
        await pilot.press("question_mark")
        await pilot.pause()
        assert app.screen.query("#help")
        await pilot.press("escape")
        world.finish("codex")
        await world.advance(pilot, 1)
        world.finish("health")
        await world.advance(pilot, 1)
        assert len(reads) == 1
        release.set()
        await settle(world, pilot, lambda: not app._reader.busy)
        await settle(world, pilot, lambda: len(reads) == 2 and not app._reader.busy)
        world.finish(*PROCESSES)
        await world.advance(pilot, 1)
        await settle(world, pilot, lambda: len(reads) == 3 and not app._reader.busy)
        # Sem coletas novas: o ciclo de 60 s das coletas fica para trás do prazo dos alertas.
        world.collections.start_all = lambda: None
        world.collections.start_health = lambda: None
        world.finish(*PROCESSES)
        await world.advance(pilot, 1)
        await settle(world, pilot, lambda: not app._reader.busy)
        before = len(reads)
        await world.advance(pilot, 60)
        await settle(world, pilot, lambda: len(reads) == before + 1)

    drive(world, steps)


def test_quit_waits_for_the_read_in_progress_up_to_6_seconds() -> None:
    """CA18."""
    for finishes in (True, False):
        release = threading.Event()
        world = Panel(lambda release=release: release.wait(20) and Reading(AlertView()))

        async def steps(pilot, world=world, release=release, finishes=finishes) -> None:
            world.finish(*PROCESSES)
            await pilot.press("q")
            assert footer(world.app).strip() == "encerrando coletas…"
            if finishes:
                release.set()
                for _ in range(100):
                    if world.app.return_code == 0:
                        break
                    await asyncio.sleep(0.01)
                    world.app.tick()
            else:
                await world.advance(pilot, 5.9)
                assert world.app.return_code is None
                await world.advance(pilot, 0.1)
            assert world.app.return_code == 0

        drive(world, steps)
        release.set()


def test_reader_runs_one_read_at_a_time() -> None:
    """CA17."""
    release = threading.Event()
    reads = []
    reader = AlertReader(lambda: reads.append(None) or release.wait(5) and Reading())
    for _ in range(5):
        reader.request()
    assert reader.busy and reader.reap() is None
    release.set()
    for _ in range(2):
        reader._thread.join(5)
        assert reader.reap() == Reading()
    assert len(reads) == 2 and reader.reap() is None


def test_errors_show_with_the_reason_and_what_could_be_read() -> None:
    """CA19."""
    view = AlertView(
        active=(open_incident(Severity.MAJOR),),
        quota_error=AlertError.LOCK_TIMEOUT,
        incident_error=AlertError.CORRUPT_STATE,
    )
    world = Panel(constant(view, ReadError.UNREADABLE))

    async def steps(pilot) -> None:
        await settle(world, pilot, lambda: "!" in block(world.app))
        assert block(world.app).strip().splitlines() == [
            "! alertas de franquia indisponíveis: estado ocupado por outro processo",
            "! alertas de incidente indisponíveis: arquivo corrompido ou de outra versão",
            "! limiar de ritmo indisponível: sem acesso ao estado",
            "◆ incidente · OpenAI · severidade alta · id abc",
        ]

    drive(world, steps, size=(120, 40))
    empty = Panel(constant(AlertView(), ReadError.CORRUPT_STATE))

    async def without_alerts(pilot) -> None:
        await settle(empty, pilot, lambda: "!" in block(empty.app))
        assert "nenhum alerta ativo" not in block(empty.app)

    drive(empty, without_alerts)


def test_unexpected_read_error_keeps_the_panel_open() -> None:
    """CA19."""

    def read():
        raise RuntimeError("synthetic secret")

    world = Panel(read)

    async def steps(pilot) -> None:
        await settle(world, pilot, lambda: block(world.app).strip() == "! alertas: erro interno")
        content = world.app.query_one("#alerts", Static).render()
        assert [content.plain[s.start : s.end] for s in content.spans] == ["!"]
        await pilot.press("a")
        await pilot.pause()
        assert view_text(world.app) == "! alertas: erro interno"
        assert world.app.return_code is None and not world.app.failed

    drive(world, steps)


@pytest.mark.parametrize(
    ("view", "pace_error", "last"),
    [
        (AlertView(quota_error=AlertError.LOCK_TIMEOUT), None, EVENTS_INCOMPLETE),
        (AlertView(incident_error=AlertError.CORRUPT_STATE), None, EVENTS_INCOMPLETE),
        (AlertView(), None, NO_EVENTS),
        (AlertView(), ReadError.UNREADABLE, NO_EVENTS),
        (
            AlertView(events=(event(1),), quota_error=AlertError.LOCK_TIMEOUT),
            None,
            "✖ franquia crítica",
        ),
    ],
)
def test_screen_does_not_deny_events_it_could_not_read(view, pace_error, last) -> None:
    """#60, CA2 e CA3."""
    text = screen_content(Reading(view, pace_error)).plain
    shown = text.split("Eventos das últimas 24 h\n")[1]
    assert shown.startswith(last) and len(shown.splitlines()) == 1


def document(capsys):
    capsys.readouterr()
    assert main(["alerts", "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def read_panel(expected: str) -> str:
    """Abre a TUI com a leitura de verdade e devolve o texto da tela de alertas."""
    world = Panel()
    texts = []

    async def steps(pilot) -> None:
        await settle(world, pilot, lambda: expected in block(world.app))
        await pilot.press("a")
        await pilot.pause()
        texts.append(view_text(world.app))

    drive(world, steps)
    return texts[0]


def test_two_collections_make_one_event_and_nobody_claims_it(state, capsys, monkeypatch) -> None:
    """CA20 e CA21."""
    seed(state)
    command = [sys.executable, "-m", "metreo", "health", "collect", "--provider", "google"]
    children = [subprocess.Popen(command) for _ in range(2)]
    assert [child.wait(30) for child in children] == [0, 0]
    with monkeypatch.context() as patch:

        def claim(*args):
            raise AssertionError("as interfaces não reivindicam eventos")

        patch.setattr(dedup, "claim", claim)
        (event,) = document(capsys)["events"]
        for _ in range(2):
            assert read_panel("crítica").count("franquia crítica") == 2  # ativo e evento
        assert subprocess.run(command, timeout=30).returncode == 0
        assert [item["id"] for item in document(capsys)["events"]] == [event["id"]]
    assert dedup.claim(event["id"], datetime.now(UTC)) is True


def test_saved_pace_and_missing_reset_appear_on_the_panel(state, capsys) -> None:
    """CA12 e CA24."""
    now = datetime.now(UTC).replace(microsecond=0)
    seed(state, 30.0, now=now, resets_in=timedelta(hours=2, minutes=30))
    assert main(["alerts", "pace", "--deficit", "10"]) == 0
    assert "▼ déficit de ritmo" in read_panel("ritmo")

    past = now - timedelta(hours=1)
    (state / "alerts" / "quota.json").unlink()
    seed(state, now=past, resets_in=timedelta(minutes=30), harness=Harness.CLAUDE_CODE)
    seed(state, 50.0)
    assert main(["alerts", "pace", "--off"]) == 0
    alerts.refresh(cli.evaluate_quota, cli.evaluate_incidents, lambda: past)
    seed(state, harness=Harness.CLAUDE_CODE, resets_in=None)
    assert cli.after_collect(0) == 0
    assert "✖ franquia crítica · Claude Code · janela 5h" in read_panel("Claude Code")

"""Tela de configurações da TUI (issue #69), com processos falsos e com o cofre falso."""

import asyncio
import io
import os
import signal
import subprocess
import sys
import threading
import time

import pytest
from rich.color import ColorType
from textual import events
from textual.containers import VerticalScroll
from textual.geometry import Region
from textual.widgets import Input, Static

from metreo.collectors.opencode_go import ATTRIBUTES, ENV_VAR, LABEL
from metreo.core.snapshot import Harness
from metreo.interfaces.cli import alerts as alerts_cli
from metreo.interfaces.tui import app as app_module
from metreo.interfaces.tui import settings as settings_module
from metreo.interfaces.tui.collection import Collections
from metreo.interfaces.tui.settings import ACTIONS, PaceSaver, SettingsScreen
from metreo.storage import alert_settings, alerts, files, records
from opencode_fakes import SENTINEL, SecretTool, process_gone
from test_tui_app import COMMANDS, Child, World, card, footer, screen_text

UP_TO_SET = ("down", "down")
UP_TO_CLEAR = ("down", "down", "down")
OFF = "✓ alerta de ritmo: desligado"
UNCHANGED = "✓ nada foi alterado"
RECOVERY = 'veja "Recuperação de estado local" no README'


def pipe(data: str):
    reader, writer = os.pipe()
    os.write(writer, data.encode())
    os.close(writer)
    return os.fdopen(reader, "rb")


class Stdin(io.BytesIO):
    """Guarda o que foi escrito depois de fechado."""

    written = b""

    def close(self) -> None:
        if not self.closed:
            self.written = self.getvalue()
        super().close()


class KeyChild(Child):
    def __init__(self, argv, **kwargs) -> None:
        super().__init__(argv, **kwargs)
        self.command = f"key {argv[-1]}"
        self.stdin = Stdin() if kwargs["stdin"] == subprocess.PIPE else None
        self.stdout = self.stderr = None
        self.signals: list[int] = []

    def send_signal(self, signum: int) -> None:
        self.signals.append(signum)

    def end(self, code: int = 0, out: str = "", err: str = "") -> None:
        self.stdout, self.stderr = pipe(out), pipe(err)
        self.code = code


class SettingsWorld(World):
    def spawn(self, argv, **kwargs) -> Child:
        if argv[-2] != "key":
            return super().spawn(argv, **kwargs)
        child = KeyChild(argv, **kwargs)
        self.children.append(child)
        return child

    def keys(self, action: str | None = None) -> list[KeyChild]:
        return [
            child
            for child in self.children
            if isinstance(child, KeyChild) and action in (None, child.argv[-1])
        ]


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    return files.state_dir()


@pytest.fixture
def settings_file(state):
    return state / "alerts" / "settings.json"


def scenario(world, steps, size=(120, 40)) -> None:
    async def run() -> None:
        async with world.app.run_test(size=size) as pilot:
            await pilot.pause()
            await steps(pilot)

    asyncio.run(run())


def text(app, selector: str) -> str:
    widget = app.screen.query_one(selector, Static)
    return " ".join(screen_text(widget).split()) if widget.display else ""


def message(app) -> str:
    return text(app, "#message")


def hint(app) -> str:
    return text(app, "#settings-footer")


def selected(app) -> str:
    marked = [text(app, f"#action-{index}") for index in range(len(ACTIONS))]
    (one,) = [line for line in marked if line.startswith("▶")]
    return one.removeprefix("▶ ")


def field(app, kind: str) -> Input:
    return app.screen.query_one(f"#{kind}-field", Input)


async def open_settings(pilot, *keys) -> None:
    await pilot.press("c", *keys)
    await pilot.pause()


async def paste(pilot, value: str) -> None:
    pilot.app.post_message(events.Paste(value))
    await pilot.pause()


async def until(world, pilot, condition, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "a condição não aconteceu"
        await asyncio.sleep(0.05)
        world.app.tick()
        await pilot.pause()


# --- tela e navegação --------------------------------------------------------------------


def test_c_opens_the_actions_and_the_arrows_stop_at_the_ends() -> None:
    """CA1."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        app = world.app
        for key, back in (("question_mark", "escape"), ("a", "escape")):
            await pilot.press(key)
            screen = app.screen
            await pilot.press("c")
            assert app.screen is screen
            await pilot.press(back)

        await open_settings(pilot)
        assert isinstance(app.screen, SettingsScreen)
        assert text(app, "#pace-status") == OFF
        assert text(app, "#key-status") == "◌ consultando a chave…"
        assert [text(app, f"#action-{i}").removeprefix("▶ ") for i in range(4)] == [
            "Alterar o limiar",
            "Desligar o alerta de ritmo",
            "Gravar a chave do OpenCode Go",
            "Remover a chave do OpenCode Go",
        ]
        await pilot.press("up")
        assert selected(app) == ACTIONS[0]
        await pilot.press("down", "down", "down", "down", "down")
        assert selected(app) == ACTIONS[3]
        await pilot.press("up", "enter")
        assert field(app, "key").display and field(app, "key").has_focus

    scenario(world, steps)


@pytest.mark.parametrize("key", ["c", "escape"])
def test_leaving_the_list_keeps_the_focused_card(key) -> None:
    """CA2."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await pilot.press("3")
        await open_settings(pilot)
        await pilot.press(key)
        await pilot.pause()
        assert not isinstance(world.app.screen, SettingsScreen)
        assert card(world.app, Harness.ANTIGRAVITY).has_class("-focused")

    scenario(world, steps)


@pytest.mark.parametrize("keys", [(), UP_TO_SET, UP_TO_CLEAR])
@pytest.mark.parametrize("stored", [None, 10])
def test_escape_in_a_field_or_confirmation_changes_nothing(settings_file, keys, stored) -> None:
    """CA2."""
    if stored is not None:
        alert_settings.save(stored)
    before = settings_file.read_bytes() if settings_file.exists() else None
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, *keys, "enter")
        if keys != UP_TO_CLEAR:
            await pilot.press("5")
        await pilot.press("escape")
        assert message(world.app) == UNCHANGED
        assert isinstance(world.app.screen, SettingsScreen)
        assert not world.app.screen.query_one("#prompt").display
        assert not any(f.value or f.display for f in world.app.screen.query(Input))

    scenario(world, steps)

    assert (settings_file.read_bytes() if settings_file.exists() else None) == before
    assert [child.argv[-1] for child in world.keys()] == ["status"]


@pytest.mark.parametrize("keys", [(), UP_TO_SET])
def test_shortcuts_are_text_in_a_field_and_ctrl_c_still_quits(keys) -> None:
    """CA2."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        kind = "key" if keys else "limit"
        await open_settings(pilot, *keys, "enter")
        screen = world.app.screen
        await pilot.press("c", "q", "a", "r", "question_mark", "1", "2", "s", "n")
        assert world.app.screen is screen
        assert field(world.app, kind).value == "cqar?12sn"
        assert world.spawned().count("codex") == 1
        await pilot.press("ctrl+c")
        await pilot.pause()
        assert world.app._exit_code == 0

    scenario(world, steps)


def assert_nothing_is_cut(app) -> None:
    """Cada texto visível cabe na largura, quebrando linha, e nenhuma palavra se perde."""
    for widget in app.screen.query(Static):
        if not widget.display or not str(widget.content):
            continue
        drawn = "".join(screen_text(widget).split())
        assert drawn == "".join(str(widget.content).split()), widget.id
        assert widget.region.right <= app.size.width, widget.id


def assert_on_screen(app, selector: str) -> None:
    widget = app.screen.query_one(selector)
    view = app.screen.query_one("#settings", VerticalScroll).region
    assert widget.region.height and view.contains_region(widget.region), selector


@pytest.mark.parametrize("size", [(80, 24), (120, 40), (40, 12)])
def test_no_text_is_cut_and_the_footer_follows_the_mode(size) -> None:
    """CA3."""
    release = threading.Event()
    world = SettingsWorld({ENV_VAR: "sk-x"})
    world.app.saver = PaceSaver(lambda threshold: release.wait(10))

    async def check(pilot, footer_text: str, *visible: str) -> None:
        await pilot.pause()
        app = world.app
        assert hint(app) == footer_text
        if size[0] >= 80:
            assert_nothing_is_cut(app)
        for selector in visible:
            assert_on_screen(app, selector)

    async def steps(pilot) -> None:
        await open_settings(pilot)
        world.keys()[0].end(out=f"opencode-go: chave na variável {ENV_VAR}\n")
        await world.advance(pilot, 0.2)
        await check(pilot, settings_module.LIST_HINT, "#action-0")
        await pilot.press("enter")
        await check(pilot, settings_module.FIELD_HINT, "#limit-field")
        await pilot.press("escape", "down", "down", "down")
        await check(pilot, settings_module.LIST_HINT, "#action-3")
        await pilot.press("enter")
        await check(pilot, settings_module.CONFIRM_HINT, "#action-3")
        await pilot.press("escape", "up", "enter")
        await check(pilot, settings_module.FIELD_HINT, "#key-field")
        await pilot.press("x", "enter")
        await check(pilot, settings_module.KEY_HINT, "#action-2")
        world.keys("set")[0].end(1, err="opencode-go: " + "cofre indisponível " * 6 + "\n")
        await world.advance(pilot, 0.2)
        await pilot.press("up", "enter")
        await check(pilot, settings_module.SAVING_HINT, "#action-1")
        release.set()

    scenario(world, steps, size=size)


def test_only_ansi_colors_and_every_state_has_symbol_and_text() -> None:
    """CA4."""
    world = SettingsWorld({ENV_VAR: "sk-x"})

    def assert_ansi() -> None:
        screen = world.app.screen
        width, height = screen.size
        for widget in screen.query("*"):
            if not widget.display:
                continue
            region = Region(0, 0, *widget.outer_size)
            for strip in widget.render_lines(region):
                for segment in strip:
                    style = segment.style
                    for color in (style.color, style.bgcolor) if style else ():
                        assert color is None or color.type in (
                            ColorType.DEFAULT,
                            ColorType.STANDARD,
                        ), (widget, segment)
        assert width and height

    async def steps(pilot) -> None:
        app = world.app
        await open_settings(pilot)
        assert_ansi()
        for selector in ("#pace-status", "#key-status", "#variable"):
            assert text(app, selector)[0] in "✓!◌"
        for keys in ((), UP_TO_SET):
            await pilot.press(*keys, "enter", "1")
            assert_ansi()
            await pilot.press("escape")
            assert message(app)[0] in "✓!◌"
        await pilot.press("down", "enter")
        assert text(app, "#prompt").startswith("! ")
        assert_ansi()

    scenario(world, steps)


# --- limiar ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (None, OFF),
        ("off", OFF),
        (10, "✓ alerta de ritmo: ligado, com déficit a partir de 10 pp"),
        (1.5, "✓ alerta de ritmo: ligado, com déficit a partir de 1,5 pp"),
    ],
)
def test_shows_the_threshold_with_the_cli_text(capsys, stored, expected) -> None:
    """CA5."""
    if stored is not None:
        alert_settings.save(None if stored == "off" else stored)
    assert alerts_cli.pace(None, False) == 0
    assert capsys.readouterr().out.strip() == expected.removeprefix("✓ ")
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot)
        assert text(world.app, "#pace-status") == expected

    scenario(world, steps)


@pytest.mark.parametrize(
    ("typed", "value"),
    [("1,5", 1.5), ("1.5", 1.5), ("1.01", 1.01), ("100", 100.0)],
)
def test_a_valid_threshold_is_saved(typed, value) -> None:
    """CA6."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, "enter")
        assert field(world.app, "limit").value == ""
        await paste(pilot, typed)
        await pilot.press("enter")
        await until(world, pilot, lambda: not world.app.saver.pending)
        assert not field(world.app, "limit").display

    scenario(world, steps)

    assert alert_settings.load() == value


@pytest.mark.parametrize("typed", ["", "1", "100.01", "0", "-5", "abc", "nan", "inf", "1.000,5"])
def test_an_invalid_threshold_keeps_the_field_open(settings_file, typed) -> None:
    """CA6."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, "enter")
        if typed:
            await paste(pilot, typed)
        await pilot.press("enter")
        assert message(world.app) == (
            "! o limiar deve ser um número maior que 1 e no máximo 100 (ex.: 1.5)"
        )
        assert field(world.app, "limit").display
        assert field(world.app, "limit").value == typed
        assert not world.app.saver.pending

    scenario(world, steps)

    assert not settings_file.exists()


@pytest.mark.parametrize("stored", [10, None])
def test_turning_off_needs_no_confirmation(stored) -> None:
    """CA7."""
    alert_settings.save(stored)
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, "down", "enter")
        await until(world, pilot, lambda: not world.app.saver.pending)
        assert text(world.app, "#pace-status") == OFF
        assert message(world.app) == settings_module.APPLIES_LATER

    scenario(world, steps)

    assert alert_settings.read() == (None, None)


def test_saving_does_not_evaluate_and_the_next_collection_uses_the_value(
    monkeypatch, notifications
) -> None:
    """CA8."""
    seen = []

    def evaluate(quota, incidents, clock):
        seen.append(quota.keywords["deficit_threshold"])
        return alerts.read(clock)

    monkeypatch.setattr(alerts, "refresh", evaluate)
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, "enter", "7", "enter")
        spawned = world.spawned()
        await until(world, pilot, lambda: not world.app.saver.pending)
        assert text(world.app, "#pace-status").endswith("a partir de 7 pp")
        assert message(world.app) == ("✓ vale na próxima coleta, que o painel inicia a cada 60 s")
        assert world.spawned() == spawned

    scenario(world, steps)

    assert seen == [] and notifications.calls == []
    assert alerts_cli.after_collect(0) == 0
    assert seen == [7.0]


def corrupt(path) -> None:
    path.write_text("{quebrado")


def other_version(path) -> None:
    path.write_text('{"schema_version": 2, "entries": []}')


def no_access(path) -> None:
    path.write_text('{"schema_version": 1, "entries": []}')
    path.chmod(0)


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        (corrupt, "arquivo corrompido ou de outra versão"),
        (other_version, "arquivo corrompido ou de outra versão"),
        (no_access, "sem acesso ao estado"),
    ],
)
def test_unreadable_settings_are_reported_and_preserved(settings_file, damage, reason) -> None:
    """CA9."""
    files.ensure_private_dir(settings_file.parent)
    damage(settings_file)
    before = settings_file.stat()
    world = SettingsWorld()
    failure = f"! limiar de ritmo indisponível: {reason}; {RECOVERY}"

    async def steps(pilot) -> None:
        await open_settings(pilot)
        assert text(world.app, "#pace-status") == failure
        for keys in (("enter", "7", "enter"), ("down", "enter")):
            await pilot.press(*keys)
            await until(world, pilot, lambda: not world.app.saver.pending)
            assert message(world.app) == failure
        assert isinstance(world.app.screen, SettingsScreen)

    scenario(world, steps)

    after = settings_file.stat()
    assert (after.st_ino, after.st_mtime_ns, after.st_size) == (
        before.st_ino,
        before.st_mtime_ns,
        before.st_size,
    )


def test_a_busy_lock_is_reported_and_keeps_the_bytes(settings_file, monkeypatch) -> None:
    """CA9."""
    alert_settings.save(10)
    before = settings_file.read_bytes()
    monkeypatch.setattr(records, "LOCK_SECONDS", 0.2)
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, "down", "enter")
        await until(world, pilot, lambda: not world.app.saver.pending)
        assert message(world.app) == (
            f"! limiar de ritmo indisponível: estado ocupado por outro processo; {RECOVERY}"
        )

    with records.lock(settings_file.parent / "settings.lock"):
        scenario(world, steps)

    assert settings_file.read_bytes() == before


def test_while_saving_only_the_arrows_and_quit_work(state) -> None:
    """CA10: teclas, rodapé, painel atualizando e saída à espera da gravação."""
    release = threading.Event()
    saved = []

    def slow(threshold) -> None:
        release.wait(10)
        saved.append(threshold)

    world = SettingsWorld()
    world.app.saver = PaceSaver(slow)

    async def steps(pilot) -> None:
        app = world.app
        await open_settings(pilot, "enter", "7", "enter")
        assert not field(app, "limit").display
        assert message(app) == "◌ gravando o limiar…"
        assert hint(app) == "gravando… aguarde · q sair"
        screen, spawned = app.screen, len(world.children)
        await pilot.press("enter", "escape", "c")
        await pilot.press("down", "enter")  # nenhuma outra gravação, do limiar ou da chave
        await pilot.press("down", "enter", "down", "enter", "s")
        assert selected(app) == ACTIONS[3]
        assert app.screen is screen and len(world.children) == spawned
        assert message(app) == "◌ gravando o limiar…"
        world.finish("codex")
        await world.advance(pilot, 0.2)
        assert "codex_cli" not in [h.value for h in world.collections.running]
        await pilot.press("q")
        await world.advance(pilot, 0.2)
        assert app._exit_code == 0 and app.is_running
        assert "encerrando coletas…" in footer(app.screen_stack[0])
        world.finish(*COMMANDS.values(), "health")
        world.keys()[0].end()
        await world.advance(pilot, 0.2)
        assert app.is_running  # ainda falta a gravação
        release.set()
        while app.saver.busy:
            await asyncio.sleep(0.01)
        world.app.tick()

    scenario(world, steps)

    assert saved == [7.0]
    assert world.app.return_code == 0


# --- chave -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "line", "shown"),
    [
        (0, f"chave na variável {ENV_VAR}", "✓"),
        (0, "chave no cofre de segredos", "✓"),
        (1, "a chave configurada é inválida (cofre)", "!"),
        (1, "a chave configurada é inválida (variável)", "!"),
        (1, "nenhuma chave configurada", "!"),
        (1, f"cofre de segredos indisponível e {ENV_VAR} não definida", "!"),
    ],
)
def test_the_key_situation_comes_from_key_status(code, line, shown) -> None:
    """CA11."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot)
        (child,) = world.keys()
        assert child.argv[-4:] == ["metreo", "opencode-go", "key", "status"]
        assert text(world.app, "#key-status") == "◌ consultando a chave…"
        child.end(code, out=f"opencode-go: {line}\n")
        await world.advance(pilot, 0.2)
        assert text(world.app, "#key-status") == f"{shown} {line}"

    scenario(world, steps)


@pytest.mark.parametrize(
    ("action", "code", "out", "err"),
    [
        ("status", 1, f"Traceback\n  {SENTINEL}\n", ""),
        ("status", 0, f"{SENTINEL}\n", ""),
        ("set", 1, "", f"Traceback (most recent call last):\nopencode-go: {SENTINEL}\n"),
        ("set", 130, "", "opencode-go: operação cancelada\n"),
        ("set", -9, "", ""),
    ],
)
def test_unexpected_process_output_is_never_shown(action, code, out, err) -> None:
    """CA11: o texto vindo do processo."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET)
        if action == "set":
            await pilot.press("enter", "x", "enter")
        world.keys(action)[0].end(code, out, err)
        await world.advance(pilot, 0.2)
        shown = message(world.app) if action == "set" else text(world.app, "#key-status")
        assert shown == "! erro interno do METREO"

    scenario(world, steps)


@pytest.mark.parametrize(("value", "warns"), [("sk-x", True), ("", False), (None, False)])
def test_the_variable_warning_stays_before_and_after_saving(value, warns) -> None:
    """CA12."""
    world = SettingsWorld({} if value is None else {ENV_VAR: value})

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET)
        expected = (
            f"! {ENV_VAR} está definida e prevalece sobre o cofre: "
            "gravar ou remover não muda a chave em uso"
        )
        for keys in (("enter", "x", "enter"), ("down", "enter", "s")):
            assert text(world.app, "#variable") == (expected if warns else "")
            await pilot.press(*keys)
            world.keys()[-1].end(out="opencode-go: ok\n")
            await world.advance(pilot, 0.2)
        assert text(world.app, "#variable") == (expected if warns else "")

    scenario(world, steps)


@pytest.mark.parametrize(
    ("pasted", "value"),
    [
        ("abc\n", "abc"),
        ("abc\r\n", "abc"),
        ("abc\r", "abc"),
        ("a" * 4096, "a" * 4096),
    ],
)
def test_the_key_goes_exactly_to_stdin(pasted, value) -> None:
    """CA13: máscara, um `•` por caractere, e a chave inteira pelo stdin."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET, "enter")
        key = field(world.app, "key")
        await paste(pilot, pasted)
        assert key.value == value
        drawn = "".join(strip.text for strip in key.render_lines(Region(0, 0, *key.outer_size)))
        assert set(drawn.strip()) == {"•"}
        await pilot.press("enter")
        (child,) = world.keys("set")
        assert child.stdin.closed and child.stdin.written == value.encode()
        assert value not in child.argv and value not in child.kwargs["env"].values()
        assert key.value == ""

    scenario(world, steps)


def test_a_typed_key_is_masked_and_replaces_without_confirmation() -> None:
    """CA13."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET, "enter", *"sk-1")
        key = field(world.app, "key")
        assert key._value.plain == "••••"
        await pilot.press("enter")
        assert world.keys("set")[0].stdin.written == b"sk-1"
        assert not world.app.screen.query_one("#prompt").display

    scenario(world, steps)


@pytest.mark.parametrize("typed", ["", "a b", "chavé", "a\x7f", "a" * 4097])
def test_an_invalid_key_is_not_saved(typed) -> None:
    """CA13."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET, "enter")
        key = field(world.app, "key")
        key.value = typed
        await pilot.press("enter")
        assert message(world.app) == "! chave inválida"
        assert key.value == "" and key.display
        assert world.keys("set") == []

    scenario(world, steps)


@pytest.mark.parametrize("pasted", ["abc\ndef", "abc\tdef", "abc\n\n", "a b", "\n", "a" * 4097])
def test_an_invalid_paste_is_refused_whole(pasted) -> None:
    """CA13."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET, "enter", "x")
        key = field(world.app, "key")
        await paste(pilot, pasted)
        assert message(world.app) == "! chave inválida"
        assert key.value == "" and key.display
        assert world.keys("set") == []

    scenario(world, steps)


def test_removal_asks_for_confirmation() -> None:
    """CA14."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        app = world.app
        await open_settings(pilot, *UP_TO_CLEAR)
        for cancel in ("n", "escape"):
            await pilot.press("enter", "enter", "c")
            assert app.screen.query_one("#prompt").display
            await pilot.press(cancel)
            assert message(app) == UNCHANGED
            assert not app.screen.query_one("#prompt").display
            assert world.keys("clear") == []
        await pilot.press("enter", "s")
        (child,) = world.keys("clear")
        assert child.stdin is None
        assert text(app, "#key-status") == "◌ removendo a chave…"
        child.end(1, err="opencode-go: nenhuma chave do METREO no cofre\n")
        await world.advance(pilot, 0.2)
        assert message(app) == "! nenhuma chave do METREO no cofre"
        assert world.keys()[-1].argv[-1] == "status"

    scenario(world, steps)


def test_during_a_key_operation_there_is_only_one_and_escape_cancels_it() -> None:
    """CA16."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        app = world.app
        await open_settings(pilot, *UP_TO_SET, "enter", "x", "enter")
        (status,), (child,) = world.keys("status"), world.keys("set")
        # A consulta em andamento não bloqueia a ação e é cancelada por ela.
        assert status.signals == [signal.SIGINT]
        status.end(130)
        screen, count = app.screen, len(world.children)
        await pilot.press("enter", "c", "up", "up", "enter", "down", "enter")
        assert app.screen is screen and len(world.children) == count
        assert not app.saver.pending and not field(app, "limit").display
        assert selected(app) == ACTIONS[1]
        world.finish("codex")
        await world.advance(pilot, 0.2)
        assert not world.collections.running & {Harness.CODEX_CLI}

        await pilot.press("escape", "escape")
        assert child.signals == [signal.SIGINT] and child.terminated == 0
        assert message(app) == "! operação cancelada; confira a situação da chave"
        child.end(130, err="opencode-go: operação cancelada\n")
        await world.advance(pilot, 0.2)
        assert message(app) == "! operação cancelada; confira a situação da chave"
        assert world.keys()[-1].argv[-1] == "status"
        assert text(app, "#key-status") == "◌ consultando a chave…"
        await pilot.press("escape")
        assert not isinstance(app.screen, SettingsScreen)

    scenario(world, steps)


class Vault:
    """A tela com os processos de verdade do `metreo` e o `secret-tool` falso."""

    def __init__(self, root, monkeypatch, *, tool: bool = True, **answer) -> None:
        directory = root / "vault"
        directory.mkdir()
        self.tool = SecretTool(directory)
        if tool:
            self.tool.setup(**answer)
        environ = {"PATH": str(directory), "HOME": str(root)}
        self.collections = Collections(self.spawn, environ)
        self.app = app_module.MetreoApp(self.collections)
        # Só os processos de chave são de verdade: nenhuma coleta roda.
        monkeypatch.setattr(self.collections, "start_all", lambda: None)
        monkeypatch.setattr(self.collections, "start_health", lambda: None)
        self.children: list[subprocess.Popen] = []

    def spawn(self, argv, **kwargs) -> subprocess.Popen:
        self.children.append(subprocess.Popen(argv, **kwargs))
        return self.children[-1]


def test_saving_uses_the_attributes_and_label_of_key_set(tmp_path, monkeypatch) -> None:
    """CA13: integração com `metreo opencode-go key set`."""
    vault = Vault(tmp_path, monkeypatch, stdout=b"")

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET, "enter")
        await paste(pilot, SENTINEL)
        await pilot.press("enter")
        await until(vault, pilot, lambda: message(vault.app).startswith("✓"))
        assert message(vault.app) == "✓ chave gravada no cofre de segredos"

    scenario(vault, steps)

    store = [call["argv"] for call in vault.tool.calls() if call["argv"][0] == "store"]
    assert store == [["store", f"--label={LABEL}", *ATTRIBUTES]]
    assert SENTINEL in vault.tool.entries("stdin")


def test_without_a_vault_the_screen_points_to_the_variable(tmp_path, monkeypatch) -> None:
    """CA15: sem `secret-tool`, gravar e remover indicam a variável."""
    vault = Vault(tmp_path, monkeypatch, tool=False)
    expected = f"! cofre de segredos indisponível; sem cofre, use {ENV_VAR}"

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET, "enter", "x", "enter")
        await until(vault, pilot, lambda: message(vault.app).startswith("!"))
        assert message(vault.app) == expected
        await pilot.press("down", "enter", "s")
        await until(vault, pilot, lambda: vault.collections.key_action != "clear")
        assert message(vault.app) == expected

    scenario(vault, steps)


@pytest.mark.parametrize(
    ("keys", "action", "line"),
    [
        (
            (*UP_TO_SET, "enter", "x", "enter"),
            "set",
            "não foi possível gravar no cofre de segredos",
        ),
        (
            (*UP_TO_CLEAR, "enter", "s"),
            "clear",
            "não foi possível remover a chave do cofre de segredos",
        ),
    ],
)
def test_a_refusal_of_the_vault_is_shown(keys, action, line) -> None:
    """CA15."""
    world = SettingsWorld()

    async def steps(pilot) -> None:
        await open_settings(pilot, *keys)
        (child,) = [child for child in world.keys() if child.argv[-1] != "status"]
        assert child.argv[-1] == action
        child.end(1, err=f"opencode-go: {line}\n")
        await world.advance(pilot, 0.2)
        assert message(world.app) == f"! {line}"

    scenario(world, steps)


def test_escape_kills_a_slow_secret_tool(tmp_path, monkeypatch) -> None:
    """CA16: integração do cancelamento, sem `secret-tool` órfão."""
    vault = Vault(tmp_path, monkeypatch, sleep=30)

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_CLEAR, "enter", "s")
        await until(
            vault,
            pilot,
            lambda: any(call["argv"][0] == "clear" for call in vault.tool.calls()),
        )
        (call,) = [call for call in vault.tool.calls() if call["argv"][0] == "clear"]
        await pilot.press("escape")
        await until(vault, pilot, lambda: vault.collections.key_action == "status")
        assert process_gone(call["pid"])
        assert message(vault.app) == "! operação cancelada; confira a situação da chave"
        vault.collections.cancel_key()

    scenario(vault, steps)

    vault.collections.wait()
    assert all(child.poll() is not None for child in vault.children)


def test_the_key_never_reaches_a_clipboard_and_the_field_is_emptied(monkeypatch) -> None:
    """CA19."""
    world = SettingsWorld()
    copied = []
    monkeypatch.setattr(world.app, "copy_to_clipboard", copied.append)

    async def steps(pilot) -> None:
        await open_settings(pilot, *UP_TO_SET, "enter")
        key = field(world.app, "key")
        await paste(pilot, SENTINEL)
        await pilot.press("ctrl+shift+a")
        assert key.selected_text == SENTINEL
        await pilot.press("ctrl+x", "super+c")
        key.action_copy()
        key.action_cut()
        assert copied == [] and world.app.clipboard == ""
        assert key.value == SENTINEL
        await pilot.press("escape")
        assert key.value == ""  # cancelar

        await pilot.press("enter")
        await paste(pilot, SENTINEL)
        await pilot.press("enter")
        assert key.value == ""  # gravar
        world.keys("set")[0].end(out="opencode-go: ok\n")
        await world.advance(pilot, 0.2)

        await pilot.press("enter")
        await paste(pilot, SENTINEL)
        await paste(pilot, "a b")
        assert key.value == ""  # falha na validação

        await paste(pilot, SENTINEL)
        await pilot.press("ctrl+c")
        assert key.value == ""  # sair

    scenario(world, steps)


# --- documentação ------------------------------------------------------------------------


def test_footer_and_help_describe_the_settings() -> None:
    """CA20."""
    assert "c configurar" in app_module.KEYS_HINT
    words = " ".join(app_module.HELP_TEXT.split())
    for piece in (
        "c abre e fecha as configurações",
        *ACTIONS[:3],
        "Remover a chave do OpenCode Go",
        "O limiar vale na próxima coleta, que o painel inicia a cada 60 s",
        f"{ENV_VAR}, se definida, prevalece sobre o cofre",
        "até 120 s para ser testada",
    ):
        assert " ".join(piece.split()) in words, piece


def test_debug_variables_are_removed_before_the_app_is_built(monkeypatch) -> None:
    """CA18: sem as variáveis de depuração do Textual."""
    from metreo.interfaces.tui import __main__ as entry

    seen = {}

    class Stream(io.StringIO):
        def isatty(self) -> bool:
            return True

    def build(collections):
        seen.update(os.environ)
        raise RuntimeError

    for name in ("TEXTUAL", "TEXTUAL_DEBUG", "TEXTUAL_LOG"):
        monkeypatch.setenv(name, "1")
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, Stream())
    monkeypatch.setattr(app_module, "MetreoApp", build)

    assert entry.main() == 1
    assert seen and not {"TEXTUAL", "TEXTUAL_DEBUG", "TEXTUAL_LOG"} & set(seen)

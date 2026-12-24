"""App da TUI (issue #11) com processo e relógios falsos: ciclos, teclas, layout e erros."""

import asyncio
import re
import subprocess
import sys
from dataclasses import replace
from datetime import timedelta

import pytest
from textual.containers import VerticalScroll
from textual.content import Content
from textual.geometry import Region
from textual.widgets import Static

from metreo.core.provider_health import HealthState, Provider, Scope
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    Completeness,
    Harness,
    Precision,
)
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.interfaces.cli import antigravity, codex, opencode_go
from metreo.interfaces.tui import __main__ as entry
from metreo.interfaces.tui import app as app_module
from metreo.interfaces.tui.cards import format_when
from metreo.interfaces.tui.collection import COMMANDS, Collections
from metreo.storage import files
from metreo.storage.snapshots import save_snapshot
from test_status_cli import ACCOUNT, health, incident, metric, snapshot, store_health

PROCESSES = [*COMMANDS.values(), "health"]


class Child:
    def __init__(self, argv, **kwargs) -> None:
        self.argv, self.kwargs = argv, kwargs
        self.command = argv[-2]
        self.code = None
        self.terminated = 0

    def poll(self):
        return self.code

    def terminate(self) -> None:
        self.terminated += 1


class World:
    """Processos, relógio monotônico e relógio de parede sob controle do teste."""

    def __init__(self, environ=None) -> None:
        self.children: list[Child] = []
        self.seconds = 1000.0
        # Relógio de parede parado, para os textos não mudarem sozinhos.
        self.now = app_module._utcnow()
        self.collections = Collections(self.spawn, environ or {}, lambda: self.seconds)
        self.app = app_module.MetreoApp(self.collections, lambda: self.now, lambda: self.seconds)

    def spawn(self, argv, **kwargs) -> Child:
        child = Child(argv, **kwargs)
        self.children.append(child)
        return child

    def spawned(self) -> list[str]:
        return [child.command for child in self.children]

    def finish(self, *commands: str, code: int = 0) -> None:
        for child in self.children:
            if child.command in commands:
                child.code = code

    async def advance(self, pilot, seconds: float) -> None:
        self.seconds += seconds
        self.app.tick()
        await pilot.pause()


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return files.state_dir()


def store(state, harness, *metrics, attempt=None) -> None:
    now = app_module._utcnow()
    directory = state / harness.value
    files.ensure_private_dir(directory)
    metrics = metrics or (metric(harness, account=ACCOUNT, now=now),)
    save_snapshot(directory / "snapshot.json", snapshot(harness, *metrics, now=attempt or now))


def screen_text(widget) -> str:
    """Texto desenhado do widget, sem a borda."""
    width, height = widget.outer_size
    strips = widget.render_lines(Region(0, 0, width, height))
    return "\n".join(strip.text.strip("│┃╭╮╰╯┏┓┗┛─━ ") for strip in strips)


def card(app, harness) -> Static:
    return app.query_one(f"#{harness.value}", Static)


def footer(app) -> str:
    return screen_text(app.query_one("#footer", Static))


def scenario(world, steps, size=(120, 40)) -> None:
    async def run() -> None:
        async with world.app.run_test(size=size) as pilot:
            await pilot.pause()
            await steps(pilot)

    asyncio.run(run())


def test_cycles_start_at_open_and_every_60_seconds() -> None:
    """CA8: coleta em paralelo ao abrir e a cada 60 s, sem `--force` e sem Claude Code."""
    world = World()

    async def steps(pilot) -> None:
        assert world.spawned() == ["codex", "antigravity", "opencode-go", "health"]
        first = world.children[0]
        assert first.argv == [sys.executable, "-I", "-m", "metreo", "codex", "collect"]
        assert first.kwargs["stdout"] == first.kwargs["stderr"] == subprocess.DEVNULL
        assert first.kwargs["stdin"] == subprocess.DEVNULL
        world.finish(*COMMANDS.values(), code=1)
        await world.advance(pilot, 59.9)
        assert len(world.children) == 4
        await world.advance(pilot, 0.1)
        assert world.spawned()[4:] == ["codex", "antigravity", "opencode-go"]

    scenario(world, steps)


def test_running_collection_is_not_duplicated() -> None:
    """CA9: nem no ciclo seguinte nem com `r`."""
    world = World()

    async def steps(pilot) -> None:
        world.finish("antigravity", "opencode-go")
        await world.advance(pilot, 1)
        await pilot.press("r")
        assert world.spawned()[4:] == ["antigravity", "opencode-go"]
        world.finish("antigravity", "opencode-go")
        await world.advance(pilot, 59)
        assert world.spawned()[6:] == ["antigravity", "opencode-go"]

    scenario(world, steps)


def test_state_is_reread_on_finish_and_every_15_seconds(state, monkeypatch) -> None:
    """CA10: releitura, e nenhum redesenho antes disso."""
    world = World()
    drawn = []
    original = app_module.card_text
    monkeypatch.setattr(
        app_module, "card_text", lambda *a, **k: drawn.append(a[0]) or original(*a, **k)
    )

    async def steps(pilot) -> None:
        claude = card(world.app, Harness.CLAUDE_CODE)
        store(state, Harness.CLAUDE_CODE)
        drawn.clear()
        await world.advance(pilot, 14.9)
        assert drawn == []
        assert "nunca foi coletado" in screen_text(claude)
        await world.advance(pilot, 0.1)
        assert "42%" in screen_text(claude)

        codex = card(world.app, Harness.CODEX_CLI)
        assert "coletando…" in screen_text(codex)
        store(state, Harness.CODEX_CLI)
        world.finish("codex")
        await world.advance(pilot, 0.2)
        assert "42%" in screen_text(codex)
        assert "coletando…" not in screen_text(codex)

    scenario(world, steps)


def test_refresh_reports_harnesses_without_a_new_attempt(state) -> None:
    """CA12: `r` sem `--force`, sem reiniciar os 60 s, com aviso até o próximo ciclo."""
    before = app_module._utcnow() - timedelta(seconds=5)
    for harness in COMMANDS:
        store(state, harness, attempt=before)
    world = World()

    async def steps(pilot) -> None:
        world.finish(*PROCESSES)
        await world.advance(pilot, 30)
        await pilot.press("r")
        assert len(world.children) == 8
        assert "--force" not in [word for child in world.children for word in child.argv]
        store(state, Harness.CODEX_CLI)
        world.finish(*COMMANDS.values())
        await world.advance(pilot, 1)
        notice = " ".join(footer(world.app).split())
        assert (
            "sem nova coleta: Antigravity, OpenCode Go "
            "(coleta recente, em andamento em outro processo ou estado inacessível)"
        ) in notice
        await world.advance(pilot, 29)
        assert len(world.children) == 11
        assert "sem nova coleta" not in footer(world.app)

    scenario(world, steps)


def test_number_keys_focus_and_scroll_to_cards() -> None:
    """CA13: foco por borda e símbolo, rolagem por teclado e rodapé."""
    world = World()

    async def steps(pilot) -> None:
        app = world.app
        scroll = app.query_one("#scroll", VerticalScroll)
        assert footer(app).strip() == "r atualizar · 1-4 focar · a alertas · ? ajuda · q sair"
        for number, harness in enumerate(Harness, start=1):
            await pilot.press(str(number))
            await pilot.pause()
            focused = card(app, harness)
            assert focused.border_title.startswith(f"▶ {number} ")
            assert focused.styles.border_top[0] == "heavy"
            assert len(app.query(".-focused")) == 1
            assert scroll.region.overlaps(focused.region)
        assert scroll.scroll_y > 0
        await pilot.press("1")
        await pilot.pause()
        # O primeiro cartão fica no topo, logo abaixo do bloco de alertas.
        assert card(app, Harness.CLAUDE_CODE).region.y == scroll.region.y
        for key in ("down", "pagedown"):
            before = scroll.scroll_target_y
            await pilot.press(key)
            await pilot.pause(0.3)
            assert scroll.scroll_target_y > before
        for key in ("up", "pageup"):
            before = scroll.scroll_target_y
            await pilot.press(key)
            await pilot.pause(0.3)
            assert scroll.scroll_target_y < before

    scenario(world, steps, size=(60, 12))


def test_help_screen_lists_keys_and_limits_and_returns_to_the_focused_card() -> None:
    """Issue #12, CA3 e CA5: abre e fecha por teclado, rola em 80x24 e mantém o foco."""
    world = World()

    async def steps(pilot) -> None:
        app = world.app
        await pilot.press("3")
        for closing in ("escape", "question_mark"):
            await pilot.press("question_mark")
            await pilot.pause()
            scroll = app.screen.query_one("#help", VerticalScroll)
            text = str(scroll.query_one(Static).render())
            for key in ("r ", "1 a 4", "setas", "PgUp, PgDn", "?", "Esc", "q ou Ctrl+C"):
                assert f"\n  {key}" in text, key
            for expected in (
                "statusline do Claude Code (coleta passiva)",
                "O `r` não coleta o Claude Code",
                "app-server do Codex CLI",
                "comando /usage do agy",
                "API do OpenCode Go",
                f"fica `antigo` depois de {180} s",
                # Issue #15, CA21.
                "Ritmo sustentável (ICS)",
                "┃ na barra marca o saldo ideal",
                "▲ folga",
                "= equilíbrio",
                "▼ contenção",
                "O ICS não garante consumo futuro",
                "renovação não é franquia adicional",
                "a cada 180 s e no `r`",
                "Intervalo mínimo entre consultas: 120 s",
            ):
                assert expected in text
            assert scroll.has_focus
            await pilot.press("pagedown")
            await pilot.pause(0.3)
            assert scroll.scroll_y > 0
            # Com a ajuda aberta, o ciclo, `r` e os números não quebram nem mudam o foco.
            await pilot.press("r", "1")
            await world.advance(pilot, 60)
            await pilot.press(closing)
            await pilot.pause()
            assert len(app.screen_stack) == 1
            assert card(app, Harness.ANTIGRAVITY).has_class("-focused")

    scenario(world, steps, size=(80, 24))
    for module in (codex, antigravity, opencode_go):
        assert module.INTERVAL.total_seconds() == 30
        assert module.INTERVAL_AFTER_FAILURE.total_seconds() == 120
    assert {policy.max_age.total_seconds() for policy in DEFAULT_POLICIES.values()} == {180}


def test_quit_from_the_help_screen_shows_the_closing_notice() -> None:
    """Issue #12, CA5: `q` também sai pela ajuda."""
    world = World()

    async def steps(pilot) -> None:
        await pilot.press("question_mark", "q")
        await pilot.pause()
        assert footer(world.app).strip() == "encerrando coletas…"
        world.finish(*PROCESSES)
        await world.advance(pilot, 0.2)
        assert world.app.return_code == 0

    scenario(world, steps)


def test_colors_are_only_ansi_and_cover_only_the_symbol(state) -> None:
    """Issue #12, CA4, e issue #51, CA1 e CA3: a cor reforça o símbolo."""
    store(state, Harness.CODEX_CLI)
    world = World()

    async def steps(pilot) -> None:
        content = card(world.app, Harness.CODEX_CLI).render()
        colored = {
            content.plain[span.start : span.end]: span.style
            for span in content.spans
            if span.style != "bold"
        }
        ideal = next(text for text in colored if text in {"▲", "=", "▼"})
        assert colored.pop(ideal) in {"ansi_green", "ansi_yellow"}
        assert colored == {"●": "ansi_green"}

    scenario(world, steps)


def colored_spans(content) -> list[tuple[str, str]]:
    return [
        (content.plain[span.start : span.end], span.style)
        for span in content.spans
        if span.style != "bold"
    ]


def test_symbols_inside_incident_titles_get_no_color(state) -> None:
    """Issue #55, CA1, e issue #51, CA2: só o `◆` colore, nunca o título."""
    store(state, Harness.CODEX_CLI)
    world = World()
    titles = ("API down! Investigating", "Falha? Investigando")
    incidents = [incident(str(number), title, now=world.now) for number, title in enumerate(titles)]
    store_health(state, health(HealthState.DEGRADED, *incidents, now=world.now))

    async def steps(pilot) -> None:
        content = card(world.app, Harness.CODEX_CLI).render()
        assert "ansi_red" not in [style for _, style in colored_spans(content)]
        for title in titles:
            line = f"◆ incidente: {title}"
            start = content.plain.index(line)
            assert [
                (content.plain[span.start : span.end], span.style)
                for span in content.spans
                if span.style != "bold" and span.start < start + len(line) and span.end > start
            ] == [("◆", "ansi_yellow")]

    scenario(world, steps)


@pytest.mark.parametrize("prefix", ["", "  ", "97% · ", "  renova · "])
def test_symbols_are_colored_where_the_card_puts_them(prefix) -> None:
    """Issue #55, CA2, e issue #51, CA1 e CA3: só o símbolo, no tom dele, sem mudar o texto."""
    tones = {"ansi_green": "●▲=", "ansi_yellow": "◌○◷≈◐□?▼◇◒◑◆≡", "ansi_red": "✗■!✖", None: "✓¿"}
    for color, symbols in tones.items():
        for symbol in symbols:
            text = f"título\n{prefix}{symbol} marca · fim"
            content = app_module._toned(Content(text))
            assert content.plain == text
            assert colored_spans(content) == ([] if color is None else [(symbol, color)])


def check_layout(world, width: int) -> None:
    app = world.app

    def when(moment) -> str:
        return format_when(moment, world.now)

    cards = [card(app, harness) for harness in Harness]
    columns = 2 if width >= 104 else 1
    assert len({widget.region.x for widget in cards}) == columns
    codex = screen_text(cards[1])
    # A barra longa só entra quando o cartão tem 64 colunas úteis ou mais.
    cells = 20 if (width - 1) // columns - 4 >= 64 else 10
    assert sum(codex.count(char) for char in "█░") == cells
    flat = " ".join(codex.split())
    # No destaque e na linha da janela: um corte num deles não pode ficar escondido pelo outro.
    for expected in ("<1%", when(world.reset), "bloqueado", "antigo"):
        assert flat.count(expected) == 2, (width, expected, codex)
    assert len(re.findall(r"\b2h1\dm", flat)) == 2, (width, codex)
    assert flat.count("faltam 2h1") == 1, (width, codex)
    # Janela com todas as marcas e cartão em falha: nada partido no meio.
    failed = screen_text(cards[3])
    for expected in (
        when(world.success),
        when(world.now),
        "motivo: tempo esgotado",
        "✗ falha",
        "× indisponível",
        "□ bloqueio desconhecido",
        "◷ antigo",
        "≈ estimado",
        "? completude desconhecida",
    ):
        assert expected in failed, (width, expected, failed)
    renewed = screen_text(cards[2])
    expected = f"renovação já passou ({when(world.renewed)})"
    assert " ".join(renewed.split()).count(expected) == 2, (width, renewed)


def check_new_texts(world, width: int) -> None:
    """Issue #15, CA20: ICS e bloco do provedor inteiros, mesmo quebrando em mais linhas."""
    texts = [screen_text(card(world.app, harness)) for harness in Harness]
    # Sem espaços: o título e o link longos podem quebrar em qualquer ponto.
    flat = ["".join(text.split()) for text in texts]
    for index, symbol in enumerate(("▲", "=", "▼")):
        expected = f"{symbol}{world.conditions[index]}"
        assert expected in flat[0], (width, expected, texts[0])
    assert "ICSindisponível" in flat[2], (width, texts[2])
    for expected in (
        "◒provedorOpenAI:degradado",
        "páginaoficial:https://status.openai.com",
        "◆incidente:" + "Falha-muito-longa-" * 8,
        "afontenãodizseafetaesteharness",
        "≡coincidênciatemporal",
        "nãoindicacausa",
    ):
        assert expected.replace(" ", "") in flat[1].replace("·", ""), (width, expected, texts[1])
    assert "◑provedorAnthropic:interrupçãoparcial" in flat[0], (width, texts[0])
    assert "semfontepúblicaoficial" in flat[2], (width, texts[2])
    assert "nuncaconsultado;rode`metreohealthcollect`" in flat[3], (width, texts[3])


@pytest.mark.parametrize("width", [40, 48, 49, 80, 103, 104])
def test_new_texts_are_not_cut(state, width) -> None:
    now = app_module._utcnow()
    five = timedelta(hours=2, minutes=30)
    store(
        state,
        Harness.CLAUDE_CODE,
        *(
            metric(
                Harness.CLAUDE_CODE,
                value,
                now=now,
                resets_in=five,
                account=ACCOUNT,
                group=group,
            )
            for value, group in ((75.0, "a"), (50.0, "b"), (20.0, "c"))
        ),
    )
    store(state, Harness.CODEX_CLI, metric(now=now, blocking=Blocking.BLOCKED, account=ACCOUNT))
    renewed = metric(Harness.ANTIGRAVITY, now=now, resets_in=timedelta(minutes=-5))
    store(state, Harness.ANTIGRAVITY, renewed)
    title = "Falha-muito-longa-" * 8
    items = incident(title=title, scope=Scope.PROVIDER, now=now)
    store_health(state, health(HealthState.DEGRADED, items, now=now))
    store_health(state, health(HealthState.PARTIAL_OUTAGE, provider=Provider.ANTHROPIC, now=now))
    world = World()
    world.now = now
    world.conditions = ["folga+25,0pp", "equilíbrio0,0pp", "contenção-30,0pp"]

    async def steps(pilot) -> None:
        check_new_texts(world, width)

    scenario(world, steps, size=(width, 100))


def test_health_query_has_its_own_timer_and_never_blocks_the_panel(state) -> None:
    """Issue #15, CA18."""
    store(state, Harness.CODEX_CLI)
    world = World()

    def queries() -> int:
        return world.spawned().count("health")

    async def steps(pilot) -> None:
        first = world.children[-1]
        assert first.argv == [sys.executable, "-I", "-m", "metreo", "health", "collect"]
        world.finish(*COMMANDS.values())
        await world.advance(pilot, 100)
        await pilot.press("r")
        assert queries() == 1  # ainda roda: nem o `r` a duplica
        assert world.collections.running == frozenset(COMMANDS)
        codex = card(world.app, Harness.CODEX_CLI)
        store_health(state, health(HealthState.DEGRADED, now=world.now))
        assert "provedor OpenAI: desconhecido" in screen_text(codex)
        world.finish("health", code=1)
        await world.advance(pilot, 0.2)
        assert "provedor OpenAI: degradado" in screen_text(codex)
        assert "42%" in screen_text(codex)
        assert "sem nova coleta" not in footer(world.app)
        world.finish(*COMMANDS.values())
        await pilot.press("r")
        assert queries() == 2
        world.finish(*PROCESSES)
        await world.advance(pilot, 79.7)  # 180 s desde a abertura: o `r` não reiniciou
        assert queries() == 2
        await world.advance(pilot, 0.1)
        assert queries() == 3
        store_health(state, health(HealthState.MAJOR_OUTAGE, now=world.now))
        await world.advance(pilot, 15)
        assert "provedor OpenAI: interrupção geral" in screen_text(codex)
        assert world.app.is_running

    scenario(world, steps)


def test_health_query_that_cannot_start_keeps_the_panel_open() -> None:
    """Issue #15, CA18."""
    world = World()
    spawn = world.spawn

    def failing(argv, **kwargs):
        if argv[-2] == "health":
            raise OSError
        return spawn(argv, **kwargs)

    world.collections._spawn = failing

    async def steps(pilot) -> None:
        await world.advance(pilot, 180)
        assert world.app.is_running
        assert not world.app.failed

    scenario(world, steps)


def test_layout_follows_the_width_without_cutting(state) -> None:
    """CA14 (e CA5 da #12): 1 ou 2 colunas e nada cortado, também ao redimensionar."""
    now = app_module._utcnow()
    tight = metric(
        value=0.5, now=now, age=timedelta(minutes=10), blocking=Blocking.BLOCKED, account=ACCOUNT
    )
    renewed = metric(Harness.ANTIGRAVITY, now=now, resets_in=timedelta(minutes=-5))
    store(state, Harness.CODEX_CLI, tight)
    store(state, Harness.ANTIGRAVITY, renewed)
    harness = Harness.OPENCODE_GO
    window = metric(
        harness,
        now=now,
        age=timedelta(minutes=10),
        account=ACCOUNT,
        availability=Availability.UNAVAILABLE,
        precision=Precision.ESTIMATED,
        blocking=Blocking.UNKNOWN,
    )
    success = now - timedelta(days=1)
    directory = state / harness.value
    files.ensure_private_dir(directory)
    save_snapshot(
        directory / "snapshot.json",
        replace(
            snapshot(
                harness,
                replace(window, completeness=Completeness.UNKNOWN),
                state=CollectorStatus.FAILED,
                now=now,
            ),
            last_success_at=success,
        ),
    )
    world = World()
    world.now = now
    world.success = success
    world.reset = tight.identity.resets_at
    world.renewed = renewed.identity.resets_at

    async def steps(pilot) -> None:
        for width in (104, 103, 80, 49, 48, 40, 104):
            await pilot.resize_terminal(width, 60)
            await pilot.pause()
            check_layout(world, width)

    scenario(world, steps, size=(104, 60))


def test_quit_waits_for_the_collections_up_to_6_seconds() -> None:
    """CA15: um `SIGTERM` por coleta, aviso na tela e espera limitada, sem `SIGKILL`."""
    world = World()

    async def steps(pilot) -> None:
        await pilot.press("q")
        await pilot.pause()
        assert footer(world.app).strip() == "encerrando coletas…"
        await pilot.press("q", "r")
        await world.advance(pilot, 5.9)
        assert world.app.is_running
        assert world.app.return_code is None
        # `Child` não tem `kill`: um `SIGKILL` no fim do prazo quebraria o teste.
        await world.advance(pilot, 0.1)
        assert world.app.return_code == 0

    scenario(world, steps)
    world.collections.wait()
    assert len(world.children) == 4
    assert [child.terminated for child in world.children] == [1, 1, 1, 1]


def test_quit_ends_as_soon_as_the_collections_finish() -> None:
    """CA15: sem esperar o prazo quando não resta coleta."""
    world = World()

    async def steps(pilot) -> None:
        await pilot.press("q")
        assert world.app.return_code is None
        world.finish(*PROCESSES, code=143)
        await world.advance(pilot, 0.2)
        assert world.app.return_code == 0

    scenario(world, steps)


def test_interrupt_before_the_app_opens_exits_quietly(monkeypatch, capsys) -> None:
    """CA15: `Ctrl+C` enquanto o Textual ainda carrega sai com 0 e sem traceback."""

    def interrupt(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(app_module.MetreoApp, "run", interrupt)
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True, raising=False)

    with pytest.raises(SystemExit) as exit_info:
        entry.run()

    assert exit_info.value.code == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("target", ["read_all", "card_text", "start_all"])
def test_unexpected_error_closes_without_details(target, monkeypatch, capsys) -> None:
    """CA18: código 1 e só a mensagem genérica."""

    def explode(*args, **kwargs):
        raise RuntimeError("texto secreto da exceção")

    if target == "start_all":
        monkeypatch.setattr(Collections, target, explode)
    else:
        monkeypatch.setattr(app_module, target, explode)
    original = app_module.MetreoApp.run
    monkeypatch.setattr(app_module.MetreoApp, "run", lambda self: original(self, headless=True))
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True, raising=False)

    assert entry.main() == 1

    captured = capsys.readouterr()
    assert captured.err == "metreo: erro interno do METREO\n"
    assert captured.out == ""


def test_header_shows_the_time_of_the_reading_and_help_explains_the_card(state) -> None:
    """Acima dos cartões, o horário da leitura; na ajuda, como ler o cartão."""
    store(state, Harness.CODEX_CLI)
    world = World()

    async def steps(pilot) -> None:
        header = screen_text(world.app.query_one("#header", Static))
        assert (
            header
            == f"METREO · leitura de {format_when(world.now, world.now)} · coleta a cada 60 s"
        )

    scenario(world, steps)
    for expected in ("◀ gargalo", "▸", "todas as janelas"):
        assert expected in app_module.HELP_TEXT

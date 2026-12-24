"""Texto dos cartões da TUI (issue #11): destaque, janelas e paridade com o `status`."""

from dataclasses import replace
from datetime import timedelta

import pytest

from metreo.core.presentation import FAILURE_TEXTS, STATE_TEXTS, format_local
from metreo.core.provider_health import HARNESS_PROVIDER, HealthState, Provider, Scope
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
    WindowKind,
)
from metreo.interfaces.cli import status
from metreo.interfaces.tui.cards import (
    COINCIDENCE_SYMBOL,
    CONDITION_SYMBOLS,
    HEALTH_SYMBOLS,
    INCIDENT_SYMBOL,
    MARK_SYMBOLS,
    NEVER_COLLECTED_SYMBOL,
    READ_ERROR_SYMBOL,
    STATE_SYMBOLS,
    bar,
    card_text,
    format_when,
)
from metreo.storage.snapshots import ReadError, SnapshotRead
from test_status_cli import (
    NOW,
    PRD_SCENARIOS,
    health,
    healths,
    incident,
    metric,
    reads,
    snapshot,
)

CODEX = Harness.CODEX_CLI
AGY = Harness.ANTIGRAVITY


def card(stored=None, harness=CODEX, *, error=None, width=100, bar_cells=20, health=None):
    read = SnapshotRead(stored, error)
    return card_text(harness, read, NOW, width=width, bar_cells=bar_cells, health=health)


def windows(text) -> list[str]:
    """Linhas das janelas, antes do estado e da procedência."""
    lines = text.body.splitlines()
    return lines[: lines.index("")]


def when(moment) -> str:
    return format_when(moment, NOW)


def test_highlight_shows_the_most_restrictive_window() -> None:
    """CA3: gargalo com %, janela, grupo, renovação e marcas."""
    low = metric(AGY, 12.0, group="gemini", blocking=Blocking.BLOCKED)
    stored = snapshot(AGY, metric(AGY, 80.0, group="claude"), low)
    renewal = when(low.identity.resets_at)
    assert card(stored, AGY).highlight == (
        f"12% · gemini 5h · renova em {renewal} · faltam 2h13m · ■ bloqueado"
    )


@pytest.mark.parametrize(
    ("state", "expected"),
    [(CollectorStatus.OK, "--"), (CollectorStatus.FAILED, "-- · ✗ falha")],
)
def test_highlight_without_candidate_is_dashes(state, expected) -> None:
    """CA3: sem candidata, nunca `0%`."""
    assert card(snapshot(CODEX, state=state)).highlight == expected


def test_lists_every_window_under_its_group() -> None:
    """CA4: todas as janelas, o gargalo marcado e o grupo `default` sem título."""
    five = metric(AGY, 80.0, group="claude")
    week = metric(AGY, 30.0, "7d", group="claude", resets_in=timedelta(days=6, hours=23))
    plain = metric(AGY, 50.0)
    body = card(snapshot(AGY, five, week, plain), AGY).body
    assert body.splitlines() == [
        f"5h  ████████┃██░░░░░░░░░░  50% · {when(plain.identity.resets_at)} · 2h13m",
        "    ▲ folga +5,7 pp · ICS 22,6 %/h · saldo ideal 44,3%",
        "▸ claude",
        f"5h  ████████┃████████░░░░  80% · {when(five.identity.resets_at)} · 2h13m",
        "    ▲ folga +35,7 pp · ICS 36,1 %/h · saldo ideal 44,3%",
        f"7d  ██████░░░░░░░░░░░░░┃░  30% · {when(week.identity.resets_at)} · 6d23h · ◀ gargalo",
        "    ▼ contenção -69,4 pp · ICS 4,3 %/dia · saldo ideal 99,4%",
        "",
        "● ok · fonte: comando /usage do agy",
    ]


def test_percent_column_stays_aligned_without_marker_or_bar() -> None:
    """Com ou sem marcador, e sem barra, o % restante fica na mesma coluna."""
    stale = metric(value=7.0, window="7d", age=timedelta(seconds=181))
    empty = metric(value=None, window="monthly", availability=Availability.UNAVAILABLE)
    rows = [
        line
        for line in windows(card(snapshot(CODEX, metric(value=100.0), stale, empty)))
        if not line.startswith(" ")
    ]
    assert [row.split(" · ")[0] for row in rows] == [
        "5h       ████████┃████████████ 100%",
        "7d       █░░░░░░░░░░░░░░░░░░░    7%",
        f"monthly  {' ' * 21}   --",
    ]


def test_only_a_card_with_several_windows_points_at_the_bottleneck() -> None:
    """O destaque já é a janela quando ela é a única."""
    assert "gargalo" not in card(snapshot(CODEX, metric())).body
    several = card(snapshot(CODEX, metric(value=80.0), metric(value=30.0, window="7d"))).body
    assert [line.startswith("7d") for line in several.splitlines() if "◀ gargalo" in line] == [True]


def test_mark_common_to_every_window_is_shown_once() -> None:
    """A marca de todas as janelas sai da linha delas e fica junto do estado."""
    unknown = Blocking.UNKNOWN
    old = metric(window="7d", blocking=unknown, age=timedelta(seconds=181))
    text = card(snapshot(CODEX, metric(blocking=unknown), old))
    assert text.body.count("□ bloqueio desconhecido") == 1
    assert "todas as janelas · □ bloqueio desconhecido" in text.body.splitlines()
    assert ["◷ antigo" in line for line in windows(text)] == [False, False, True, False]
    # Com uma janela só, a marca continua na linha dela.
    single = card(snapshot(CODEX, metric(blocking=unknown)))
    assert "□ bloqueio desconhecido" in windows(single)[0]
    assert "todas as janelas" not in single.body


def test_year_only_shows_when_it_is_not_the_current_one() -> None:
    assert when(NOW) == NOW.astimezone().strftime("%d/%m %H:%M")
    other = NOW + timedelta(days=400)
    assert when(other) == format_local(other)


@pytest.mark.parametrize(
    ("value", "cells", "filled"),
    [(0, 20, 0), (0.5, 20, 1), (0.5, 10, 1), (99.9, 20, 19), (99.9, 10, 9), (100, 20, 20)],
)
def test_bar_edges(value, cells, filled) -> None:
    """CA5: só `0` fica vazia e só `100` fica cheia."""
    assert bar(value, cells) == "█" * filled + "░" * (cells - filled)


@pytest.mark.parametrize(("value", "text"), [(0.0, "0%"), (0.5, "<1%")])
def test_window_percent_edges(value, text) -> None:
    row = windows(card(snapshot(CODEX, metric(value=value))))[0]
    assert f" {text} · " in row


def test_window_without_value_or_reset() -> None:
    """CA5: sem valor não há barra; sem `resets_at`, nem horário nem contagem."""
    empty = metric(value=None, resets_in=None, availability=Availability.UNAVAILABLE)
    body = card(snapshot(CODEX, empty)).body
    assert body.splitlines()[:2] == [
        f"5h  {' ' * 21}   -- · × indisponível",
        "    ICS indisponível · sem leitura válida",
    ]


def test_estimated_and_already_renewed_window() -> None:
    """CA5: `~` no estimado e aviso, sem contagem negativa, na renovação passada."""
    old = metric(value=40.0, precision=Precision.ESTIMATED, resets_in=timedelta())
    text = card(snapshot(CODEX, old))
    assert text.highlight.startswith("~40% · 5h · renovação já passou (")
    assert f"renovação já passou ({when(NOW)})" in text.body
    assert "faltam" not in text.body


@pytest.mark.parametrize(
    ("state", "kwargs"),
    [
        (CollectorStatus.OK, {"blocking": Blocking.BLOCKED}),
        (CollectorStatus.OK, {"age": timedelta(seconds=181)}),
        (CollectorStatus.OK, {"precision": Precision.ESTIMATED, "value": 0.2}),
        (CollectorStatus.FAILED, {"availability": Availability.UNAVAILABLE}),
        (CollectorStatus.ABSENT, {"availability": Availability.UNAVAILABLE}),
        (CollectorStatus.OK, {"availability": Availability.UNAVAILABLE}),
    ],
)
def test_matches_status_for_the_same_snapshot(state, kwargs) -> None:
    """CA6: %, duração, gargalo e marcas iguais aos do `status`, em texto."""
    inactive = state is not CollectorStatus.OK
    other = Availability.UNAVAILABLE if inactive else Availability.AVAILABLE
    second = metric(value=90.0, window="7d", availability=other)
    stored = snapshot(CODEX, metric(**kwargs), second, state=state)
    compact = status.render_statusline(reads(codex_cli=stored), NOW).split(" | ")[1]
    highlight = card(stored).highlight
    percent, window, countdown, *marks = compact.removeprefix("Codex ").split()
    assert highlight.split(" · ")[:2] == [percent, window]
    assert f"faltam {countdown.strip('()')}" in highlight
    assert highlight.split(" · ")[4:] == [f"{MARK_SYMBOLS[mark]} {mark}" for mark in marks]
    # Janela a janela, as marcas também são as do resumo.
    summary = status.render_summary(reads(codex_cli=stored), NOW)
    first = next(line for line in summary.splitlines() if line.startswith("  5h:"))
    assert all(f"; {mark}" in first and mark in card(stored).body for mark in marks)


@pytest.mark.parametrize(
    ("harness", "command"),
    [(Harness.CLAUDE_CODE, "metreo claude install"), (CODEX, "metreo codex collect")],
)
def test_card_without_snapshot(harness, command) -> None:
    """CA7: nunca coletado, com o comando da primeira leitura."""
    text = card(harness=harness)
    assert text.highlight == "--"
    assert text.body == f"○ nunca foi coletado ou não está instalado\nrode `{command}`"


@pytest.mark.parametrize("error", list(ReadError))
def test_card_with_read_error_matches_status(error) -> None:
    """CA7: o mesmo erro de leitura do `status`."""
    text = card(error=error)
    assert text.highlight == "--"
    message = text.body.removeprefix(f"{READ_ERROR_SYMBOL} ")
    assert f"Codex CLI: {message}" in status.render_summary(reads(codex_cli=error), NOW)


def marks_of(stored) -> list[str]:
    """Marcas da primeira janela, sem a renovação nem o ritmo."""
    details = " · ".join(line.strip() for line in windows(card(stored)))
    symbols = tuple(f"{symbol} " for symbol in MARK_SYMBOLS.values())
    return [piece for piece in details.split(" · ") if piece.startswith(symbols)]


@pytest.mark.parametrize(
    ("window", "state", "expected"),
    [
        (metric(), CollectorStatus.OK, []),
        (
            replace(
                metric(precision=Precision.ESTIMATED, age=timedelta(seconds=181)),
                completeness=Completeness.PARTIAL,
            ),
            CollectorStatus.OK,
            ["◷ antigo", "≈ estimado", "◐ parcial"],
        ),
        (
            replace(metric(blocking=Blocking.UNKNOWN), completeness=Completeness.UNKNOWN),
            CollectorStatus.OK,
            ["□ bloqueio desconhecido", "? completude desconhecida"],
        ),
        (
            metric(value=None, availability=Availability.WAITING, blocking=Blocking.BLOCKED),
            CollectorStatus.WAITING,
            ["■ bloqueado", "◌ aguardando"],
        ),
        (
            metric(availability=Availability.UNAVAILABLE),
            CollectorStatus.FAILED,
            ["✗ falha", "× indisponível"],
        ),
        (
            metric(availability=Availability.UNAVAILABLE),
            CollectorStatus.ABSENT,
            ["∅ ausente", "× indisponível"],
        ),
    ],
)
def test_window_shows_every_attribute_out_of_the_ordinary(window, state, expected) -> None:
    """Issue #12, CA1 e CA4: marcas combinadas, cada uma com símbolo e texto."""
    assert marks_of(snapshot(CODEX, window, state=state)) == expected


@pytest.mark.parametrize(
    ("harness", "source"),
    [
        (Harness.CLAUDE_CODE, "statusline do Claude Code"),
        (CODEX, "app-server do Codex CLI"),
        (AGY, "comando /usage do agy"),
        (Harness.OPENCODE_GO, "API do OpenCode Go"),
    ],
)
def test_card_with_snapshot_names_its_source(harness, source) -> None:
    """Issue #12, CA1: procedência, mesmo sem janela."""
    assert f"fonte: {source}" in card(snapshot(harness), harness).body


@pytest.mark.parametrize("reason", list(FailureReason))
def test_failed_card_details_the_failure_and_keeps_the_windows(reason) -> None:
    """Issue #12, CA2: último sucesso, última tentativa e motivo em português."""
    success = NOW - timedelta(hours=3)
    failed = replace(
        snapshot(
            CODEX, metric(availability=Availability.UNAVAILABLE), state=CollectorStatus.FAILED
        ),
        last_success_at=success,
        failure_reason=reason,
    )
    text = card(failed)
    flat = " ".join(text.body.split())
    assert f"última coleta bem-sucedida: {when(success)}" in flat
    assert f"última tentativa: {when(NOW)}" in flat
    assert f"motivo: {FAILURE_TEXTS[reason]}" in flat
    assert reason.value not in flat
    assert "42%" in windows(text)[0]


def test_failed_card_without_any_success_says_there_is_no_reading() -> None:
    """Issue #12, CA2: sem leitura válida e sem `0%`."""
    text = card(snapshot(CODEX, state=CollectorStatus.FAILED))
    assert "sem leitura válida" in text.body
    assert "última coleta bem-sucedida" not in text.body
    assert "0%" not in text.highlight + text.body


def test_every_harness_state_has_its_own_symbol_and_label() -> None:
    """Issue #12, CA4: os estados continuam distintos sem cor."""
    lines = {}
    for state in CollectorStatus:
        lines[state] = card(snapshot(CODEX, state=state)).body.splitlines()[0]
        assert lines[state].startswith(f"{STATE_SYMBOLS[state]} {STATE_TEXTS[state]} · fonte: ")
    other = [card().body, card(error=ReadError.CORRUPT_STATE).body]
    assert other[0].startswith(f"{NEVER_COLLECTED_SYMBOL} ")
    assert other[1].startswith(f"{READ_ERROR_SYMBOL} ")
    symbols = [*STATE_SYMBOLS.values(), NEVER_COLLECTED_SYMBOL, READ_ERROR_SYMBOL]
    assert len(set(symbols)) == len(symbols)
    assert len(set(MARK_SYMBOLS.values())) == len(MARK_SYMBOLS)


# Issue #15: ICS, marcador e saúde do provedor


@pytest.mark.parametrize(("window", "line"), PRD_SCENARIOS)
def test_card_shows_the_same_index_as_status_with_a_symbol(window, line) -> None:
    """Issue #15, CA2."""
    rate, ideal, condition = line.split("; ")
    symbol = {"folga": "▲", "equilíbrio": "=", "contenção": "▼"}[condition.split()[0]]
    assert f"    {symbol} {condition} · {rate} · {ideal}" in windows(card(snapshot(CODEX, window)))
    assert set(CONDITION_SYMBOLS.values()) == {"▲", "=", "▼"}


def rolling():
    window = metric()
    identity = replace(
        window.identity, window="rolling", window_kind=WindowKind.ROLLING, window_duration=None
    )
    return replace(window, identity=identity)


@pytest.mark.parametrize(
    ("window", "reason"),
    [
        (rolling(), "janela móvel ou desconhecida"),
        (metric(window="monthly"), "duração da janela desconhecida"),
        (metric(availability=Availability.UNAVAILABLE), "sem leitura válida"),
        (metric(resets_in=None), "renovação desconhecida"),
        (metric(resets_in=timedelta(minutes=-1)), "renovação já passou"),
        (metric(age=timedelta(seconds=181)), "leitura antiga"),
        (metric(resets_in=timedelta(hours=6)), "renovação além da duração"),
    ],
)
def test_index_without_calculation_shows_only_the_reason(window, reason) -> None:
    """Issue #15, CA3: nas duas interfaces, sem taxa, saldo ideal nem condição."""
    stored = snapshot(CODEX, window)
    summary = status.render_summary(reads(codex_cli=stored), NOW)
    body = card(stored).body
    assert f"ICS indisponível; {reason}" in summary
    assert f"ICS indisponível · {reason}" in " ".join(body.split())
    for text in (summary, body):
        assert not any(word in text for word in ("%/", "saldo ideal", "folga", "contenção", "┃"))


def test_blocked_window_still_shows_the_index() -> None:
    """Issue #15, CA5."""
    stored = snapshot(CODEX, metric(blocking=Blocking.BLOCKED))
    lines = status.render_summary(reads(codex_cli=stored), NOW).splitlines()
    index = next(i for i, line in enumerate(lines) if line.startswith("  5h:"))
    assert "bloqueado" in lines[index]
    assert lines[index + 1].startswith("    ICS 18,9 %/h")
    body = "\n".join(windows(card(stored)))
    assert "■ bloqueado" in body
    assert "ICS 18,9 %/h" in body


@pytest.mark.parametrize(
    ("remaining", "ideal", "drawn"),
    [
        (75, 50, "█████┃██░░░"),
        (20, 50, "██░░░┃░░░░░"),
        (50, 100, "█████░░░░░┃"),
        (75, None, "███████░░░"),
    ],
)
def test_bar_marks_the_ideal_balance_between_cells(remaining, ideal, drawn) -> None:
    """Issue #15, CA6."""
    assert bar(remaining, 10, ideal) == drawn


@pytest.mark.parametrize("cells", [10, 20])
def test_bar_marker_never_contradicts_the_numbers(cells) -> None:
    """Issue #15, CA7: restante de 0 a 100 contra ideal acima de 0 até 100."""
    values = [step / 2 for step in range(201)] + [0.001, 99.999]
    for remaining in values:
        for ideal in (value for value in values if value > 0):
            text = bar(remaining, cells, ideal)
            marker, filled = text.index("┃"), text.count("█")
            assert len(text) == cells + 1
            if remaining >= ideal:
                assert marker <= filled, (remaining, ideal, text)
            if remaining <= ideal:
                assert marker >= filled, (remaining, ideal, text)


PAGES = {
    Harness.CLAUDE_CODE: ("Anthropic", "https://status.claude.com"),
    CODEX: ("OpenAI", "https://status.openai.com"),
    Harness.OPENCODE_GO: ("OpenCode", "https://status.opencode.ai"),
    AGY: ("Google", None),
}


def provider_block(
    stored=None, harness=CODEX, *, record=None, error=None, read_error=None, width=300
) -> str:
    """O bloco do provedor no cartão, numa linha só."""
    value = read_error or record
    name = HARNESS_PROVIDER[harness].value
    reads_of = healths(**({} if value is None else {name: value}))
    health_read = reads_of[HARNESS_PROVIDER[harness]]
    body = card(stored, harness, error=error, width=width, health=health_read).body
    lines = body.splitlines()
    first = next(i for i, line in enumerate(lines) if line[2:].startswith("provedor "))
    return " ".join(" ".join(lines[first:]).split())


@pytest.mark.parametrize("harness", list(PAGES))
def test_every_harness_shows_its_provider(harness) -> None:
    """Issue #15, CA8: também sem snapshot, em falha, desabilitado ou ilegível."""
    name, _ = PAGES[harness]
    expected = f"provedor {name}: desconhecido"
    cases = [
        {},
        {"error": ReadError.CORRUPT_STATE},
        {"stored": snapshot(harness, state=CollectorStatus.FAILED)},
        {"stored": snapshot(harness, state=CollectorStatus.DISABLED)},
    ]
    for case in cases:
        assert expected in provider_block(harness=harness, **case)
        read = case.get("error") or case.get("stored")
        by_harness = {} if read is None else {harness.value: read}
        summary = status.render_summary(reads(**by_harness), NOW, healths())
        block = summary.split("\n\n")[list(Harness).index(harness)]
        assert block.splitlines()[-1].startswith(f"  {expected}; ")


@pytest.mark.parametrize(
    ("state", "text", "linked"),
    [
        (HealthState.OPERATIONAL, "operacional", False),
        (HealthState.MAINTENANCE, "em manutenção", True),
        (HealthState.DEGRADED, "degradado", True),
        (HealthState.PARTIAL_OUTAGE, "interrupção parcial", True),
        (HealthState.MAJOR_OUTAGE, "interrupção geral", True),
    ],
)
def test_provider_state_and_official_page(state, text, linked) -> None:
    """Issue #15, CA8: a página oficial só fora do `operacional`."""
    for harness in (Harness.CLAUDE_CODE, CODEX, Harness.OPENCODE_GO):
        name, page = PAGES[harness]
        record = health(state, provider=HARNESS_PROVIDER[harness])
        block = provider_block(harness=harness, record=record)
        link = f" · página oficial: {page}" if linked else ""
        assert block == f"{HEALTH_SYMBOLS[state]} provedor {name}: {text}{link}"


@pytest.mark.parametrize(
    ("kwargs", "cause"),
    [
        ({"harness": AGY}, "sem fonte pública oficial"),
        ({}, "nunca consultado; rode `metreo health collect`"),
        (
            {"read_error": ReadError.CORRUPT_STATE},
            "erro de leitura (arquivo corrompido ou de outra versão)",
        ),
        ({"read_error": ReadError.UNREADABLE}, "erro de leitura (sem acesso ao arquivo)"),
        (
            {"record": health(age=timedelta(minutes=15, seconds=1))},
            "última consulta válida há mais de 15 minutos "
            f"({format_local(NOW - timedelta(minutes=15, seconds=1))})",
        ),
        (
            {"record": health(age=timedelta(minutes=-1))},
            f"última consulta válida no futuro ({format_local(NOW + timedelta(minutes=1))})",
        ),
        ({"record": health(HealthState.UNKNOWN)}, "a fonte não informou o estado"),
    ],
)
def test_unknown_provider_always_says_why(kwargs, cause) -> None:
    """Issue #15, CA9."""
    block = provider_block(**kwargs)
    assert block.startswith("¿ provedor ")
    assert block.endswith(f": desconhecido · {cause}")


def test_failed_query_is_reported_with_the_state_still_valid() -> None:
    """Issue #15, CA9: com 15 minutos exatos, vale o estado gravado."""
    failure = FailureReason.NETWORK_ERROR
    record = health(age=timedelta(minutes=15), failure=failure)
    assert provider_block(record=record) == (
        "✓ provedor OpenAI: operacional · última consulta falhou: erro de rede"
    )
    record = health(age=timedelta(hours=1), failure=failure)
    block = provider_block(record=record)
    assert "desconhecido · última consulta válida há mais de 15 minutos" in block
    assert block.endswith("última consulta falhou: erro de rede")


def test_open_incident_shows_title_start_link_and_scope() -> None:
    """Issue #15, CA10."""
    item = incident(title=None, scope=Scope.PROVIDER)
    block = provider_block(record=health(HealthState.DEGRADED, item))
    assert (
        f"{INCIDENT_SYMBOL} incidente: sem título · início {format_local(item.started_at)} · "
        f"a fonte não diz se afeta este harness · {item.link}"
    ) in block
    component = provider_block(record=health(HealthState.DEGRADED, incident()))
    assert "não diz se afeta" not in component
    assert "incidente" not in provider_block(
        record=health(HealthState.DEGRADED, incident(), age=timedelta(minutes=16))
    )


def test_at_most_three_incidents_coinciding_first() -> None:
    """Issue #15, CA10: os que coincidem, mesmo resolvidos, e depois os abertos recentes."""
    signal = NOW - timedelta(hours=2)
    stored = replace(
        snapshot(CODEX, state=CollectorStatus.FAILED),
        last_attempt_at=signal,
    )
    old = incident(
        "old", "coincide resolvido", started=timedelta(hours=3), resolved=timedelta(hours=1)
    )
    gone = incident(
        "gone", "resolvido antes", started=timedelta(hours=9), resolved=timedelta(hours=8)
    )
    open_ones = [
        incident(f"open{n}", f"aberto {n}", started=timedelta(minutes=10 * n)) for n in (4, 3, 2, 1)
    ]
    block = provider_block(stored, record=health(HealthState.DEGRADED, *open_ones, gone, old))

    shown = [piece for piece in block.split(f"{INCIDENT_SYMBOL} ")[1:]]
    assert [piece.split(" · ")[0] for piece in shown] == [
        "incidente: coincide resolvido",
        "incidente: aberto 1",
        "incidente: aberto 2",
    ]
    assert f"resolvido {format_local(NOW - timedelta(hours=1))}" in shown[0]
    assert "e mais 2 incidentes" in block
    assert "resolvido antes" not in block


def test_coincidence_names_the_signal_without_a_cause() -> None:
    """Issue #15, CA14."""
    window = metric(blocking=Blocking.BLOCKED, group="gpt", availability=Availability.UNAVAILABLE)
    stored = snapshot(CODEX, window, state=CollectorStatus.FAILED)
    record = health(
        HealthState.DEGRADED,
        incident("a", "mais antigo", started=timedelta(hours=2)),
        incident("b", "mais recente", started=timedelta(hours=1)),
    )
    block = provider_block(stored, record=record)
    summary = status.render_summary(reads(codex_cli=stored), NOW, healths(openai=record))
    for signal in ("falha na coleta (tempo esgotado)", "bloqueio na janela gpt 5h"):
        pieces = [
            "coincidência temporal",
            signal,
            f"em {format_local(NOW)}",
            "incidente: mais recente e mais 1",
            "não indica causa",
        ]
        assert f"{COINCIDENCE_SYMBOL} {' · '.join(pieces)}" in block
        assert f"  {'; '.join(pieces)}" in summary.splitlines()
    for text in (block, summary):
        assert not any(word in text.lower() for word in ("causou", "causado", "por causa"))


def test_provider_symbols_are_distinct() -> None:
    """Issue #15, CA20: estados, condições, incidente e coincidência sem depender de cor."""
    symbols = [
        *HEALTH_SYMBOLS.values(),
        *CONDITION_SYMBOLS.values(),
        INCIDENT_SYMBOL,
        COINCIDENCE_SYMBOL,
    ]
    assert len(set(symbols)) == len(symbols)
    assert set(HEALTH_SYMBOLS) == set(HealthState)
    assert Provider.GOOGLE is HARNESS_PROVIDER[AGY]

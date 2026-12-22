"""Texto dos cartões da TUI (issue #11): destaque, janelas e paridade com o `status`."""

from dataclasses import replace
from datetime import timedelta

import pytest

from metreo.core.presentation import FAILURE_TEXTS, STATE_TEXTS, format_local
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
)
from metreo.interfaces.cli import status
from metreo.interfaces.tui.cards import (
    MARK_SYMBOLS,
    NEVER_COLLECTED_SYMBOL,
    READ_ERROR_SYMBOL,
    STATE_SYMBOLS,
    bar,
    card_text,
)
from metreo.storage.snapshots import ReadError, SnapshotRead
from test_status_cli import NOW, metric, reads, snapshot

CODEX = Harness.CODEX_CLI
AGY = Harness.ANTIGRAVITY


def card(stored=None, harness=CODEX, *, error=None, width=100, bar_cells=20):
    read = SnapshotRead(stored, error)
    return card_text(harness, read, NOW, width=width, bar_cells=bar_cells)


def windows(text) -> list[str]:
    """Linhas das janelas, depois do estado e da procedência."""
    lines = text.body.splitlines()
    return lines[lines.index("") + 1 :]


def test_highlight_shows_the_most_restrictive_window() -> None:
    """CA3: gargalo com %, janela, grupo, renovação e marcas."""
    low = metric(AGY, 12.0, group="gemini", blocking=Blocking.BLOCKED)
    stored = snapshot(AGY, metric(AGY, 80.0, group="claude"), low)
    renewal = format_local(low.identity.resets_at)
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
        "● ok",
        "fonte: comando /usage do agy",
        "",
        "5h      ██████████░░░░░░░░░░ 50%",
        f"  renova em {format_local(plain.identity.resets_at)} · faltam 2h13m",
        "claude",
        "5h      ████████████████░░░░ 80%",
        f"  renova em {format_local(five.identity.resets_at)} · faltam 2h13m",
        "7d      ██████░░░░░░░░░░░░░░ 30%",
        f"  renova em {format_local(week.identity.resets_at)} · faltam 6d23h · mais restritiva",
    ]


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
    assert row.endswith(f" {text}")


def test_window_without_value_or_reset() -> None:
    """CA5: sem valor não há barra; sem `resets_at`, nem horário nem contagem."""
    empty = metric(value=None, resets_in=None, availability=Availability.UNAVAILABLE)
    body = card(snapshot(CODEX, empty)).body
    assert body.splitlines()[-2:] == ["5h      --", "  × indisponível"]


def test_estimated_and_already_renewed_window() -> None:
    """CA5: `~` no estimado e aviso, sem contagem negativa, na renovação passada."""
    old = metric(value=40.0, precision=Precision.ESTIMATED, resets_in=timedelta())
    text = card(snapshot(CODEX, old))
    assert text.highlight.startswith("~40% · 5h · renovação já passou (")
    assert f"renovação já passou ({format_local(NOW)})" in text.body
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
    """Marcas da primeira janela, sem a renovação nem o "mais restritiva"."""
    details = " · ".join(line.strip() for line in windows(card(stored))[1:])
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
    assert f"última coleta bem-sucedida: {format_local(success)}" in flat
    assert f"última tentativa: {format_local(NOW)}" in flat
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
        assert lines[state] == f"{STATE_SYMBOLS[state]} {STATE_TEXTS[state]}"
    other = [card().body, card(error=ReadError.CORRUPT_STATE).body]
    assert other[0].startswith(f"{NEVER_COLLECTED_SYMBOL} ")
    assert other[1].startswith(f"{READ_ERROR_SYMBOL} ")
    symbols = [*STATE_SYMBOLS.values(), NEVER_COLLECTED_SYMBOL, READ_ERROR_SYMBOL]
    assert len(set(symbols)) == len(symbols)
    assert len(set(MARK_SYMBOLS.values())) == len(MARK_SYMBOLS)

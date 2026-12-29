"""Texto dos cartões da TUI (issue #11): destaque, janelas e paridade com o `status`."""

import re
from dataclasses import replace
from datetime import timedelta

import pytest

from metreo.core.presentation import FAILURE_TEXTS, STATE_TEXTS, format_local
from metreo.core.provider_health import HARNESS_PROVIDER, HealthState, Provider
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
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.intelligence.spending import spending_sentence
from metreo.interfaces.cli import status
from metreo.interfaces.tui.cards import (
    COINCIDENCE_SYMBOL,
    HEALTH_SYMBOLS,
    MARK_SYMBOLS,
    NEVER_COLLECTED_SYMBOL,
    READ_ERROR_SYMBOL,
    STATE_SYMBOLS,
    bar,
    card_text,
    format_when,
)
from metreo.storage.provider_health import HealthRead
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


def phrases(text) -> list[str]:
    """As frases das janelas, já sem a quebra de linha."""
    found: list[str] = []
    after = False
    for line in windows(text):
        if not line.startswith(" "):
            after = True
        elif after:
            found.append(line.strip())
            after = False
        else:
            found[-1] += " " + line.strip()
    return found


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
        f"5h  ██████████░░░░░░░░░░  50% · {when(plain.identity.resets_at)}",
        "    Restam 50% e faltam 2 horas e 13 minutos, então dá para gastar 22,6% por hora",
        "▸ claude",
        f"5h  ████████████████░░░░  80% · {when(five.identity.resets_at)}",
        "    Restam 80% e faltam 2 horas e 13 minutos, então dá para gastar 36,1% por hora",
        f"7d  ██████░░░░░░░░░░░░░░  30% · {when(week.identity.resets_at)} · ◀ gargalo",
        "    Restam 30% e faltam 6 dias e 23 horas, então dá para gastar 4,3% por dia",
        "",
        "● ok · última leitura há menos de 1 minuto · fonte: comando /usage do agy",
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
        "5h       ████████████████████ 100%",
        "7d       █░░░░░░░░░░░░░░░░░░░   7%",
        f"monthly  {' ' * 20}   --",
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
        f"5h  {' ' * 20}   -- · × indisponível",
        "    Ainda não há leitura desta janela",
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
    [(Harness.CLAUDE_CODE, "metreo claude collect"), (CODEX, "metreo codex collect")],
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
        (Harness.CLAUDE_CODE, "statusline e consulta de uso do Claude Code"),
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


# Issue #86: a frase no lugar do ICS, do marcador e dos símbolos de condição

OLD_WORDS = re.compile(r"\b(ICS|pp|folga|contenção|equilíbrio|saldo ideal)\b|[┃▲=▼]")


@pytest.mark.parametrize(("window", "line"), PRD_SCENARIOS)
def test_card_has_no_old_pace_words_marker_or_condition_symbols(window, line) -> None:
    """Issue #86, CA6: o que o `status` chama de ICS e condição não aparece no cartão."""
    stored = snapshot(CODEX, window)
    text = card(stored, health=HealthRead())
    assert not OLD_WORDS.search(f"{text.highlight}\n{text.body}")
    assert phrases(text)[0].startswith("Restam ")
    assert line.split("; ")[0] in status.render_summary(reads(codex_cli=stored), NOW)


def rolling():
    window = metric()
    identity = replace(
        window.identity, window="rolling", window_kind=WindowKind.ROLLING, window_duration=None
    )
    return replace(window, identity=identity)


@pytest.mark.parametrize(("width", "bar_cells"), [(75, 20), (55, 10)])
@pytest.mark.parametrize(
    "window",
    [
        metric(window="7d", value=53.0, resets_in=timedelta(days=3, hours=4)),
        rolling(),
        metric(age=timedelta(minutes=12)),
        metric(resets_in=timedelta(hours=6), blocking=Blocking.BLOCKED),
    ],
)
def test_sentence_comes_whole_below_the_window_line(window, width, bar_cells) -> None:
    """Issue #86, CA7: inteira, abaixo da linha, quebrada entre palavras (80 e 120 colunas)."""
    text = card(snapshot(CODEX, window), width=width, bar_cells=bar_cells)
    expected = spending_sentence(window, DEFAULT_POLICIES[CODEX], NOW)
    assert phrases(text) == [expected]
    lines = windows(text)
    assert all(len(line) <= width for line in lines)
    assert lines[0].startswith(window.identity.window)
    assert "2h13m" not in lines[0]
    if window.identity.resets_at is not None:
        assert when(window.identity.resets_at) in lines[0]


def test_window_line_keeps_the_marks_of_the_window() -> None:
    """Issue #86, CA7: os símbolos das marcas continuam na linha da janela."""
    first = metric(blocking=Blocking.BLOCKED, precision=Precision.ESTIMATED)
    second = metric(value=90.0, window="7d", age=timedelta(seconds=181))
    lines = [
        line for line in windows(card(snapshot(CODEX, first, second))) if not line.startswith(" ")
    ]
    assert "■ bloqueado" in lines[0]
    assert "≈ estimado" in lines[0]
    assert "◀ gargalo" in lines[0]
    assert "◷ antigo" in lines[1]


@pytest.mark.parametrize("harness", list(Harness))
def test_card_always_shows_the_age_of_the_last_reading(harness) -> None:
    """Issue #86, CA15: em todos os harnesses, junto do estado."""
    found = metric(harness)
    stored = replace(snapshot(harness, found), last_success_at=NOW - timedelta(minutes=2))
    assert "● ok · última leitura há 2 minutos" in " ".join(card(stored, harness).body.split())
    for moment in (None, NOW + timedelta(minutes=1)):
        other = card(replace(stored, last_success_at=moment), harness)
        assert "última leitura há" not in other.body


def test_blocked_window_still_shows_the_sentence() -> None:
    """Issue #15, CA5, e issue #86, CA7: o bloqueio não tira a frase; o `status` mantém o ICS."""
    stored = snapshot(CODEX, metric(blocking=Blocking.BLOCKED))
    lines = status.render_summary(reads(codex_cli=stored), NOW).splitlines()
    index = next(i for i, line in enumerate(lines) if line.startswith("  5h:"))
    assert "bloqueado" in lines[index]
    assert lines[index + 1].startswith("    ICS 18,9 %/h")
    text = card(stored)
    assert "■ bloqueado" in windows(text)[0]
    assert phrases(text) == [
        "Restam 42% e faltam 2 horas e 13 minutos, então dá para gastar 18,9% por hora"
    ]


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


def test_incidents_stay_out_of_the_card() -> None:
    """Os incidentes ficam nos alertas: no cartão, só o estado do provedor e a página oficial."""
    items = [incident(str(n), f"aberto {n}", started=timedelta(minutes=10 * n)) for n in (1, 2)]
    block = provider_block(record=health(HealthState.DEGRADED, *items))
    assert block == "◒ provedor OpenAI: degradado · página oficial: https://status.openai.com"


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
    """Issue #15, CA20: estados, incidente e coincidência sem depender de cor."""
    symbols = [
        *HEALTH_SYMBOLS.values(),
        COINCIDENCE_SYMBOL,
    ]
    assert len(set(symbols)) == len(symbols)
    assert set(HEALTH_SYMBOLS) == set(HealthState)
    assert Provider.GOOGLE is HARNESS_PROVIDER[AGY]

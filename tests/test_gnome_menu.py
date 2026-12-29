"""Rótulo, ícone e menu do indicador a partir de uma leitura (issue #67)."""

import re
from datetime import timedelta

import pytest

from gnome_fakes import NOW, reading, texts, walk
from metreo.core.alerts import ActiveAlert, AlertError, AlertKind
from metreo.core.presentation import format_local
from metreo.core.provider_health import Provider, Severity
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    Harness,
)
from metreo.interfaces.gnome import menu
from metreo.interfaces.gnome.state import AlertsReading
from metreo.storage.snapshots import ReadError
from test_status_cli import health, healths, incident, metric, snapshot

CLAUDE = Harness.CLAUDE_CODE
CODEX = Harness.CODEX_CLI


def one(harness, value=12.0, window="5h", state=CollectorStatus.OK, **options):
    options.setdefault("now", NOW)
    found = metric(harness, value, window, **options)
    return snapshot(harness, found, state=state, now=options["now"])


def blocked_without_value(**options):
    return one(
        CODEX,
        None,
        availability=Availability.WAITING,
        blocking=Blocking.BLOCKED,
        **options,
    )


def alert(kind=AlertKind.QUOTA_CRITICAL, **fields):
    fields.setdefault("harness", CODEX)
    return ActiveAlert(kind=kind, current=True, **fields)


# --- rótulo e ícone ----------------------------------------------------------------------


def test_label_shows_the_most_restrictive_window_of_all_harnesses() -> None:
    """CA1."""
    found = reading(claude_code=one(CLAUDE, 80.0, "7d"), codex_cli=one(CODEX, 12.0))
    assert menu.build(found).label == "Codex 12% 5h"

    old = one(CLAUDE, 3.0, "7d", age=timedelta(hours=1))
    assert menu.build(reading(claude_code=old, codex_cli=one(CODEX))).label == "Claude 3% 7d antigo"

    tie = reading(codex_cli=one(CODEX, 12.0), claude_code=one(CLAUDE, 12.0))
    assert menu.build(tie).label == "Claude 12% 5h"

    blocked = reading(codex_cli=blocked_without_value(), claude_code=one(CLAUDE, 1.0))
    assert menu.build(blocked).label == "Codex -- 5h bloqueado"


@pytest.mark.parametrize(
    ("snapshots", "label"),
    [
        ({}, "METREO: sem leitura"),
        (
            {
                "codex_cli": one(
                    CODEX, state=CollectorStatus.OK, value=None, availability=Availability.WAITING
                )
            },
            "METREO: sem leitura",
        ),
        ({"codex_cli": ReadError.CORRUPT_STATE}, "METREO: erro de leitura"),
    ],
)
def test_without_a_label_window_the_panel_says_why(snapshots, label) -> None:
    """CA2."""
    assert menu.build(reading(**snapshots)).label == label


def test_disabled_harness_has_no_window_even_with_metrics() -> None:
    """CA2."""
    disabled = one(CODEX, state=CollectorStatus.DISABLED, availability=Availability.UNAVAILABLE)
    model = menu.build(reading(codex_cli=disabled))
    assert model.label == "METREO: sem leitura"
    assert texts(model)["codex_cli"].startswith("⊘ Codex CLI · desabilitado · ")


@pytest.mark.parametrize(
    ("snapshots", "active", "icon", "description"),
    [
        ({"codex_cli": one(CODEX)}, (), "information", "METREO: normal; Codex 12% 5h"),
        ({"codex_cli": one(CODEX)}, (alert(),), "warning", "METREO: atenção; Codex 12% 5h"),
        (
            {"codex_cli": blocked_without_value()},
            (),
            "warning",
            "METREO: atenção; Codex -- 5h bloqueado",
        ),
        ({}, (), "question", "METREO: sem leitura"),
        ({"codex_cli": ReadError.UNREADABLE}, (), "question", "METREO: erro de leitura"),
        ({}, (alert(),), "warning", "METREO: atenção; METREO: sem leitura"),
    ],
)
def test_icon_and_accessible_description(snapshots, active, icon, description) -> None:
    """CA3."""
    model = menu.build(reading(alerts=AlertsReading(active), **snapshots))
    assert (model.icon, model.description) == (f"dialog-{icon}-symbolic", description)


# --- menu --------------------------------------------------------------------------------


def test_menu_order_and_initial_model() -> None:
    """CA4."""
    initial = menu.build(None)
    assert (initial.label, initial.description) == ("METREO: sem leitura",) * 2
    assert initial.icon == "dialog-question-symbolic"
    top = [item for item in initial.items if item.visible]
    assert [item.text for item in top] == [
        "estado ainda não lido",
        "○ Claude Code · ainda não lido",
        "○ Codex CLI · ainda não lido",
        "○ Antigravity · ainda não lido",
        "○ OpenCode Go · ainda não lido",
        "alertas ainda não lidos",
        "Abrir painel (TUI)",
        "Abrir status na CLI",
        "Sair",
    ]
    for item in top[1:5]:
        assert [sub.text for sub in item.submenu if sub.visible] == ["ainda não lido"]
    assert [item.action for item in top[-3:]] == ["tui", "status", "quit"]

    found = reading(alerts=AlertsReading((alert(),), quota_error=AlertError.KEY_UNAVAILABLE))
    model = menu.build(found, internal_error=True, terminal_error=True)
    keys = [item.key for item in model.items if item.visible]
    assert keys == [
        "read_at",
        *(harness.value for harness in Harness),
        "alerts.error0",
        "alerts.active0",
        "retry",
        "internal_error",
        "terminal_error",
        "tui",
        "status",
        "quit",
    ]
    assert texts(model)["read_at"] == f"estado lido às {NOW.astimezone():%H:%M}"
    assert [item.key for item in walk(model.items)] == [item.key for item in walk(initial.items)]


def test_harness_item_uses_only_its_own_window() -> None:
    """CA5."""
    found = reading(
        claude_code=one(CLAUDE, 80.0, "7d", group="opus"),
        codex_cli=one(CODEX, 12.0),
        health=healths(openai=health(now=NOW)),
    )
    shown = texts(menu.build(found))
    assert menu.build(found).label == "Codex 12% 5h"
    assert shown["claude_code"].startswith("● Claude Code · 80% opus 7d · provedor Anthropic: ")
    assert shown["codex_cli"] == "● Codex CLI · 12% 5h · provedor OpenAI: operacional"
    assert shown["antigravity"].startswith(
        "○ Antigravity · nunca foi coletado ou não está instalado · provedor Google: "
    )


def test_harness_item_of_a_blocked_window_without_value() -> None:
    """CA5: o exemplo da spec."""
    blocked = blocked_without_value(resets_in=-timedelta(minutes=1))
    found = reading(codex_cli=blocked, health=healths(openai=health(now=NOW)))
    assert texts(menu.build(found))["codex_cli"] == (
        "● Codex CLI · -- 5h · bloqueado · antigo · provedor OpenAI: operacional"
    )


def submenu(model, harness=CODEX) -> list[str]:
    return [t for key, t in texts(model).items() if key.startswith(f"{harness.value}.")]


def test_submenu_details_one_item_per_line() -> None:
    """CA6."""
    success = NOW - timedelta(minutes=3)
    failed = snapshot(
        CODEX,
        metric(CODEX, 12.0, availability=Availability.UNAVAILABLE, now=NOW),
        state=CollectorStatus.FAILED,
        now=success,
    )
    found = reading(codex_cli=failed, health=healths(openai=health(now=NOW)))
    resets = format_local(NOW + timedelta(hours=2, minutes=13))
    lines = submenu(menu.build(found))
    assert lines[:2] == [
        "falha na coleta (tempo esgotado)",
        f"renova em {resets} (faltam 2h13m)",
    ]
    assert lines[2] == "5h: Sem leitura válida agora; a última, de há menos de 1 minuto, dizia 12%"
    assert lines[3:] == [
        "provedor OpenAI: operacional",
        f"última leitura válida: {format_local(success)} (há 3m)",
    ]

    # 12% até a renovação, em 2h13m de uma janela de 5h.
    calculated = submenu(menu.build(reading(codex_cli=one(CODEX))))
    phrase = "5h: Restam 12% e faltam 2 horas e 13 minutos, então dá para gastar 5,4% por hora"
    assert phrase in calculated

    renewed = one(CODEX, resets_in=-timedelta(minutes=1))
    assert "renovação já passou" in submenu(menu.build(reading(codex_cli=renewed)))

    ahead = NOW + timedelta(hours=1)
    future = snapshot(CODEX, metric(CODEX, 12.0, now=NOW), now=ahead)
    lines = submenu(menu.build(reading(codex_cli=future)))
    assert lines[-1] == f"última leitura válida: {format_local(ahead)}"
    assert f"renova em {resets} (faltam 2h13m)" in lines

    never = submenu(menu.build(reading()))
    assert never[:2] == [
        "nunca foi coletado ou não está instalado",
        "rode `metreo codex collect`",
    ]
    assert not any("última leitura" in line or "Restam" in line for line in never)


def alert_lines(found) -> list[str]:
    return [t for key, t in texts(menu.build(found)).items() if key.startswith("alerts.")]


def test_alerts_come_in_order_and_at_most_five() -> None:
    """CA7."""
    assert alert_lines(reading()) == ["nenhum alerta ativo"]

    many = tuple(alert(window=f"w{n}") for n in range(5))
    lines = alert_lines(reading(alerts=AlertsReading((*many, alert(AlertKind.BLOCKED)))))
    assert lines == [
        "■ bloqueio · Codex CLI",
        *(f"✖ franquia crítica · Codex CLI · janela w{n}" for n in range(4)),
        "e mais 1; veja na TUI ou em metreo alerts",
    ]
    assert len(alert_lines(reading(alerts=AlertsReading(many)))) == 5


def test_alert_errors_use_the_tui_texts_and_hide_no_active_alert() -> None:
    """CA8."""
    found = AlertsReading(
        quota_error=AlertError.KEY_UNAVAILABLE,
        incident_error=AlertError.CORRUPT_STATE,
        pace_error=ReadError.UNREADABLE,
    )
    assert alert_lines(reading(alerts=found)) == [
        "! alertas de franquia indisponíveis: chave indisponível no cofre de segredos",
        "! alertas de incidente indisponíveis: arquivo corrompido ou de outra versão",
        "! limiar de ritmo indisponível: sem acesso ao estado",
    ]


def test_texts_hide_the_account_and_are_cut_without_underscores() -> None:
    """CA9."""
    account = "acct-0123456789abcdef"
    long = incident("inc_1", ("falha_na_api " * 8).strip(), now=NOW)
    found = reading(
        codex_cli=one(CODEX, account=account, group="meu_grupo"),
        alerts=AlertsReading(
            (
                alert(
                    AlertKind.INCIDENT_OPENED,
                    harness=None,
                    provider=Provider.OPENAI,
                    incident_id="inc_1",
                    severity=Severity.MINOR,
                    incident=long,
                ),
            )
        ),
    )
    model = menu.build(found)
    every = [model.label, model.description, *texts(model).values()]
    assert not any(account in text or "_" in text for text in every)
    line = texts(model)["alerts.active0"]
    assert len(line) == 100 and line.endswith("…")
    assert "meu grupo 5h" in texts(model)["codex_cli"]


# --- janelas (issue #86) -----------------------------------------------------------------


def valued(count, **options):
    found = [metric(CODEX, 53.0, group=f"grupo{n}", now=NOW, **options) for n in range(count)]
    return reading(codex_cli=snapshot(CODEX, *found, now=NOW))


def window_lines(model) -> list[str]:
    prefixes = ("codex_cli.window", "codex_cli.more")
    return [text for key, text in texts(model).items() if key.startswith(prefixes)]


def test_menu_shows_the_same_sentence_as_the_tui() -> None:
    """Issue #86, CA1."""
    found = one(CODEX, 53.0, "7d", resets_in=timedelta(days=3, hours=4))
    assert window_lines(menu.build(reading(codex_cli=found))) == [
        "7d: Restam 53% e faltam 3 dias e 4 horas, então dá para gastar 16,7% por dia"
    ]


@pytest.mark.parametrize(
    ("count", "shown", "more"),
    [(1, 1, None), (8, 8, None), (9, 8, "e mais 1 janela; veja na TUI"), (11, 8, "e mais 3")],
)
def test_submenu_shows_up_to_eight_windows_and_the_excess(count, shown, more) -> None:
    """Issue #86, CA8: sempre 16 itens, 9 deles para janelas, os sem uso ocultos."""
    model = menu.build(valued(count))
    harness = next(item for item in model.items if item.key == CODEX.value)
    assert len(harness.submenu) == 16
    slots = [i for i in harness.submenu if i.key.split(".")[1].startswith(("window", "more"))]
    assert len(slots) == 9
    lines = window_lines(model)
    assert len(lines) == sum(item.visible for item in slots) == shown + (more is not None)
    assert lines[0].startswith("grupo0 5h: Restam 53% e faltam ")
    if more is not None:
        assert lines[-1].startswith(more)


def test_window_without_value_takes_no_item() -> None:
    """Issue #86, CA8."""
    assert window_lines(menu.build(reading(codex_cli=blocked_without_value()))) == []
    assert window_lines(menu.build(reading())) == []


@pytest.mark.parametrize(
    ("group", "start"),
    [("g" * 8, "gggggggg 5h: "), ("g" * 40, "ggg"), ("meu_grupo_muito_longo_mesmo", "meu grupo")],
)
def test_long_line_cuts_the_group_name_and_never_the_sentence(group, start) -> None:
    """Issue #86, CA8."""
    found = one(CODEX, 53.0, group=group)
    sentence = "Restam 53% e faltam 2 horas e 13 minutos, então dá para gastar 23,9% por hora"
    (line,) = window_lines(menu.build(reading(codex_cli=found)))
    assert line.startswith(start)
    assert line.endswith(f"5h: {sentence}")
    assert len(line) <= 100
    assert ("…" in line) is (len(group) > 14)


def test_no_menu_item_uses_the_old_pace_words() -> None:
    """Issue #86, CA6."""
    found = reading(codex_cli=one(CODEX), claude_code=one(CLAUDE, 80.0, "7d"))
    every = " ".join(texts(menu.build(found)).values())
    assert not re.search(r"\b(ICS|pp|folga|contenção|equilíbrio|saldo ideal)\b|[┃▲=▼]", every)

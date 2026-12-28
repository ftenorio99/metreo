"""Título, corpo e chamada da notificação (issue #68)."""

import io
import json
import sys
import types
import unicodedata
from datetime import UTC, datetime

import pytest

from metreo.core.alerts import INCIDENT_KINDS, AlertEvent, AlertKind
from metreo.core.presentation import format_local
from metreo.core.provider_health import Provider, Severity
from metreo.core.snapshot import Harness
from metreo.intelligence.presentation import notification_texts
from metreo.interfaces.notifications import backend

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
SENTINEL = "<b>SENTINELA</b> &\nfim"
TITLES = {
    AlertKind.BLOCKED: "Bloqueio",
    AlertKind.QUOTA_CRITICAL: "Franquia crítica",
    AlertKind.INCIDENT_OPENED: "Incidente aberto",
    AlertKind.INCIDENT_SEVERITY_CHANGED: "Incidente mudou de severidade",
    AlertKind.INCIDENT_RESOLVED: "Incidente resolvido",
    AlertKind.WINDOW_RENEWED: "Janela renovada",
    AlertKind.PACE_DEFICIT: "Déficit de ritmo",
}


def hostile(kind: AlertKind) -> AlertEvent:
    if kind in INCIDENT_KINDS:
        # Idem para o incidente, que no contrato não aceitaria a quebra de linha.
        incident = types.SimpleNamespace(id=SENTINEL, title=SENTINEL, link=SENTINEL)
        return AlertEvent(
            id="a" * 64,
            kind=kind,
            at=NOW,
            provider=Provider.OPENAI,
            incident_id=incident.id,
            severity=Severity.MAJOR,
            incident=incident,
        )
    window = None if kind is AlertKind.BLOCKED else "5h"
    # O contrato do snapshot recusaria esta conta: aqui ela chega de qualquer jeito.
    identity = types.SimpleNamespace(account=SENTINEL, limit_group=SENTINEL, window="5h")
    return AlertEvent(
        id="a" * 64,
        kind=kind,
        at=NOW,
        harness=Harness.CODEX_CLI,
        window=window,
        identity=identity,
    )


@pytest.mark.parametrize("kind", list(AlertKind))
def test_title_and_body_have_only_canonical_texts(kind):
    """CA4: os sete tipos, sem nada do que veio da fonte."""
    title, body = notification_texts(hostile(kind))
    moment = f"em {format_local(NOW)}"
    if kind in INCIDENT_KINDS:
        expected = f"OpenAI · severidade alta · {moment}"
    elif kind is AlertKind.BLOCKED:
        expected = f"Codex CLI · {moment}"
    else:
        expected = f"Codex CLI · janela 5h · {moment}"
    assert (title, body) == (TITLES[kind], expected)
    for text in (title, body):
        assert "SENTINELA" not in text
        assert not set(text) & set("<>&")
        assert not any(unicodedata.category(char).startswith("C") for char in text)


class Variant:
    def __init__(self, signature, value=None):
        self.signature, self.value = signature, value

    def __eq__(self, other):
        return (self.signature, self.value) == (other.signature, other.value)


@pytest.fixture
def bus(monkeypatch):
    """`gi` falso: registra as chamadas D-Bus."""
    calls = []
    connection = types.SimpleNamespace(call_sync=lambda *args: calls.append(args))
    gio = types.SimpleNamespace(
        BusType=types.SimpleNamespace(SESSION="session"),
        DBusCallFlags=types.SimpleNamespace(NONE=0),
        bus_get_sync=lambda *args: connection,
    )
    glib = types.SimpleNamespace(Variant=Variant, VariantType=str)
    repository = types.SimpleNamespace(Gio=gio, GLib=glib)
    gi = types.SimpleNamespace(require_version=lambda *args: None, repository=repository)
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)
    return calls


def test_send_calls_notify_once_per_message(bus, monkeypatch):
    """CA5: METREO, urgência normal, sem ação, `replaces_id` 0 e sem `desktop-entry`."""
    messages = [{"title": "Um", "body": "corpo 1"}, {"title": "Dois", "body": "corpo 2"}]
    stdin = types.SimpleNamespace(buffer=io.BytesIO(json.dumps(messages).encode()))
    monkeypatch.setattr(sys, "stdin", stdin)
    assert backend.main(["send"]) == 0
    assert [call[3] for call in bus] == ["Notify", "Notify"]
    assert bus[0][:3] == (
        "org.freedesktop.Notifications",
        "/org/freedesktop/Notifications",
        "org.freedesktop.Notifications",
    )
    hints = {"urgency": Variant("y", 1)}
    assert [call[4].value for call in bus] == [
        ("METREO", 0, "", "Um", "corpo 1", [], hints, -1),
        ("METREO", 0, "", "Dois", "corpo 2", [], hints, -1),
    ]


def test_check_only_asks_for_the_server(bus):
    """CA5 e CA12."""
    assert backend.main(["check"]) == 0
    assert [call[3] for call in bus] == ["GetServerInformation"]


def test_failures_are_only_an_exit_code(monkeypatch, capsys):
    """CA12 e CA16: sem `gi`, o auxiliar sai com 1 sem escrever nada."""
    monkeypatch.setitem(sys.modules, "gi", None)
    assert backend.main(["check"]) == 1
    assert backend.main(["outra"]) == 2
    assert capsys.readouterr() == ("", "")

"""Conversão e rede das páginas de status (issue #14)."""

import json
import time
from dataclasses import replace
from datetime import timedelta

import pytest

from metreo import __version__
from metreo.collectors import provider_status
from metreo.collectors.provider_status import SOURCES, ProviderStatusFailure, fetch_health
from metreo.core.provider_health import HealthState, Provider, QueryResult, Scope, Severity
from metreo.core.snapshot import FailureReason
from opencode_fakes import (
    FakeServer,
    Handler,
    clear_proxies,
    closed_port,
    json_responder,
)
from provider_fakes import (
    CLAUDE_API,
    CLAUDE_CODE,
    CODEX_CLI,
    NOW,
    NOW_MS,
    StatusServer,
    bodies,
    opencode_incident,
    opencode_status,
    statuspage_incident,
)


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    clear_proxies(monkeypatch)


@pytest.fixture
def server():
    with StatusServer() as running:
        yield running


def statuspage(incidents=(), statuses=(), provider=Provider.ANTHROPIC):
    prefix = f"/{provider.value}"
    all_bodies = bodies()
    summary, listing = all_bodies[f"{prefix}/0"], all_bodies[f"{prefix}/1"]
    for component, status in zip(summary["components"], statuses, strict=False):
        component["status"] = status
    listing["incidents"] = list(incidents)
    source = SOURCES[provider]
    return source.convert((summary, listing), source, NOW)


def opencode(**changes):
    source = SOURCES[Provider.OPENCODE]
    return source.convert((opencode_status(**changes),), source, NOW)


def services(go="operational", inference="operational", console="operational"):
    values = {"go": go, "inference": inference, "console": console}
    return [{"service": name, "status": status} for name, status in values.items()]


def reason_of(call) -> FailureReason:
    with pytest.raises(ProviderStatusFailure) as raised:
        call()
    assert raised.value.__context__ is None
    return raised.value.reason


def test_sources_are_the_official_ones():
    assert SOURCES[Provider.ANTHROPIC].urls == (
        "https://status.claude.com/api/v2/summary.json",
        "https://status.claude.com/api/v2/incidents.json",
    )
    assert SOURCES[Provider.OPENAI].urls == (
        "https://status.openai.com/api/v2/summary.json",
        "https://status.openai.com/api/v2/incidents.json",
    )
    assert SOURCES[Provider.OPENCODE].urls == ("https://status.opencode.ai/api/status",)
    assert [CLAUDE_CODE, CLAUDE_API] == ["yyzkbfz2thpt", "k8w3r06qmzrp"]
    assert SOURCES[Provider.OPENAI].components == (
        "01KMKFAMWKNQ84Z1766MV08ZDE",
        "01KMP3KP5MGE23B80K1EK4S8PV",
    )
    assert SOURCES[Provider.OPENCODE].components == ("go", "inference")
    assert Provider.GOOGLE not in SOURCES


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("operational", "operational"),
        ("degraded_performance", "degraded"),
        ("partial_outage", "partial_outage"),
        ("major_outage", "major_outage"),
        ("under_maintenance", "maintenance"),
        ("novidade", "unknown"),
    ],
)
@pytest.mark.parametrize("provider", [Provider.ANTHROPIC, Provider.OPENAI])
def test_ca2_statuspage_states(provider, status, expected):
    state, _ = statuspage(statuses=(status, "operational"), provider=provider)
    assert state == expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("operational", "operational"),
        ("degraded", "degraded"),
        ("outage", "major_outage"),
        ("under_maintenance", "unknown"),
    ],
)
def test_ca2_opencode_states(status, expected):
    state, _ = opencode(components=services(go=status))
    assert state == expected


def test_ca1_components_outside_the_table_do_not_count():
    state, _ = statuspage(statuses=("operational", "operational", "major_outage"))
    assert state is HealthState.OPERATIONAL
    state, _ = opencode(components=services(console="outage"))
    assert state is HealthState.OPERATIONAL


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"stale": True}, "unknown"),
        ({"updatedAt": NOW_MS - 180_000}, "unknown"),
        ({"updatedAt": NOW_MS - 179_000}, "major_outage"),
    ],
)
def test_ca3_stale_opencode_page_is_unknown(changes, expected):
    state, _ = opencode(components=services(go="outage"), **changes)
    assert state == expected


def test_ca4_incident_fields_keep_the_source_id():
    raw = statuspage_incident(started_at="2026-12-22T09:00:00-03:00")
    (first,) = statuspage([raw])[1]
    assert first == statuspage([raw])[1][0]
    assert first.id == "km1ylh66ddcx"
    assert first.title == "Elevated errors"
    assert first.started_at == NOW
    assert first.updated_at == NOW - timedelta(hours=1)
    assert first.resolved_at is None

    (other,) = opencode(incidents=[opencode_incident()])[1]
    assert other.id == "go-1796134172502"
    assert (other.title, other.updated_at, other.resolved_at) == (None, None, None)
    assert other.started_at == NOW - timedelta(hours=1)


def test_ca4_statuspage_without_started_at_uses_created_at():
    (found,) = statuspage([statuspage_incident()], provider=Provider.OPENAI)[1]
    assert found.started_at == NOW - timedelta(hours=2)


def test_ca4_resolution_time_comes_from_the_source():
    raw = statuspage_incident(status="resolved", resolved_at="2026-12-22T07:30:00-03:00")
    (found,) = statuspage([raw])[1]
    assert found.resolved_at == NOW - timedelta(minutes=90)
    assert found.resolved_at.utcoffset() == timedelta(0)
    assert found.resolved_at != found.updated_at

    (other,) = opencode(incidents=[opencode_incident(resolvedAt=NOW_MS - 1_800_000)])[1]
    assert other.resolved_at == NOW - timedelta(minutes=30)


@pytest.mark.parametrize("impact", ["none", "minor", "major", "critical", "outro"])
def test_ca5_statuspage_severity(impact):
    (found,) = statuspage([statuspage_incident(impact=impact)])[1]
    assert found.severity == (impact if impact != "outro" else "unknown")


@pytest.mark.parametrize(
    ("status", "severity"),
    [("degraded", Severity.MINOR), ("outage", Severity.MAJOR), ("outro", Severity.UNKNOWN)],
)
def test_ca5_opencode_severity(status, severity):
    (found,) = opencode(incidents=[opencode_incident(status=status)])[1]
    assert found.severity is severity


def test_ca6_scope_follows_the_declared_components():
    incidents = [
        statuspage_incident("nosso", impact="critical", components=[{"id": CLAUDE_API}]),
        statuspage_incident("alheio", components=[{"id": CODEX_CLI}]),
        statuspage_incident("vazio", components=[]),
        statuspage_incident("ausente"),
    ]
    state, found = statuspage(incidents)
    assert state is HealthState.OPERATIONAL
    assert {item.id: item.scope for item in found} == {
        "nosso": Scope.COMPONENT,
        "vazio": Scope.PROVIDER,
        "ausente": Scope.PROVIDER,
    }


def test_ca6_opencode_scope():
    without = opencode_incident("sem")
    del without["service"]
    state, found = opencode(
        incidents=[opencode_incident("go"), opencode_incident("payg", service="payg"), without]
    )
    assert state is HealthState.OPERATIONAL
    assert {item.id: item.scope for item in found} == {
        "go": Scope.COMPONENT,
        "sem": Scope.PROVIDER,
    }


@pytest.mark.parametrize("status", ["resolved", "postmortem"])
def test_ca7_resolved_without_time_uses_updated_at(status):
    (found,) = statuspage([statuspage_incident(status=status)])[1]
    assert found.resolved_at == found.updated_at


def test_ca7_source_resolution_time_drops_old_incidents(server):
    day = timedelta(hours=24)
    old = NOW - day - timedelta(seconds=1)
    server.bodies["/anthropic/1"]["incidents"] = [
        statuspage_incident("limite", status="resolved", resolved_at=(NOW - day).isoformat()),
        statuspage_incident("antigo", status="resolved", resolved_at=old.isoformat()),
    ]
    start = NOW_MS - 90_000_000
    server.bodies["/opencode/0"]["incidents"] = [
        opencode_incident("limite", startedAt=start, resolvedAt=NOW_MS - 86_400_000),
        opencode_incident("antigo", startedAt=start, resolvedAt=NOW_MS - 86_401_000),
    ]
    for provider in (Provider.ANTHROPIC, Provider.OPENCODE):
        health = fetch_health(server.source(provider), attempted_at=NOW, now=lambda: NOW)
        assert [item.id for item in health.incidents] == ["limite"], provider


def test_ca8_title_is_sanitized_and_body_is_dropped(server):
    name = "  a\x1b[31m\u200bb\u2028c\n\ue000" + "x" * 300
    server.bodies["/anthropic/1"]["incidents"] = [
        statuspage_incident("um", name=name),
        statuspage_incident("dois", name="\x00 \u200b"),
        statuspage_incident("tres", name=None),
    ]
    health = fetch_health(server.source(Provider.ANTHROPIC), attempted_at=NOW, now=lambda: NOW)
    titles = {item.id: item.title for item in health.incidents}
    assert titles["um"] == ("a [31m b c " + "x" * 300)[:200]
    assert titles["dois"] is None and titles["tres"] is None
    assert "corpo-que-nao-se-grava" not in repr(health)


def test_ca9_link_is_built_never_copied():
    raw = statuspage_incident(url="https://exemplo.invalid/x")
    assert statuspage([raw])[1][0].link == "https://status.claude.com/incidents/km1ylh66ddcx"
    assert statuspage([raw], provider=Provider.OPENAI)[1][0].link == (
        "https://status.openai.com/incidents/km1ylh66ddcx"
    )
    assert opencode(incidents=[opencode_incident()])[1][0].link == "https://status.opencode.ai"


@pytest.mark.parametrize("identifier", ["", "a/b", "../x", "a" * 65, "é"])
def test_ca9_invalid_id_invalidates_the_response(identifier):
    reason = reason_of(lambda: statuspage([statuspage_incident(identifier)]))
    assert reason is FailureReason.INVALID_RESPONSE
    reason = reason_of(lambda: opencode(incidents=[opencode_incident(identifier)]))
    assert reason is FailureReason.INVALID_RESPONSE


@pytest.mark.parametrize(
    "call",
    [
        lambda: opencode(components=services()[1:]),
        lambda: opencode(stale="false"),
        lambda: opencode(updatedAt=10**30),
        lambda: opencode(incidents=[opencode_incident(startedAt=None)]),
        lambda: opencode(incidents={}),
        lambda: statuspage([statuspage_incident(impact=None)]),
        lambda: statuspage([statuspage_incident(created_at="ontem")]),
        lambda: statuspage([statuspage_incident(updated_at="2026-12-22T10:00:00")]),
        lambda: statuspage([{"id": "a"}]),
        lambda: statuspage(statuses=(1,)),
    ],
)
def test_ca10_schema_drift(call):
    assert reason_of(call) is FailureReason.SCHEMA_DRIFT


def test_ca10_missing_table_component_is_schema_drift():
    source = SOURCES[Provider.ANTHROPIC]
    summary = bodies()["/anthropic/0"]
    del summary["components"][0]
    reason = reason_of(lambda: source.convert((summary, {"incidents": []}), source, NOW))
    assert reason is FailureReason.SCHEMA_DRIFT


def test_ca10_unknown_fields_are_ignored():
    state, _ = opencode(novidade={"x": 1})
    assert state is HealthState.OPERATIONAL


# Rede ------------------------------------------------------------------------------------


def fetch(server, provider=Provider.ANTHROPIC, **kwargs):
    return fetch_health(server.source(provider), attempted_at=NOW, now=lambda: NOW, **kwargs)


def test_ca16_requests_are_plain_gets_without_credentials(server, monkeypatch):
    monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", "sk-sentinela")

    def forbidden(*args, **kwargs):
        raise AssertionError("o cofre não pode ser consultado")

    monkeypatch.setattr("metreo.secret_store.lookup", forbidden)
    monkeypatch.setattr("metreo.collectors.secret_store.lookup", forbidden)
    for provider in SOURCES:
        fetch(server, provider)

    assert len(server.requests) == 5
    for request in server.requests:
        assert request["method"] == "GET" and request["body"] == b""
        headers = request["headers"]
        assert set(headers) == {"accept", "user-agent", "host", "accept-encoding", "connection"}
        assert headers["user-agent"] == f"metreo/{__version__}"
        assert headers["accept"] == "application/json"


@pytest.mark.parametrize("status", [204, 302, 404, 500])
def test_ca17_only_200_is_accepted(server, status):
    server.statuses["/anthropic/0"] = status
    assert reason_of(lambda: fetch(server)) is FailureReason.HTTP_ERROR
    assert server.paths() == ["/anthropic/0"]


@pytest.mark.parametrize(
    "body", [["lista"], {"x": "a" * 1_048_576}], ids=["raiz", "acima-de-1-mib"]
)
def test_ca17_invalid_bodies(server, body):
    server.bodies["/anthropic/0"] = body
    assert reason_of(lambda: fetch(server)) is FailureReason.INVALID_RESPONSE


def test_ca18_deadlines(server):
    assert (provider_status.SOCKET_TIMEOUT, provider_status.TOTAL_TIMEOUT) == (5.0, 10.0)
    server.hanging.add("/anthropic/0")
    started = time.monotonic()
    assert reason_of(lambda: fetch(server, socket_timeout=0.2)) is FailureReason.TIMEOUT
    assert time.monotonic() - started < 3
    clock = iter([0.0, 10.0])
    reason = reason_of(lambda: fetch(server, Provider.OPENAI, monotonic=lambda: next(clock)))
    assert reason is FailureReason.TIMEOUT


def test_network_error(server):
    source = SOURCES[Provider.OPENCODE]
    closed = provider_status.Source(
        source.provider,
        (f"http://127.0.0.1:{closed_port()}/",),
        source.components,
        source.page,
        source.convert,
    )
    reason = reason_of(lambda: fetch_health(closed, attempted_at=NOW))
    assert reason is FailureReason.NETWORK_ERROR


@pytest.mark.parametrize("origin", ["mesma", "outra"])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_is_never_followed(status, origin):
    """Issue #70, CA13."""
    with FakeServer(json_responder()) as target:

        def redirect(handler: Handler) -> None:
            location = target.url if origin == "outra" else "/destino"
            handler.send(status, b"a" * 1_048_577, {"Location": location})

        with FakeServer(redirect) as server:
            source = replace(SOURCES[Provider.OPENCODE], urls=(server.url,))
            reason = reason_of(lambda: fetch_health(source, attempted_at=NOW))
    assert reason is FailureReason.HTTP_ERROR
    assert len(server.requests) == 1
    assert target.requests == []


@pytest.mark.parametrize("content_length", [True, False])
def test_body_limit_is_exact(content_length):
    """Issue #70, CA14."""
    source = SOURCES[Provider.OPENCODE]
    document = bodies()["/opencode/0"]

    def sized(size: int):
        empty = len(json.dumps({**document, "x": ""}))
        body = json.dumps({**document, "x": "a" * (size - empty)}).encode()
        assert len(body) == size

        def respond(handler: Handler) -> None:
            handler.send_response(200)
            if content_length:
                handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)
            handler.close_connection = True

        return respond

    with FakeServer(sized(1_048_576)) as server:
        target = replace(source, urls=(server.url,))
        assert fetch_health(target, attempted_at=NOW, now=lambda: NOW).result is QueryResult.OK
        server.responder = sized(1_048_577)
        reason = reason_of(lambda: fetch_health(target, attempted_at=NOW))
    assert reason is FailureReason.INVALID_RESPONSE

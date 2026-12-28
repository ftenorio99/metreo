"""Consulta HTTP do OpenCode Go contra servidores falsos locais (SPEC-8, CA9 a CA12)."""

import json
import time
from datetime import UTC, datetime

import pytest

from metreo import __version__
from metreo.collectors import opencode_go
from metreo.collectors.opencode_go import OpenCodeGoFailure, fetch_usage
from metreo.core.snapshot import FailureReason
from opencode_fakes import (
    SAMPLE,
    SENTINEL,
    FakeServer,
    Handler,
    clear_proxies,
    closed_port,
    hanging_responder,
    json_responder,
    route_for,
)

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    clear_proxies(monkeypatch)


def failure_of(route, **kwargs) -> OpenCodeGoFailure:
    with pytest.raises(OpenCodeGoFailure) as caught:
        fetch_usage(SENTINEL, route, now=lambda: NOW, **kwargs)
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    return caught.value


# CA9 -------------------------------------------------------------------------------------


def test_ca9_request_is_an_exact_get():
    with FakeServer(json_responder()) as server:
        read = fetch_usage(SENTINEL, server.route, now=lambda: NOW)
    assert read.body == SAMPLE and read.received_at == NOW
    (request,) = server.requests
    assert request["method"] == "GET"
    assert request["path"] == "/inference/go/v1/usage"
    headers = request["headers"]
    assert headers["authorization"] == f"Bearer {SENTINEL}"
    assert headers["accept"] == "application/json"
    assert headers["user-agent"] == f"metreo/{__version__}"
    assert "cookie" not in headers
    assert request["body"] == b"" and headers.get("content-length", "0") == "0"


def test_ca9_production_route():
    assert len(opencode_go.ROUTES) == 1
    (route,) = opencode_go.ROUTES
    assert route.url == "https://opencode.ai/inference/go/v1/usage"
    assert route.auth == "bearer"
    assert route.convert is opencode_go.build_result


# CA10 ------------------------------------------------------------------------------------


def status_responder(status: int):
    def respond(handler: Handler) -> None:
        handler.send(status, json.dumps(SAMPLE).encode(), {"Location": "http://127.0.0.1:1/"})

    return respond


@pytest.mark.parametrize(
    ("status", "reason", "rejected"),
    [
        (401, FailureReason.AUTH_ERROR, True),
        (403, FailureReason.AUTH_ERROR, True),
        (302, FailureReason.HTTP_ERROR, False),
        (429, FailureReason.HTTP_ERROR, False),
        (404, FailureReason.HTTP_ERROR, False),
        (500, FailureReason.HTTP_ERROR, False),
    ],
)
def test_ca10_http_statuses(status, reason, rejected):
    with FakeServer(status_responder(status)) as server:
        failure = failure_of(server.route)
    assert (failure.reason, failure.rejected) == (reason, rejected)


def test_ca10_204_is_http_error():
    def no_content(handler: Handler) -> None:
        handler.send_response(204)
        handler.end_headers()

    with FakeServer(no_content) as server:
        assert failure_of(server.route).reason is FailureReason.HTTP_ERROR


def test_ca10_closed_port_is_network_error():
    route = route_for(f"http://127.0.0.1:{closed_port()}/inference/go/v1/usage")
    assert failure_of(route).reason is FailureReason.NETWORK_ERROR


def raw_responder(body: bytes, *, content_length: bool = True):
    def respond(handler: Handler) -> None:
        handler.send_response(200)
        if content_length:
            handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        handler.close_connection = True

    return respond


@pytest.mark.parametrize(
    "body",
    [
        b"{ nao e json",
        b'{"usage": "\xff\xfe"}',
        b"[1]",
        b"[" * 100_000 + b"]" * 100_000,
        b'\xef\xbb\xbf{"usage": {}}',
    ],
    ids=["json-invalido", "utf8-invalido", "lista", "recursao", "bom"],
)
def test_ca10_invalid_bodies(body):
    with FakeServer(raw_responder(body)) as server:
        assert failure_of(server.route).reason is FailureReason.INVALID_RESPONSE


@pytest.mark.parametrize("content_length", [True, False])
def test_ca10_body_limit(content_length):
    prefix, suffix = b'{"usage": {}, "x": "', b'"}'
    exact = prefix + b"a" * (1_048_576 - len(prefix) - len(suffix)) + suffix
    assert len(exact) == 1_048_576
    with FakeServer(raw_responder(exact, content_length=content_length)) as server:
        assert fetch_usage(SENTINEL, server.route, now=lambda: NOW).body["usage"] == {}

    over = prefix + b"a" * (1_048_577 - len(prefix) - len(suffix)) + suffix
    with FakeServer(raw_responder(over, content_length=content_length)) as server:
        assert failure_of(server.route).reason is FailureReason.INVALID_RESPONSE


# CA11 ------------------------------------------------------------------------------------


@pytest.mark.parametrize("origin", ["mesma", "outra"])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_ca11_redirect_is_never_followed(status, origin):
    """Também o CA13 da issue #70: o corpo, mesmo acima do limite, não muda o motivo."""
    with FakeServer(json_responder()) as target:

        def redirect(handler: Handler) -> None:
            location = target.url if origin == "outra" else "/destino"
            handler.send(status, b"a" * 1_048_577, {"Location": location})

        with FakeServer(redirect) as server:
            failure = failure_of(server.route)
    assert failure.reason is FailureReason.HTTP_ERROR
    assert [request["path"] for request in server.requests] == ["/inference/go/v1/usage"]
    assert target.requests == []


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, FailureReason.AUTH_ERROR),
        (429, FailureReason.HTTP_ERROR),
        (500, FailureReason.HTTP_ERROR),
    ],
)
def test_error_body_is_never_read(status, reason):
    """Issue #70, CA14: o corpo anunciado nunca chega, e o motivo vem do status."""

    def headers_only(handler: Handler) -> None:
        handler.send_response(status)
        handler.send_header("Content-Length", "2000000")
        handler.end_headers()
        handler.wfile.flush()
        handler.server.release.wait(10)

    with FakeServer(headers_only) as server:
        started = time.monotonic()
        failure = failure_of(server.route, socket_timeout=5)
        assert time.monotonic() - started < 3
    assert failure.reason is reason
    assert failure.rate_limited is (status == 429)


# CA12 ------------------------------------------------------------------------------------


def test_ca12_default_timeouts():
    assert opencode_go.SOCKET_TIMEOUT == 10.0
    assert opencode_go.TOTAL_TIMEOUT == 30.0


def test_ca12_server_that_never_answers():
    with FakeServer(hanging_responder) as server:
        started = time.monotonic()
        failure = failure_of(server.route)
        elapsed = time.monotonic() - started
    assert failure.reason is FailureReason.TIMEOUT
    assert elapsed < 10 + 2


def drip_responder(handler: Handler) -> None:
    handler.send_response(200)
    handler.send_header("Content-Length", "1000")
    handler.end_headers()
    for _ in range(1000):
        if handler.server.release.wait(0.05):
            return
        handler.wfile.write(b" ")
        handler.wfile.flush()


def test_ca12_total_deadline_is_checked_before_each_read():
    clock = iter([0.0, 29.999, 30.0])
    calls: list[float] = []

    def monotonic() -> float:
        calls.append(next(clock))
        return calls[-1]

    with FakeServer(drip_responder) as server:
        failure = failure_of(server.route, monotonic=monotonic)
    assert failure.reason is FailureReason.TIMEOUT
    assert calls == [0.0, 29.999, 30.0]

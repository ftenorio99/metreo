"""Comandos `metreo opencode-go collect` e `key` (SPEC-8, CA7, CA8 e CA13 a CA20)."""

import fcntl
import io
import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from metreo.collectors import opencode_go, secret_store
from metreo.collectors.opencode_go import Route
from metreo.interfaces.cli import opencode_go as cli
from metreo.interfaces.cli.main import main
from metreo.storage import cooldown, source_identity
from opencode_fakes import (
    SAMPLE,
    SENTINEL,
    FakeServer,
    Handler,
    SecretTool,
    clear_proxies,
    closed_port,
    hanging_responder,
    json_responder,
    process_gone,
    route_for,
)

T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
STATE_ERROR = "opencode-go: não foi possível acessar o estado do METREO\n"
AUTH = "opencode-go: falha na coleta (auth_error): "
MISSING = (
    AUTH + "nenhuma chave configurada; use 'metreo opencode-go key set' ou "
    "METREO_OPENCODE_GO_API_KEY\n"
)
INVALID = AUTH + "a chave configurada é inválida\n"
UNAVAILABLE = AUTH + "cofre de segredos indisponível; sem cofre, use METREO_OPENCODE_GO_API_KEY\n"
REJECTED = AUTH + "a chave foi recusada pelo OpenCode Go\n"
NO_STORE = (
    "opencode-go: cofre de segredos indisponível; sem cofre, use METREO_OPENCODE_GO_API_KEY\n"
)
NOT_STORED = "opencode-go: não foi possível gravar no cofre de segredos\n"
NOT_REMOVED = "opencode-go: não foi possível remover a chave do cofre de segredos\n"
NO_KEY = "opencode-go: nenhuma chave do METREO no cofre\n"
REMOVED = "opencode-go: chave removida do cofre de segredos\n"
CANCELLED = "opencode-go: operação cancelada\n"
CORRUPT = (
    "opencode-go: opencode_go/snapshot.json está corrompido ou é de outra versão e foi "
    'preservado; veja "Recuperação de estado local" no README\n'
)


@pytest.fixture(autouse=True)
def keep_signals():
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    yield
    for signum, handler in saved.items():
        signal.signal(signum, handler)


class GoEnv:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
        self.root = root
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        self.home = root / "home"
        self.home.mkdir()
        self.xdg = root / "xdg"
        self.bin = root / "bin"
        self.bin.mkdir()
        self.tool = SecretTool(self.bin)
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("XDG_STATE_HOME", str(self.xdg))
        # Só o `secret-tool` falso no PATH: nenhum teste chega ao cofre real.
        monkeypatch.setenv("PATH", str(self.bin))
        for name in (
            "METREO_OPENCODE_GO_API_KEY",
            "OPENCODE_API_KEY",
            "DBUS_SESSION_BUS_ADDRESS",
            "XDG_RUNTIME_DIR",
        ):
            monkeypatch.delenv(name, raising=False)
        clear_proxies(monkeypatch)
        # A sonda real nunca roda: sem resposta declarada pelo teste, ela falha.
        self.probes: list[tuple[str, ...]] = []
        self.probe(secret_store.SecretStoreError)

    def probe(self, answer: bool | type[Exception]) -> None:
        """A sonda responde `answer` (ausente ou não) ou o levanta."""

        def fake(attributes, environ):
            self.probes.append(tuple(attributes))
            if isinstance(answer, bool):
                return answer
            raise answer("falso")

        self.monkeypatch.setattr(secret_store, "_probe_absence", fake)

    @property
    def directory(self) -> Path:
        return self.xdg / "metreo" / "opencode_go"

    @property
    def snapshot_path(self) -> Path:
        return self.directory / "snapshot.json"

    def stored_key(self, key: str = SENTINEL, **kwargs) -> None:
        self.tool.setup(stdout=key.encode(), **kwargs)

    def collect(
        self, route: Route, *, force: bool = True, now: datetime = T0
    ) -> tuple[int, str, str]:
        self.capsys.readouterr()
        code = cli.collect(force, now=lambda: now, route=route)
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def run(self, *args: str, stdin: bytes | None = None) -> tuple[int, str, str]:
        if stdin is not None:
            self.monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin)))
        self.capsys.readouterr()
        code = main(["opencode-go", *args])
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def snapshot(self) -> dict:
        return json.loads(self.snapshot_path.read_text(encoding="utf-8"))

    def child_env(self, **extra: str) -> dict[str, str]:
        return {
            "PATH": str(self.bin),
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.xdg),
            **extra,
        }


@pytest.fixture
def env(tmp_path, monkeypatch, capsys) -> GoEnv:
    return GoEnv(tmp_path, monkeypatch, capsys)


def hold_lock(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    return descriptor


# CA7 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("stdin", [b"chave-abc\n", b"chave-abc\r\n", b"chave-abc"])
def test_ca7_key_set_from_stdin(env, stdin):
    env.tool.setup()
    code, out, err = env.run("key", "set", stdin=stdin)
    assert (code, out, err) == (0, "opencode-go: chave gravada no cofre de segredos\n", "")
    assert env.tool.entries("stdin") == ["chave-abc"]
    assert env.tool.calls()[0]["argv"][0] == "store"


def test_ca7_key_set_mentions_the_variable_that_still_wins(env):
    env.tool.setup()
    env.monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", "outra")
    code, out, _ = env.run("key", "set", stdin=b"chave-abc\n")
    assert code == 0
    assert out == (
        "opencode-go: chave gravada no cofre de segredos; "
        "METREO_OPENCODE_GO_API_KEY continua prevalecendo\n"
    )


@pytest.mark.parametrize("stdin", [b"", b"\n", b"com espaco e espaco", b"a" * 4097, b"a" * 70_000])
def test_ca7_invalid_value_never_runs_secret_tool(env, stdin):
    env.tool.setup()
    code, out, err = env.run("key", "set", stdin=stdin)
    assert (code, out, err) == (2, "", "opencode-go: chave inválida\n")
    assert env.tool.calls() == []


@pytest.mark.parametrize(
    ("scenario", "answer", "message"),
    [
        ("ausente", True, NO_STORE),
        ("prazo", True, NO_STORE),
        ("codigo-1", secret_store.SecretStoreError, NO_STORE),
        ("codigo-1", secret_store.SecretStoreUnavailable, NO_STORE),
        ("codigo-1", True, NOT_STORED),
        ("codigo-1", False, NOT_STORED),
    ],
)
def test_ca7_store_failures(env, scenario, answer, message):
    env.probe(answer)
    if scenario == "codigo-1":
        env.tool.setup(code=1, stderr=SENTINEL.encode())
    elif scenario == "prazo":
        env.tool.setup(sleep=10)
        original = cli.secret_store.store

        def short_store(*args, **kwargs):
            return original(*args, **kwargs, timeout=0.5)

        env.monkeypatch.setattr(cli.secret_store, "store", short_store)
    assert env.run("key", "set", stdin=SENTINEL.encode()) == (1, "", message)


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_ca7_terminal_uses_getpass_with_the_prompt(env):
    env.tool.setup()
    prompts: list[str] = []
    env.monkeypatch.setattr(sys, "stdin", Terminal())
    env.monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: prompts.append(prompt) or "abc")
    code, _, _ = env.run("key", "set")
    assert code == 0 and prompts == ["Chave de API do OpenCode Go: "]
    assert env.tool.entries("stdin") == ["abc"]


@pytest.mark.parametrize(("error", "code"), [(KeyboardInterrupt, 130), (EOFError, 2)])
def test_ca7_cancelled_prompt(env, error, code):
    env.tool.setup()
    env.monkeypatch.setattr(sys, "stdin", Terminal())

    def cancel(prompt: str) -> str:
        raise error

    env.monkeypatch.setattr(cli.getpass, "getpass", cancel)
    assert env.run("key", "set") == (code, "", "opencode-go: operação cancelada\n")
    assert env.tool.calls() == []


def test_ca7_parser_never_accepts_the_key_as_argument(env):
    env.tool.setup()
    assert env.run("key", "set", SENTINEL)[0] == 2
    assert env.run("key", "set", "--key", SENTINEL)[0] == 2
    assert env.tool.calls() == []


# CA8 -------------------------------------------------------------------------------------


@pytest.fixture
def no_http(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("key status não pode chamar a API")

    monkeypatch.setattr(opencode_go, "fetch_usage", forbidden)


def test_ca8_key_clear(env):
    env.tool.setup()
    assert env.run("key", "clear") == (0, REMOVED, "")
    assert env.tool.calls()[0]["argv"][0] == "clear"
    assert env.probes == []
    # Sem chave gravada, a segunda execução falha no `secret-tool`.
    env.tool.setup(code=1)
    env.probe(True)
    assert env.run("key", "clear") == (1, "", NO_KEY)


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (True, NO_KEY),
        (False, NOT_REMOVED),
        (secret_store.SecretStoreError, NO_STORE),
        (secret_store.SecretStoreUnavailable, NO_STORE),
    ],
)
def test_key_clear_failures(env, answer, message):
    env.probe(answer)
    env.tool.setup(code=1, stderr=SENTINEL.encode())
    assert env.run("key", "clear") == (1, "", message)


@pytest.mark.parametrize("scenario", ["ausente", "prazo"])
def test_key_clear_store_unreachable(env, scenario):
    env.probe(True)
    if scenario == "prazo":
        env.tool.setup(sleep=10)
        original = cli.secret_store.clear

        def short_clear(*args, **kwargs):
            return original(*args, **kwargs, timeout=0.5)

        env.monkeypatch.setattr(cli.secret_store, "clear", short_clear)
    assert env.run("key", "clear") == (1, "", NO_STORE)


def test_ca7_store_output_above_limit(env):
    env.probe(False)
    env.tool.setup(stdout=b"a" * 1_000_000)
    assert env.run("key", "set", stdin=b"chave-abc") == (1, "", NOT_STORED)


def test_ca8_key_status(env, no_http):
    env.tool.setup()
    env.monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", "abc")
    expected = "opencode-go: chave na variável METREO_OPENCODE_GO_API_KEY\n"
    assert env.run("key", "status") == (0, expected, "")
    env.monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", "com espaço")
    expected = "opencode-go: a chave configurada é inválida (variável)\n"
    assert env.run("key", "status") == (1, expected, "")
    env.monkeypatch.delenv("METREO_OPENCODE_GO_API_KEY")
    assert env.tool.calls() == [] and env.probes == []

    env.stored_key("abc")
    assert env.run("key", "status") == (0, "opencode-go: chave no cofre de segredos\n", "")
    env.stored_key("com espaço")
    expected = "opencode-go: a chave configurada é inválida (cofre)\n"
    assert env.run("key", "status") == (1, expected, "")
    env.probe(True)
    env.tool.setup(code=1)
    assert env.run("key", "status") == (1, "opencode-go: nenhuma chave configurada\n", "")
    expected = (
        "opencode-go: cofre de segredos indisponível e METREO_OPENCODE_GO_API_KEY não definida\n"
    )
    env.tool.setup(code=1, stderr=SENTINEL.encode())
    assert env.run("key", "status") == (1, expected, "")
    env.tool.remove()
    assert env.run("key", "status") == (1, expected, "")


# CA13 ------------------------------------------------------------------------------------


def test_ca13_ok_waiting_and_skipped(env):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route) == (0, "", "")
        assert env.snapshot()["status"] == "ok"
        assert env.collect(server.route, force=False) == (0, "", "")
        assert len(server.requests) == 1
    with FakeServer(json_responder({"usage": {}})) as server:
        expected = "opencode-go: a resposta não trouxe nenhuma janela de limite\n"
        assert env.collect(server.route) == (0, "", expected)


def test_ca13_another_collection_in_progress(env):
    env.stored_key()
    descriptor = hold_lock(env.directory / "collect.lock")
    try:
        with FakeServer(json_responder()) as server:
            code, out, err = env.collect(server.route)
    finally:
        os.close(descriptor)
    assert (code, out, err) == (0, "", "opencode-go: outra coleta já está em andamento\n")
    assert server.requests == []


@pytest.mark.parametrize(
    ("scenario", "message"),
    [
        ("missing", MISSING),
        ("invalid", INVALID),
        ("unavailable", UNAVAILABLE),
        ("store-error", UNAVAILABLE),
    ],
)
def test_ca13_key_problems(env, scenario, message):
    env.probe(True)
    if scenario == "missing":
        env.tool.setup(code=1)
    elif scenario == "store-error":
        env.tool.setup(code=1, stderr=SENTINEL.encode())
    elif scenario == "invalid":
        env.tool.setup()
        env.monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", "com espaço")
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route) == (1, "", message)
    assert server.requests == []
    snapshot = env.snapshot()
    assert (snapshot["status"], snapshot["failure_reason"]) == ("failed", "auth_error")
    assert SENTINEL not in env.snapshot_path.read_text(encoding="utf-8")
    if scenario == "invalid":
        assert env.tool.calls() == [] and env.probes == []


def test_collect_with_the_variable_never_consults_the_store(env):
    env.monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", "abc")
    env.tool.setup()
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route) == (0, "", "")
    assert env.tool.calls() == [] and env.probes == []


@pytest.mark.parametrize("status", [401, 403])
def test_ca13_rejected_key(env, status):
    env.stored_key()
    with FakeServer(json_responder({"erro": "x"}, status)) as server:
        assert env.collect(server.route) == (1, "", REJECTED)
    assert env.snapshot()["failure_reason"] == "auth_error"


def test_ca13_other_failures(env):
    env.stored_key()
    with FakeServer(json_responder(status=500)) as server:
        assert env.collect(server.route) == (1, "", "opencode-go: falha na coleta (http_error)\n")
    route = route_for(f"http://127.0.0.1:{closed_port()}/x")
    assert env.collect(route) == (1, "", "opencode-go: falha na coleta (network_error)\n")
    with FakeServer(json_responder({"usage": []})) as server:
        assert env.collect(server.route) == (1, "", "opencode-go: falha na coleta (schema_drift)\n")
    assert env.snapshot()["failure_reason"] == "schema_drift"


def test_ca13_internal_error_during_conversion(env):
    env.stored_key()

    def broken(*args, **kwargs):
        raise RuntimeError(SENTINEL)

    with FakeServer(json_responder()) as server:
        route = Route(name="teste", url=server.url, auth="bearer", convert=broken)
        code, out, err = env.collect(route)
    assert (code, out, err) == (1, "", "opencode-go: falha na coleta (internal_error)\n")
    assert env.snapshot()["failure_reason"] == "internal_error"


def test_ca13_unexpected_error_outside_the_query(env):
    env.stored_key()

    def broken(*args, **kwargs):
        raise RuntimeError(SENTINEL)

    env.monkeypatch.setattr(cli, "merge_snapshot", broken)
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route) == (1, "", "opencode-go: erro interno do METREO\n")


def test_ca13_state_directory_unusable(env):
    env.stored_key()
    env.xdg.write_text("não é diretório")
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route) == (1, "", STATE_ERROR)
    assert server.requests == []


def test_ca13_unknown_option_and_missing_action(env):
    assert env.run("collect", "--nao-existe")[0] == 2
    code, out, err = env.run()
    assert (code, out) == (2, "")
    assert "collect" in err and "key" in err


@pytest.mark.parametrize(
    "command",
    [
        "opencode-go key set {secret}",
        "opencode-go key {secret}",
        "opencode-go key set --{secret}",
        "opencode-go collect --force={secret}",
        "{secret}",
    ],
)
def test_usage_errors_never_repeat_what_was_typed(env, command):
    env.tool.setup()
    env.capsys.readouterr()
    code = main(command.format(secret=SENTINEL).split())
    captured = env.capsys.readouterr()

    assert (code, captured.out) == (2, "")
    assert "erro: " in captured.err
    assert SENTINEL not in captured.err
    assert env.tool.calls() == []


# CA14 ------------------------------------------------------------------------------------


def test_ca14_last_valid_reading_survives_each_failure(env):
    env.stored_key()
    # Um servidor só: outra porta seria outro endpoint, e a leitura seria descartada.
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route, now=T0)[0] == 0
        first = env.snapshot()
        values = {(m["window"], m["remaining_percent"], m["observed_at"]) for m in first["metrics"]}
        assert len(values) == 3

        def slow(handler: Handler) -> None:
            handler.server.release.wait(3)

        env.monkeypatch.setattr(opencode_go, "SOCKET_TIMEOUT", 0.5)
        original = opencode_go.fetch_usage
        env.monkeypatch.setattr(
            opencode_go, "fetch_usage", lambda *a, **k: original(*a, **k, socket_timeout=0.5)
        )
        scenarios = [
            (slow, "timeout"),
            (json_responder(status=401), "auth_error"),
            (json_responder({"usage": {"weekly": {"percent": "x"}}}), "schema_drift"),
            (json_responder(status=503), "http_error"),
        ]
        last_attempt = first["last_attempt_at"]
        for minute, (responder, reason) in enumerate(scenarios, start=1):
            server.responder = responder
            assert env.collect(server.route, now=T0 + timedelta(minutes=minute))[0] == 1
            current = env.snapshot()
            assert (current["status"], current["failure_reason"]) == ("failed", reason)
            assert current["last_success_at"] == first["last_success_at"]
            assert current["last_attempt_at"] > last_attempt
            last_attempt = current["last_attempt_at"]
            assert {
                (m["window"], m["remaining_percent"], m["observed_at"]) for m in current["metrics"]
            } == values
            assert {m["availability"] for m in current["metrics"]} == {"unavailable"}

        only_weekly = {"usage": {"weekly": SAMPLE["usage"]["weekly"]}}
        server.responder = json_responder(only_weekly)
        assert env.collect(server.route, now=T0 + timedelta(minutes=10))[0] == 0
        final = env.snapshot()
        assert (final["status"], final["failure_reason"]) == ("ok", None)
        availability = {m["window"]: m["availability"] for m in final["metrics"]}
        assert availability == {"5h": "unavailable", "7d": "available", "monthly": "unavailable"}


# CA15 ------------------------------------------------------------------------------------


def collected(env: GoEnv, server: FakeServer, moment: datetime, *, force: bool = False) -> bool:
    before = (len(server.requests), len(env.tool.calls()))
    env.collect(server.route, force=force, now=moment)
    return (len(server.requests), len(env.tool.calls())) != before


def skipped_after_failure(reason: str) -> tuple[int, str, str]:
    message = f"opencode-go: coleta pulada: a última tentativa falhou ({reason})"
    return 1, "", f"{message}; use --force para tentar de novo\n"


@pytest.mark.parametrize(
    ("body", "status", "skip_until", "interval"),
    [(SAMPLE, 200, 29, 30), ({"usage": {}}, 200, 29, 30), (SAMPLE, 500, 119, 120)],
    ids=["ok", "waiting", "failed"],
)
def test_ca15_minimum_interval(env, body, status, skip_until, interval):
    assert cli.INTERVAL == timedelta(seconds=30)
    assert cli.INTERVAL_AFTER_FAILURE == timedelta(seconds=120)
    env.stored_key()
    with FakeServer(json_responder(body, status)) as server:
        assert collected(env, server, T0, force=True)
        content = env.snapshot_path.read_bytes()
        reason = env.snapshot()["failure_reason"]
        expected = (0, "", "") if reason is None else skipped_after_failure(reason)
        calls = (len(server.requests), len(env.tool.calls()))
        for seconds in (0, skip_until):
            moment = T0 + timedelta(seconds=seconds)
            assert env.collect(server.route, force=False, now=moment) == expected
        assert (len(server.requests), len(env.tool.calls())) == calls
        assert env.snapshot_path.read_bytes() == content
        assert collected(env, server, T0 + timedelta(seconds=interval))


@pytest.mark.parametrize("source", ["vault", "variable"])
def test_ca15_new_key_does_not_skip_the_backoff_but_force_does(env, source):
    env.tool.setup(code=1)
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route)[0] == 1
        content = env.snapshot_path.read_bytes()
        if source == "vault":
            env.stored_key()
        else:
            env.monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", SENTINEL)
        calls = len(env.tool.calls())
        skipped = env.collect(server.route, force=False)
        assert skipped == skipped_after_failure("auth_error")
        assert server.requests == [] and len(env.tool.calls()) == calls
        assert env.snapshot_path.read_bytes() == content
        assert env.collect(server.route) == (0, "", "")
        assert len(server.requests) == 1


def test_ca15_future_last_attempt_and_force(env):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        assert collected(env, server, T0, force=True)
        assert collected(env, server, T0 - timedelta(seconds=10))
        assert collected(env, server, T0, force=True)


# CA16 ------------------------------------------------------------------------------------


def test_ca16_busy_collect_lock_exits_fast(env):
    env.stored_key()
    descriptor = hold_lock(env.directory / "collect.lock")
    try:
        with FakeServer(json_responder()) as server:
            started = time.monotonic()
            assert env.collect(server.route)[0] == 0
            assert time.monotonic() - started < 1
    finally:
        os.close(descriptor)
    assert server.requests == [] and not env.snapshot_path.exists()


def test_ca16_snapshot_lock_busy_in_step_2(env):
    assert cli.LOCK_SECONDS == 5.0
    env.monkeypatch.setattr(cli, "LOCK_SECONDS", 0.3)
    env.stored_key()
    descriptor = hold_lock(env.directory / "snapshot.lock")
    try:
        with FakeServer(json_responder()) as server:
            assert env.collect(server.route) == (1, "", STATE_ERROR)
    finally:
        os.close(descriptor)
    assert server.requests == [] and env.tool.calls() == []


HOLDER = (
    "import fcntl, os, sys, time\n"
    "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
    "fcntl.flock(fd, fcntl.LOCK_EX)\n"
    "open(sys.argv[2], 'w').close()\n"
    "time.sleep(float(sys.argv[3]))\n"
)


def test_ca16_lock_released_during_query_and_busy_in_step_6(env):
    env.monkeypatch.setattr(cli, "LOCK_SECONDS", 0.3)
    env.stored_key()
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route)[0] == 0
        _busy_in_step_6(env, server)


def _busy_in_step_6(env, server):
    before = env.snapshot_path.read_bytes()
    marker = env.root / "holder-pronto"
    holders: list[subprocess.Popen] = []

    def respond_after_lock(handler: Handler) -> None:
        holder = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-c",
                HOLDER,
                str(env.directory / "snapshot.lock"),
                str(marker),
                "3",
            ]
        )
        holders.append(holder)
        while not marker.exists():
            time.sleep(0.01)
        handler.send_json(SAMPLE)

    try:
        server.responder = respond_after_lock
        code, _, err = env.collect(server.route, now=T0 + timedelta(minutes=1))
    finally:
        for holder in holders:
            holder.kill()
            holder.wait()
    assert marker.exists()  # outro processo obteve a trava durante a consulta
    assert (code, err) == (1, STATE_ERROR)
    assert env.snapshot_path.read_bytes() == before


# CA17 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [
        b"{corrompido",
        json.dumps({"schema_version": 999}).encode(),
        "outro-harness",
    ],
    ids=["corrompido", "versao", "outro-harness"],
)
def test_ca17_unreadable_snapshot_is_preserved(env, content):
    env.stored_key()
    env.directory.mkdir(parents=True)
    if content == "outro-harness":
        with FakeServer(json_responder()) as server:
            env.collect(server.route)
        data = env.snapshot()
        data["harness"] = "codex_cli"
        content = json.dumps(data).encode()
    env.snapshot_path.write_bytes(content)
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route) == (1, "", CORRUPT)
    assert server.requests == []
    assert env.snapshot_path.read_bytes() == content


def test_snapshot_corrupted_during_the_query_is_preserved(env):
    env.stored_key()
    env.directory.mkdir(parents=True)

    def corrupt(handler: Handler) -> None:
        env.snapshot_path.write_bytes(b"{quebrado")
        handler.send_json({"usage": {}}, 200)

    with FakeServer(corrupt) as server:
        assert env.collect(server.route) == (1, "", CORRUPT)
    assert len(server.requests) == 1
    assert env.snapshot_path.read_bytes() == b"{quebrado"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignora a permissão de leitura")
def test_ca17_unreadable_file_exits_1_without_writing(env):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
        env.snapshot_path.chmod(0o000)
        try:
            assert env.collect(server.route) == (1, "", STATE_ERROR)
        finally:
            env.snapshot_path.chmod(0o600)
    assert len(server.requests) == 1


def test_ca17_permissions_with_open_umask_and_leftovers_removed(env):
    env.stored_key()
    previous = os.umask(0)
    try:
        env.directory.mkdir(parents=True, mode=0o777)
        os.chmod(env.directory, 0o777)
        leftover = env.directory / ".metreo-tmp-morto"
        leftover.write_text("x")
        with FakeServer(json_responder()) as server:
            assert env.collect(server.route)[0] == 0
    finally:
        os.umask(previous)
    assert env.directory.stat().st_mode & 0o777 == 0o700
    assert env.snapshot_path.stat().st_mode & 0o777 == 0o600
    assert not leftover.exists()


# CA18 ------------------------------------------------------------------------------------

RUNNER = (
    "import sys\n"
    "from metreo.collectors import opencode_go\n"
    "from metreo.interfaces.cli.main import main\n"
    "opencode_go.ROUTES = (opencode_go.Route(name='teste', url=sys.argv[1], auth='bearer',"
    " convert=opencode_go.build_result),)\n"
    "sys.exit(main(['opencode-go', 'collect', '--force']))\n"
)


def spawn(env: GoEnv, url: str, **extra: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", RUNNER, url],
        # O filho importa o mesmo código que o teste, também numa worktree sem instalação.
        env=env.child_env(PYTHONPATH=str(Path(opencode_go.__file__).parents[2]), **extra),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


@pytest.mark.parametrize(
    ("signum", "code"),
    [(signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)],
    ids=["SIGTERM", "SIGINT", "SIGHUP"],
)
def test_ca18_signal_during_the_query(env, signum, code):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
        before = env.snapshot_path.read_bytes()
        server.responder = hanging_responder
        process = spawn(env, server.url, METREO_OPENCODE_GO_API_KEY=SENTINEL)
        assert server.arrived.wait(10)
        process.send_signal(signum)
        out, err = process.communicate(timeout=10)
    assert process.returncode == code
    assert (out, err) == (b"", b"opencode-go: coleta interrompida\n")
    assert env.snapshot_path.read_bytes() == before


def test_ca18_signal_during_lookup_kills_secret_tool(env):
    env.stored_key(sleep=30)
    with FakeServer(json_responder()) as server:
        process = spawn(env, server.url)
        call = env.tool.wait_started()
        process.send_signal(signal.SIGTERM)
        _, err = process.communicate(timeout=10)
    assert process.returncode == 143
    assert err == b"opencode-go: coleta interrompida\n"
    assert process_gone(call["pid"])
    assert server.requests == []


# Cancelamento dos comandos `key` ---------------------------------------------------------

KEY_RUNNER = (
    "import sys\n"
    "from metreo.interfaces.cli.main import main\n"
    "if sys.argv[2]:\n"
    "    sys.executable = sys.argv[2]  # a sonda passa a ser o processo falso\n"
    "sys.exit(main(['opencode-go', 'key', sys.argv[1]]))\n"
)


def interrupt_key(env: GoEnv, action: str, waiting: SecretTool, probe: str = "") -> None:
    """Envia `SIGINT` a `key <action>` enquanto o falso `waiting` dorme."""
    process = subprocess.Popen(
        [sys.executable, "-c", KEY_RUNNER, action, probe],
        env=env.child_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        process.stdin.write(SENTINEL.encode())
        process.stdin.close()
        process.stdin = None
        call = waiting.wait_started()
        started = time.monotonic()
        process.send_signal(signal.SIGINT)
        out, err = process.communicate(timeout=10)
        assert time.monotonic() - started < 5
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    assert (process.returncode, out, err) == (130, b"", CANCELLED.encode())
    assert process_gone(call["pid"])
    assert SENTINEL not in "".join([*call["argv"], *call["env"].values()])


@pytest.mark.parametrize("action", ["set", "clear", "status"])
def test_sigint_while_secret_tool_runs(env, action):
    env.tool.setup(sleep=30)
    interrupt_key(env, action, env.tool)


@pytest.mark.parametrize("action", ["clear", "status"])
def test_sigint_while_the_probe_runs(env, action):
    env.tool.setup(code=1)
    directory = env.root / "probe"
    directory.mkdir()
    probe = SecretTool(directory).setup(sleep=30)
    interrupt_key(env, action, probe, str(probe.path))


# CA19 ------------------------------------------------------------------------------------


def files_text(directory: Path) -> str:
    return "".join(
        path.read_bytes().decode("utf-8", "replace")
        for path in directory.rglob("*")
        if path.is_file()
    )


def test_ca19_key_never_reaches_files_outputs_or_children(env):
    env.monkeypatch.setenv("OPENCODE_API_KEY", SENTINEL)
    env.monkeypatch.setenv("OUTRO_SEGREDO", SENTINEL)
    outputs: list[str] = []

    def echo_401(handler: Handler) -> None:
        handler.send(401, json.dumps({"erro": SENTINEL}).encode(), {"X-Eco": SENTINEL})

    drift = {"usage": {"weekly": {"percent": SENTINEL}, SENTINEL: {"percent": 1}}}
    responders = [
        json_responder(),
        echo_401,
        json_responder({"erro": SENTINEL}, 500),
        json_responder(drift),
    ]
    env.stored_key()
    for minute, responder in enumerate(responders):
        with FakeServer(responder) as server:
            outputs.extend(env.collect(server.route, now=T0 + timedelta(minutes=minute))[1:])
    route = route_for(f"http://127.0.0.1:{closed_port()}/x")
    outputs.extend(env.collect(route, now=T0 + timedelta(minutes=9))[1:])

    env.tool.setup()
    outputs.extend(env.run("key", "set", stdin=SENTINEL.encode())[1:])
    env.stored_key()
    outputs.extend(env.run("key", "status")[1:])
    outputs.extend(env.run("key", "clear")[1:])

    assert SENTINEL not in files_text(env.directory)
    assert SENTINEL not in "".join(outputs)
    for call in env.tool.calls():
        assert SENTINEL not in " ".join(call["argv"])
        assert SENTINEL not in "".join(call["env"].values())


def children_of(pid: int) -> list[int]:
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                stat = (entry / "stat").read_text()
            except OSError:
                continue
            if int(stat.rsplit(")", 1)[1].split()[1]) == pid:
                found.append(int(entry.name))
    return found


def test_ca19_key_absent_from_child_processes_during_a_query(env):
    env.stored_key(sleep=0.5)
    with FakeServer(hanging_responder) as server:
        process = spawn(env, server.url, OPENCODE_API_KEY=SENTINEL, OUTRO_SEGREDO=SENTINEL)
        try:
            call = env.tool.wait_started()
            for child in children_of(process.pid):
                for name in ("cmdline", "environ"):
                    try:
                        content = Path(f"/proc/{child}/{name}").read_bytes()
                    except OSError:
                        continue
                    assert SENTINEL.encode() not in content
            assert server.arrived.wait(10)
            for child in children_of(process.pid):
                assert SENTINEL.encode() not in Path(f"/proc/{child}/environ").read_bytes()
            assert SENTINEL.encode() not in Path(f"/proc/{process.pid}/cmdline").read_bytes()
        finally:
            process.kill()
            process.communicate()
    assert SENTINEL not in "".join(call["env"].values())
    assert server.requests[0]["headers"]["authorization"] == f"Bearer {SENTINEL}"


# CA20 ------------------------------------------------------------------------------------


def test_ca20_other_collectors_are_untouched(env):
    others = []
    for name in ("claude_code", "codex_cli"):
        directory = env.xdg / "metreo" / name
        directory.mkdir(parents=True)
        path = directory / "snapshot.json"
        path.write_text('{"intocado": true}')
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
        others.append(path)
    before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in others]

    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
    with FakeServer(json_responder(status=500)) as server:
        env.collect(server.route)
    env.tool.setup()
    env.run("key", "set", stdin=b"abc")
    env.run("key", "status")
    env.run("key", "clear")

    assert [(path.read_bytes(), path.stat().st_mtime_ns) for path in others] == before


# Issue #70: cooldown de 429 e identidade da leitura --------------------------------------

ADIADA = "opencode-go: coleta adiada: limite de requisições atingido (http_429); nova tentativa em "
HTTP_ERROR = "opencode-go: falha na coleta (http_error)\n"
OTHER_KEY = "sk-outra-chave-0123456789"


def too_many(handler: Handler) -> None:
    handler.send_json({"erro": "x"}, 429)


def seconds(value: float) -> datetime:
    return T0 + timedelta(seconds=value)


def source_path(env: GoEnv) -> Path:
    return env.directory / "source.json"


def cooldown_path(env: GoEnv) -> Path:
    return env.directory / "cooldown.json"


def reading(snapshot: dict) -> set:
    return {(m["window"], m["remaining_percent"], m["observed_at"]) for m in snapshot["metrics"]}


def assert_discarded(env: GoEnv) -> None:
    snapshot = env.snapshot()
    assert (snapshot["metrics"], snapshot["last_success_at"]) == ([], None)
    assert snapshot["drift_findings"] == []


@pytest.mark.parametrize("size", [10, 1_100_000])
def test_429_starts_the_cooldown_whatever_the_body(env, size):
    env.stored_key()
    with FakeServer(json_responder({"x": "a" * size}, 429)) as server:
        assert env.collect(server.route) == (1, "", HTTP_ERROR)
        assert cooldown_path(env).exists()
        assert env.snapshot()["failure_reason"] == "http_error"


@pytest.mark.parametrize("failure", [302, 401, 403, 404, 500, 503, "timeout", "network"])
def test_other_failures_do_not_start_a_cooldown(env, failure):
    env.stored_key()
    original = opencode_go.fetch_usage
    env.monkeypatch.setattr(
        opencode_go, "fetch_usage", lambda *a, **k: original(*a, **k, socket_timeout=0.3)
    )
    responder = hanging_responder if failure == "timeout" else json_responder(status=500)
    if isinstance(failure, int):
        responder = json_responder(status=failure)
    with FakeServer(responder) as server:
        route = server.route
        if failure == "network":
            route = route_for(f"http://127.0.0.1:{closed_port()}/x")
        assert env.collect(route)[0] == 1
    assert not cooldown_path(env).exists()


def test_cooldown_blocks_for_300_seconds_then_resumes(env):
    env.stored_key()
    with FakeServer(too_many) as server:
        assert env.collect(server.route, now=T0)[0] == 1
        server.responder = json_responder()
        for moment, left in ((0, 300), (0.5, 300), (150, 150), (299, 1)):
            for force in (False, True):
                got = env.collect(server.route, force=force, now=seconds(moment))
                assert got == (1, "", f"{ADIADA}{left} s\n")
        assert len(server.requests) == 1

        server.responder = too_many
        assert env.collect(server.route, force=False, now=seconds(300))[0] == 1
        server.responder = json_responder()
        assert env.collect(server.route, now=seconds(599))[2] == f"{ADIADA}1 s\n"
        assert env.collect(server.route, force=False, now=seconds(600)) == (0, "", "")
        assert len(server.requests) == 3
        assert env.snapshot()["status"] == "ok"


def test_cooldown_started_in_the_future_does_not_block(env):
    env.stored_key()
    with FakeServer(too_many) as server:
        env.collect(server.route, now=T0)
        server.responder = json_responder()
        assert env.collect(server.route, now=seconds(-10)) == (0, "", "")
        assert len(server.requests) == 2


def test_429_keeps_the_last_reading_of_the_same_identity(env):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route, now=T0)
        first = env.snapshot()
        server.responder = too_many
        assert env.collect(server.route, now=seconds(60))[0] == 1
        limited = env.snapshot_path.read_bytes()
        assert env.collect(server.route, now=seconds(61))[0] == 1
    assert env.snapshot_path.read_bytes() == limited
    current = env.snapshot()
    assert (current["status"], current["failure_reason"]) == ("failed", "http_error")
    assert reading(current) == reading(first) and len(reading(first)) == 3
    assert current["last_success_at"] == first["last_success_at"]
    assert {m["availability"] for m in current["metrics"]} == {"unavailable"}


@pytest.mark.parametrize("force", [True, False])
def test_two_processes_send_a_single_request_under_429(env, force):
    def slow_429(handler: Handler) -> None:
        handler.server.release.wait(1)
        too_many(handler)

    with FakeServer(slow_429) as server:
        running = [spawn(env, server.url, METREO_OPENCODE_GO_API_KEY=SENTINEL) for _ in range(2)]
        for process in running:
            process.communicate(timeout=20)
        assert len(server.requests) == 1
        later = spawn(env, server.url, METREO_OPENCODE_GO_API_KEY=SENTINEL)
        _, err = later.communicate(timeout=20)
        assert later.returncode == 1 and ADIADA.encode() in err
        assert len(server.requests) == 1


def test_cooldown_is_per_endpoint_and_independent_from_health(env):
    env.stored_key()
    health_directory = env.xdg / "metreo" / "provider_health" / "opencode"
    with FakeServer(too_many) as server:
        health_directory.mkdir(parents=True)
        cooldown.start(health_directory, (server.url,), T0)
        assert env.collect(server.route, now=T0)[2] == HTTP_ERROR
    with FakeServer(json_responder()) as other:
        assert env.collect(other.route, now=seconds(1)) == (0, "", "")
        assert len(other.requests) == 1


@pytest.mark.parametrize(
    "content",
    [
        b"{",
        b'{"schema_version": 2, "entries": []}',
        b'{"schema_version": 1, "entries": [{"endpoint": "a", "started_at": "x", "y": 1}]}',
    ],
)
def test_invalid_cooldown_is_ignored_and_replaced(env, content):
    env.stored_key()
    env.directory.mkdir(parents=True)
    cooldown_path(env).write_bytes(content)
    with FakeServer(too_many) as server:
        assert env.collect(server.route, now=T0)[2] == HTTP_ERROR
        assert env.collect(server.route, now=seconds(1))[2] == f"{ADIADA}299 s\n"


def test_unreadable_cooldown_exits_1_without_a_request(env):
    env.stored_key()
    cooldown_path(env).mkdir(parents=True)  # ler um diretório é erro do sistema
    with FakeServer(json_responder()) as server:
        assert env.collect(server.route) == (1, "", STATE_ERROR)
    assert server.requests == []


def test_unwritable_cooldown_exits_1_with_the_state_message(env):
    env.stored_key()

    def denied(*args, **kwargs):
        raise PermissionError

    env.monkeypatch.setattr(cooldown, "write_entries", denied)
    with FakeServer(too_many) as server:
        assert env.collect(server.route) == (1, "", STATE_ERROR)
    assert env.snapshot()["failure_reason"] == "http_error"


def test_same_key_keeps_the_reading_even_from_the_variable(env):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
        first, identity = env.snapshot(), source_path(env).read_bytes()
        env.monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", SENTINEL)
        server.responder = json_responder(status=500)
        assert env.collect(server.route, now=seconds(60))[0] == 1
    assert reading(env.snapshot()) == reading(first)
    assert env.snapshot()["generation"] == first["generation"]
    assert source_path(env).read_bytes() == identity


@pytest.mark.parametrize("change", ["key", "endpoint"])
def test_new_identity_discards_the_reading_before_the_request(env, change):
    env.stored_key()
    with FakeServer(json_responder()) as server, FakeServer(json_responder()) as other:
        env.collect(server.route)
        server.responder = json_responder({"usage": []})
        env.collect(server.route, now=seconds(60))
        assert env.snapshot()["drift_findings"] and env.snapshot()["metrics"]
        target = server
        if change == "key":
            env.stored_key(OTHER_KEY)
        else:
            target = other
        target.responder = json_responder(status=500)
        assert env.collect(target.route, now=seconds(120))[0] == 1
        assert_discarded(env)
        target.responder = json_responder({"usage": {"weekly": SAMPLE["usage"]["weekly"]}})
        assert env.collect(target.route, now=seconds(180))[0] == 0
    assert [m["window"] for m in env.snapshot()["metrics"]] == ["7d"]


def test_key_change_during_the_cooldown_discards_without_a_request(env):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
        server.responder = too_many
        env.collect(server.route, now=seconds(60))
        before = env.snapshot()
        env.stored_key(OTHER_KEY)
        got = env.collect(server.route, force=False, now=seconds(61))
        assert got == (1, "", f"{ADIADA}299 s\n")
        assert len(server.requests) == 2
    assert_discarded(env)
    assert env.snapshot()["generation"] == before["generation"] + 1
    assert env.snapshot()["last_attempt_at"] == before["last_attempt_at"]


@pytest.mark.parametrize("limited", [False, True], ids=["livre", "em-cooldown"])
@pytest.mark.parametrize("damage", ["ausente", "corrompido", "versao"])
def test_reading_without_a_valid_source_is_discarded(env, damage, limited):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
        if limited:
            server.responder = too_many
            env.collect(server.route, now=seconds(60))
        else:
            server.responder = json_responder(status=500)
        if damage == "ausente":
            source_path(env).unlink()
        elif damage == "corrompido":
            source_path(env).write_bytes(b"{")
        else:
            source_path(env).write_bytes(b'{"schema_version": 2, "entries": []}')
        sent = len(server.requests)
        assert env.collect(server.route, now=seconds(120))[0] == 1
        assert len(server.requests) == sent + (0 if limited else 1)
        assert_discarded(env)
        assert source_identity.matches(env.directory, server.url, SENTINEL)


@pytest.mark.parametrize("problem", ["missing", "invalid", "unavailable"])
def test_key_problem_discards_nothing(env, problem):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
        first, identity = env.snapshot(), source_path(env).read_bytes()
        env.probe(problem == "missing")
        if problem == "invalid":
            env.monkeypatch.setenv("METREO_OPENCODE_GO_API_KEY", "com espaço")
        else:
            env.tool.setup(code=1, stderr=b"" if problem == "missing" else b"x")
        assert env.collect(server.route, now=seconds(60))[0] == 1
    assert reading(env.snapshot()) == reading(first)
    assert source_path(env).read_bytes() == identity


def test_interruption_between_the_discard_and_the_source_is_detected_again(env):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
        identity = source_path(env).read_bytes()
        env.stored_key(OTHER_KEY)

        def interrupt(*args):
            raise cli._Interrupt(signal.SIGTERM)

        with env.monkeypatch.context() as patch:
            patch.setattr(source_identity, "record", interrupt)
            assert env.collect(server.route, now=seconds(60))[0] == 143
        assert_discarded(env)
        assert source_path(env).read_bytes() == identity
        server.responder = json_responder(status=500)
        assert env.collect(server.route, now=seconds(120))[0] == 1
    assert_discarded(env)
    assert source_identity.matches(env.directory, server.url, OTHER_KEY)


@pytest.mark.parametrize("limited", [False, True], ids=["livre", "em-cooldown"])
@pytest.mark.parametrize("failing", ["leitura", "snapshot", "source"])
def test_system_error_on_the_identity_stops_before_the_request(env, failing, limited):
    env.stored_key()
    with FakeServer(json_responder()) as server:
        env.collect(server.route)
        if limited:
            server.responder = too_many
            env.collect(server.route, now=seconds(60))
        env.stored_key(OTHER_KEY)
        snapshot = env.snapshot_path.read_bytes()
        identity = source_path(env).read_bytes()
        sent = len(server.requests)

        def denied(*args, **kwargs):
            raise PermissionError

        with env.monkeypatch.context() as patch:
            if failing == "leitura":
                patch.setattr(source_identity, "read_entries", denied)
            elif failing == "snapshot":
                patch.setattr(cli, "save_snapshot", denied)
            else:
                patch.setattr(source_identity, "write_entries", denied)
            assert env.collect(server.route, now=seconds(120)) == (1, "", STATE_ERROR)
        assert len(server.requests) == sent
        assert source_path(env).read_bytes() == identity
        if failing == "source":
            assert_discarded(env)
        else:
            assert env.snapshot_path.read_bytes() == snapshot
        env.collect(server.route, now=seconds(180))
    assert source_identity.matches(env.directory, server.url, OTHER_KEY)


def test_key_stays_out_of_the_cooldown_and_source_files(env):
    env.stored_key()
    outputs: list[str] = []

    def echo_429(handler: Handler) -> None:
        handler.send(429, json.dumps({"erro": SENTINEL}).encode(), {"X-Eco": SENTINEL})

    with FakeServer(echo_429) as server:
        outputs.extend(env.collect(server.route, now=T0)[1:])
        outputs.extend(env.collect(server.route, now=seconds(1))[1:])
    assert cooldown_path(env).exists() and source_path(env).exists()
    assert SENTINEL not in files_text(env.directory) + "".join(outputs)
    assert all(SENTINEL not in " ".join(call["argv"]) for call in env.tool.calls())

    first = json.loads(source_path(env).read_text())["entries"][0]["fingerprint"]
    env.monkeypatch.setenv("XDG_STATE_HOME", str(env.root / "outro"))
    directory = env.root / "outro" / "metreo" / "opencode_go"
    directory.mkdir(parents=True)
    source_identity.record(directory, server.url, SENTINEL)
    second = json.loads((directory / "source.json").read_text())["entries"][0]["fingerprint"]
    assert first != second


def test_new_files_are_private_and_drop_leftovers(env):
    env.stored_key()
    env.directory.mkdir(parents=True)
    leftovers = [env.directory / f".metreo-{name}-tmp-morto" for name in ("cooldown", "source")]
    for leftover in leftovers:
        leftover.write_text("x")
    previous = os.umask(0)
    try:
        with FakeServer(too_many) as server:
            env.collect(server.route)
    finally:
        os.umask(previous)
    for path in (cooldown_path(env), source_path(env)):
        assert path.stat().st_mode & 0o777 == 0o600
    assert not any(leftover.exists() for leftover in leftovers)

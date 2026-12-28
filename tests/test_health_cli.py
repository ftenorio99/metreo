"""Comando `metreo health collect` e o cache da saúde dos provedores (issue #14)."""

import ast
import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

from metreo.collectors import provider_status
from metreo.core import serialization
from metreo.core.provider_health import HealthState, Provider, QueryResult
from metreo.core.snapshot import FailureReason, Harness
from metreo.interfaces.cli import health
from metreo.interfaces.cli.main import main
from metreo.storage import cooldown, files, provider_health
from metreo.storage.snapshots import ReadError
from opencode_fakes import clear_proxies
from provider_fakes import NOW, StatusServer, statuspage_incident

SRC = Path(__file__).resolve().parent.parent / "src" / "metreo"
TESTS = Path(__file__).resolve().parent


@pytest.fixture(autouse=True)
def environment(monkeypatch, tmp_path):
    clear_proxies(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))


@pytest.fixture
def server(monkeypatch):
    with StatusServer() as running:
        monkeypatch.setattr(provider_status, "SOURCES", running.sources)
        # O relógio real envelheceria a amostra do OpenCode.
        running.bodies["/opencode/0"]["updatedAt"] = int(time.time() * 1000)
        yield running


def state() -> Path:
    return files.state_dir()


def path_of(provider: Provider) -> Path:
    return provider_health.directory(state(), provider) / "health.json"


def stored(provider: Provider):
    return provider_health.load(state(), provider)


def run(capsys, *args: str) -> tuple[int, str]:
    capsys.readouterr()
    code = main(["health", "collect", *args])
    captured = capsys.readouterr()
    assert captured.out == ""
    return code, captured.err


def at(moment, server, provider="opencode", force=False) -> int:
    return health.collect(provider, force, now=lambda: moment, sources=server.sources)


def test_ca20_collects_every_source_or_one(server, capsys):
    assert run(capsys) == (0, "")
    assert server.paths() == [
        "/anthropic/0",
        "/anthropic/1",
        "/openai/0",
        "/openai/1",
        "/opencode/0",
    ]
    for provider in (Provider.ANTHROPIC, Provider.OPENAI, Provider.OPENCODE):
        assert stored(provider).result is QueryResult.OK
        assert stored(provider).state is HealthState.OPERATIONAL

    server.requests.clear()
    assert run(capsys, "--provider", "opencode", "--force") == (0, "")
    assert server.paths() == ["/opencode/0"]


def test_ca20_unknown_provider_is_a_usage_error(server, capsys):
    code, err = run(capsys, "--provider", "sk-segredo")
    assert code == 2
    assert "sk-segredo" not in err
    assert server.requests == []
    assert main(["health"]) == 2
    assert "falta uma ação" in capsys.readouterr().err


def test_ca11_failure_keeps_the_last_valid_reading(server, capsys):
    server.bodies["/anthropic/1"]["incidents"] = [statuspage_incident()]
    server.bodies["/anthropic/0"]["components"][0]["status"] = "partial_outage"
    assert run(capsys, "--provider", "anthropic")[0] == 0
    before = stored(Provider.ANTHROPIC)

    server.statuses["/anthropic/0"] = 503
    code, err = run(capsys, "--provider", "anthropic", "--force")
    after = stored(Provider.ANTHROPIC)
    assert (code, err) == (1, "health: anthropic: falha na consulta (http_error)\n")
    assert (after.result, after.failure_reason) == (QueryResult.FAILED, FailureReason.HTTP_ERROR)
    assert after.last_attempt_at > before.last_attempt_at
    assert (after.state, after.incidents, after.last_success_at) == (
        HealthState.PARTIAL_OUTAGE,
        before.incidents,
        before.last_success_at,
    )


def test_ca11_failure_without_previous_reading_is_unknown(server, capsys):
    server.statuses["/opencode/0"] = 500
    assert run(capsys, "--provider", "opencode")[0] == 1
    record = stored(Provider.OPENCODE)
    assert record.state is HealthState.UNKNOWN
    assert record.last_success_at is None


def test_ca13_one_failed_request_discards_the_whole_reading(server, capsys):
    assert run(capsys, "--provider", "openai")[0] == 0
    server.bodies["/openai/0"]["components"][0]["status"] = "major_outage"
    server.statuses["/openai/1"] = 500
    assert run(capsys, "--provider", "openai", "--force")[0] == 1
    record = stored(Provider.OPENAI)
    assert (record.result, record.state) == (QueryResult.FAILED, HealthState.OPERATIONAL)


def test_ca14_google_has_no_source_file_or_request(server, capsys):
    code, err = run(capsys, "--provider", "google")
    assert code == 0 and "no_source" in err
    assert server.requests == []
    assert not (state() / "provider_health" / "google").exists()
    record = provider_health.read_all(state())[Provider.GOOGLE].health
    assert (record.result, record.state) == (QueryResult.NO_SOURCE, HealthState.UNKNOWN)


def test_ca15_quota_state_is_untouched(server, capsys):
    quota = {}
    for harness in Harness:
        directory = state() / harness.value
        directory.mkdir(parents=True)
        target = directory / "snapshot.json"
        target.write_bytes(b"franquia-intocada")
        quota[target] = target.stat().st_mtime_ns

    assert run(capsys)[0] == 0
    for target, mtime in quota.items():
        assert list(target.parent.iterdir()) == [target]
        assert (target.read_bytes(), target.stat().st_mtime_ns) == (b"franquia-intocada", mtime)
    assert serialization.SCHEMA_VERSION == 1


def test_ca19_providers_are_saved_while_another_hangs(server, capsys):
    server.hanging.add("/anthropic/0")
    others = [path_of(Provider.OPENAI), path_of(Provider.OPENCODE)]
    seen = []

    def watch() -> None:
        deadline = time.monotonic() + 4  # menos que os 5 s do prazo do provedor parado
        while time.monotonic() < deadline:
            if all(path.exists() for path in others):
                seen.append(not path_of(Provider.ANTHROPIC).exists())
                break
            time.sleep(0.01)
        server.release.set()

    watcher = threading.Thread(target=watch)
    watcher.start()
    assert run(capsys)[0] == 1
    watcher.join()
    assert seen == [True]


def test_ca21_minimum_interval_after_success(server, capsys):
    assert at(NOW, server) == 0
    server.requests.clear()
    capsys.readouterr()
    assert at(NOW + timedelta(seconds=119), server) == 0
    assert server.requests == []
    assert capsys.readouterr().err == ""
    assert at(NOW + timedelta(seconds=119), server, force=True) == 0
    assert len(server.requests) == 1
    assert at(NOW + timedelta(seconds=119 + 120), server) == 0
    assert len(server.requests) == 2
    # Uma tentativa gravada no futuro não impede a consulta.
    assert at(NOW, server) == 0
    assert len(server.requests) == 3


def test_ca21_skip_after_failure_counts_as_failure(server, capsys):
    server.statuses["/opencode/0"] = 500
    assert at(NOW, server) == 1
    server.requests.clear()
    capsys.readouterr()
    assert at(NOW + timedelta(seconds=1), server) == 1
    assert "consulta pulada" in capsys.readouterr().err
    assert server.requests == []


def test_ca22_single_flight_per_provider(server, capsys):
    directory = provider_health.directory(state(), Provider.OPENCODE)
    files.ensure_private_dir(directory)
    with files.locked(directory / "collect.lock", time.monotonic()):
        code, err = run(capsys, "--force")
    assert code == 0
    assert err == "health: opencode: outra coleta já está em andamento\n"
    assert "/opencode/0" not in server.paths()
    assert stored(Provider.ANTHROPIC).result is QueryResult.OK
    assert stored(Provider.OPENAI).result is QueryResult.OK


def test_ca23_messages_carry_no_source_text(server, capsys):
    server.bodies["/opencode/0"] = {"erro": "texto-da-fonte"}
    code, err = run(capsys, "--provider", "opencode")
    assert (code, err) == (1, "health: opencode: falha na consulta (schema_drift)\n")


# Sem `with`: encerrar o servidor soltaria a requisição antes de o processo sair.
# `os.write`, e não `print`: com a trava do stdout presa pela thread, a saída abortaria.
_CHILD = """
import os
import sys
import threading
from provider_fakes import StatusServer
from metreo.interfaces.cli import health

server = StatusServer().__enter__()
server.hanging.add("/opencode/0")
threading.Thread(
    target=lambda: (server.arrived.wait(10), os.write(1, b"pronto\\n")), daemon=True
).start()
sys.exit(health.collect("opencode", True, sources=server.sources))
"""


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_ca23_signals_keep_the_previous_file(server, capsys, signum):
    assert run(capsys, "--provider", "opencode")[0] == 0
    before = path_of(Provider.OPENCODE).read_bytes()
    paths = [str(TESTS), str(SRC.parent), os.environ.get("PYTHONPATH", "")]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, paths))}
    process = subprocess.Popen(
        [sys.executable, "-c", _CHILD],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout.readline() == "pronto\n"
        process.send_signal(signum)
        _, err = process.communicate(timeout=10)
    finally:
        process.kill()
    assert process.returncode == 128 + signum
    assert err == "health: coleta interrompida\n"
    assert path_of(Provider.OPENCODE).read_bytes() == before


def test_ca24_location_version_and_permissions(server, capsys):
    previous = os.umask(0)
    try:
        assert run(capsys, "--provider", "opencode")[0] == 0
    finally:
        os.umask(previous)
    path = path_of(Provider.OPENCODE)
    assert path == state() / "provider_health" / "opencode" / "health.json"
    assert json.loads(path.read_text())["schema_version"] == 1
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    for directory in (path.parent, path.parent.parent, state()):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700


@pytest.mark.parametrize(
    "content",
    [b"{", b"[]", b'{"schema_version": 2}', b"\xff"],
    ids=["json", "lista", "versao", "utf8"],
)
def test_ca24_corrupt_file_is_preserved_without_a_request(server, capsys, content):
    path = path_of(Provider.OPENCODE)
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    code, err = run(capsys, "--force")
    assert code == 1 and "health: opencode:" in err and "(corrupt_state)" in err
    assert path.read_bytes() == content
    assert "/opencode/0" not in server.paths()
    assert stored(Provider.OPENAI).result is QueryResult.OK


def test_ca25_read_all_isolates_errors_without_network(server, capsys):
    assert run(capsys, "--provider", "anthropic")[0] == 0
    server.requests.clear()
    path_of(Provider.OPENAI).parent.mkdir(parents=True)
    path_of(Provider.OPENAI).write_bytes(b"{")
    path_of(Provider.OPENCODE).mkdir(parents=True)  # ler um diretório é erro do sistema

    reads = provider_health.read_all(state())
    assert list(reads) == list(Provider)
    assert reads[Provider.ANTHROPIC].health.result is QueryResult.OK
    assert reads[Provider.OPENAI].error is ReadError.CORRUPT_STATE
    assert reads[Provider.OPENCODE].error is ReadError.UNREADABLE
    path_of(Provider.OPENCODE).rmdir()
    absent = provider_health.read_all(state())[Provider.OPENCODE]
    assert absent.health is None and absent.error is None
    assert server.requests == []


def test_ca25_status_and_tui_do_not_query_health(server, capsys):
    """Nenhum dos dois consulta no próprio processo; a TUI só inicia o comando (issue #15)."""
    assert main(["status"]) == 0
    assert server.requests == []
    modules = [SRC / "interfaces" / "cli" / "status.py", *(SRC / "interfaces" / "tui").glob("*.py")]
    for module in modules:
        names = [
            alias.name
            for node in ast.walk(ast.parse(module.read_text(encoding="utf-8")))
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        ]
        assert not {"health", "provider_status", "fetch_health"} & set(names), module.name


def test_ca23_inaccessible_state_names_the_provider_and_the_reason(server, capsys):
    blocked = state() / "provider_health" / "opencode"
    blocked.parent.mkdir(parents=True)
    blocked.write_text("")
    code, err = run(capsys, "--provider", "opencode")
    assert code == 1 and "health: opencode:" in err and "(unreadable)" in err
    assert server.requests == []


# Issue #70: cooldown de 429 --------------------------------------------------------------


def adiada(provider: str, left: int) -> str:
    return (
        f"health: {provider}: consulta adiada: limite de requisições atingido (http_429); "
        f"nova tentativa em {left} s\n"
    )


def cooldown_of(provider: Provider) -> Path:
    return provider_health.directory(state(), provider) / "cooldown.json"


@pytest.mark.parametrize(
    ("provider", "size"),
    [("anthropic", 10), ("openai", 1_100_000), ("opencode", 10)],
)
def test_429_stops_the_provider_and_starts_the_cooldown(server, capsys, provider, size):
    server.statuses[f"/{provider}/0"] = 429
    server.bodies[f"/{provider}/0"] = {"x": "a" * size}
    code, err = run(capsys, "--provider", provider)
    assert (code, err) == (1, f"health: {provider}: falha na consulta (http_error)\n")
    assert server.paths() == [f"/{provider}/0"]
    assert cooldown_of(Provider(provider)).exists()
    assert stored(Provider(provider)).failure_reason is FailureReason.HTTP_ERROR


def test_429_on_the_second_request_also_starts_the_cooldown(server, capsys):
    server.statuses["/openai/1"] = 429
    assert run(capsys, "--provider", "openai")[0] == 1
    assert cooldown_of(Provider.OPENAI).exists()


@pytest.mark.parametrize("status", [302, 401, 403, 404, 500, 503])
def test_other_statuses_do_not_start_a_cooldown(server, capsys, status):
    server.statuses["/opencode/0"] = status
    assert run(capsys, "--provider", "opencode")[0] == 1
    assert not cooldown_of(Provider.OPENCODE).exists()


def test_cooldown_lasts_300_seconds_and_keeps_the_record(server, capsys):
    server.bodies["/anthropic/1"]["incidents"] = [statuspage_incident()]
    server.bodies["/anthropic/0"]["components"][0]["status"] = "partial_outage"
    assert at(NOW, server, "anthropic") == 0
    valid = stored(Provider.ANTHROPIC)

    server.statuses["/anthropic/0"] = 429
    start = NOW + timedelta(seconds=200)
    assert at(start, server, "anthropic") == 1
    limited = stored(Provider.ANTHROPIC)
    assert limited.result is QueryResult.FAILED
    assert (limited.state, limited.incidents, limited.last_success_at) == (
        valid.state,
        valid.incidents,
        valid.last_success_at,
    )

    del server.statuses["/anthropic/0"]
    server.requests.clear()
    content = path_of(Provider.ANTHROPIC).read_bytes()
    capsys.readouterr()
    for moment, left in ((0, 300), (0.5, 300), (299, 1)):
        for force in (False, True):
            assert at(start + timedelta(seconds=moment), server, "anthropic", force) == 1
            assert capsys.readouterr().err == adiada("anthropic", left)
    assert server.requests == []
    assert path_of(Provider.ANTHROPIC).read_bytes() == content

    assert at(start + timedelta(seconds=300), server, "anthropic") == 0
    assert stored(Provider.ANTHROPIC).result is QueryResult.OK
    assert len(server.requests) == 2


def test_429_without_a_previous_reading_is_unknown(server, capsys):
    server.statuses["/opencode/0"] = 429
    assert run(capsys, "--provider", "opencode")[0] == 1
    assert stored(Provider.OPENCODE).state is HealthState.UNKNOWN


def test_cooldown_of_one_provider_does_not_stop_the_others(server, capsys):
    server.statuses["/anthropic/0"] = 429
    assert run(capsys, "--provider", "anthropic")[0] == 1
    content = path_of(Provider.ANTHROPIC).read_bytes()
    server.requests.clear()

    code, err = run(capsys, "--force")
    assert (code, err.startswith("health: anthropic: consulta adiada")) == (1, True)
    assert server.paths() == ["/openai/0", "/openai/1", "/opencode/0"]
    assert path_of(Provider.ANTHROPIC).read_bytes() == content
    assert stored(Provider.OPENAI).result is QueryResult.OK


def test_cooldown_of_another_endpoint_does_not_apply(server, capsys):
    directory = provider_health.directory(state(), Provider.OPENCODE)
    files.ensure_private_dir(directory)
    cooldown.start(directory, ("https://outro.invalid/",), NOW)
    assert at(NOW, server) == 0
    assert len(server.requests) == 1


def test_invalid_cooldown_is_ignored_and_replaced(server, capsys):
    directory = provider_health.directory(state(), Provider.OPENCODE)
    files.ensure_private_dir(directory)
    cooldown_of(Provider.OPENCODE).write_bytes(b"{")
    server.statuses["/opencode/0"] = 429
    assert at(NOW, server) == 1
    assert len(server.requests) == 1
    assert cooldown.active_until(directory, server.source(Provider.OPENCODE).urls, NOW)


def test_unreadable_cooldown_exits_1_without_a_request(server, capsys):
    cooldown_of(Provider.OPENCODE).mkdir(parents=True)
    code, err = run(capsys, "--provider", "opencode")
    assert code == 1
    assert err == "health: opencode: não foi possível acessar o estado do METREO (unreadable)\n"
    assert server.requests == []


def test_unwritable_cooldown_exits_1_with_the_state_message(server, capsys, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(cooldown, "write_entries", denied)
    server.statuses["/opencode/0"] = 429
    code, err = run(capsys, "--provider", "opencode")
    assert code == 1
    assert err == "health: opencode: não foi possível acessar o estado do METREO (unreadable)\n"
    assert stored(Provider.OPENCODE).failure_reason is FailureReason.HTTP_ERROR

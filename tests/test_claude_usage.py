"""`metreo claude collect`: consulta de uso sem sessão aberta (issue #86, CA9 a CA18)."""

import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from claude_fake import FakeClaude, answering, usage, window
from codex_fake import wait_gone
from metreo.collectors import claude_code, claude_usage
from metreo.collectors.claude_code import CaptureState, apply_capture, apply_usage, build_result
from metreo.collectors.claude_usage import (
    CLAUDE_ARGS,
    ClaudeFailure,
    UsageRead,
    WindowUsage,
    child_env,
    find_claude,
    parse_usage,
)
from metreo.core.snapshot import CollectorStatus, FailureReason
from metreo.interfaces.cli import claude
from metreo.interfaces.cli.main import main
from metreo.storage import files

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def fake(sandbox, monkeypatch) -> FakeClaude:
    fake = FakeClaude(sandbox.root / "bin", answering(usage()))
    monkeypatch.setenv("PATH", f"{sandbox.root / 'bin'}:{os.environ['PATH']}")
    return fake


def collect(sandbox, *options: str) -> int:
    sandbox.capsys.readouterr()
    code = main(["claude", "collect", *options])
    captured = sandbox.capsys.readouterr()
    sandbox.output = captured.out + captured.err
    return code


def stored(sandbox) -> CaptureState:
    return claude_code.parse_state(sandbox.capture.read_bytes())


def snapshot(sandbox) -> dict:
    return json.loads(sandbox.snapshot.read_text(encoding="utf-8"))


def remaining(sandbox) -> dict[str, float]:
    found = snapshot(sandbox)["metrics"]
    return {m["window"]: m["remaining_percent"] for m in found}


def age_capture(sandbox, seconds: float) -> None:
    """Envelhece a captura, como se `seconds` tivessem passado."""
    delta = timedelta(seconds=seconds)
    document = json.loads(sandbox.capture.read_bytes())
    for found in document["windows"].values():
        found["captured_at"] = (datetime.fromisoformat(found["captured_at"]) - delta).isoformat()
    for name in ("attempted_at", "succeeded_at"):
        if document["usage"][name] is not None:
            moment = datetime.fromisoformat(document["usage"][name]) - delta
            document["usage"][name] = moment.isoformat()
    sandbox.capture.write_text(json.dumps(document))


# CA9


@pytest.mark.parametrize("installed", [False, True])
def test_collect_updates_both_windows_with_or_without_install(sandbox, fake, installed) -> None:
    if installed:
        sandbox.install()
    assert collect(sandbox) == 0, sandbox.output
    assert snapshot(sandbox)["status"] == "ok"
    assert remaining(sandbox) == {"5h": 75.0, "7d": 90.0}


@pytest.mark.parametrize("missing", [{}, {"seven_day": None}])
def test_missing_or_null_window_keeps_the_stored_one(sandbox, fake, missing) -> None:
    assert collect(sandbox) == 0
    limits = {"five_hour": window(40), **missing}
    fake.write(answering({"rate_limits_available": True, "rate_limits": limits}))
    assert collect(sandbox, "--force") == 0
    assert remaining(sandbox) == {"5h": 60.0, "7d": 90.0}


def test_response_with_the_known_envelope_is_read() -> None:
    fixture = Path(__file__).parent / "fixtures" / "claude_usage.json"
    read = parse_usage(json.loads(fixture.read_text(encoding="utf-8")), NOW)
    assert {name: w.used_percentage for name, w in read.windows.items()} == {
        "five_hour": 37.0,
        "seven_day": 12.5,
    }
    assert read.windows["five_hour"].resets_at == (NOW + timedelta(hours=5)).timestamp()


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        ({"rate_limits_available": False, "rate_limits": None}, FailureReason.AUTH_ERROR),
        ({"rate_limits_available": True, "rate_limits": None}, FailureReason.PROCESS_ERROR),
        ({"rate_limits_available": True, "rate_limits": {}}, FailureReason.SCHEMA_DRIFT),
        ({"rate_limits_available": "sim", "rate_limits": None}, FailureReason.SCHEMA_DRIFT),
        ({"rate_limits": None}, FailureReason.SCHEMA_DRIFT),
        (usage(five=window("40")), FailureReason.SCHEMA_DRIFT),
        (usage(five=window(101)), FailureReason.INVALID_RESPONSE),
        (usage(five=window(-1)), FailureReason.INVALID_RESPONSE),
        (usage(five=window(1, "amanhã")), FailureReason.INVALID_RESPONSE),
    ],
)
def test_response_reasons(response, reason) -> None:
    """CA9 e CA15."""
    with pytest.raises(ClaudeFailure) as caught:
        parse_usage(response, NOW)
    assert caught.value.reason is reason


# CA11


@pytest.mark.parametrize(
    ("body", "interval"),
    [(answering(usage()), 90), ("sys.exit(1)", 300)],
)
def test_interval_counts_from_the_last_attempt(sandbox, fake, body, interval) -> None:
    fake.write(body)
    first = collect(sandbox)
    document = json.loads(sandbox.capture.read_bytes())
    attempted = datetime.fromisoformat(document["usage"]["attempted_at"])

    def move(seconds: float) -> None:
        document["usage"]["attempted_at"] = (attempted - timedelta(seconds=seconds)).isoformat()
        sandbox.capture.write_text(json.dumps(document))

    move(interval - 5)
    assert collect(sandbox) == first
    assert fake.runs == 1
    assert collect(sandbox, "--force") == first
    assert fake.runs == 2
    move(interval + 1)
    collect(sandbox)
    assert fake.runs == 3
    # Um horário no futuro não bloqueia.
    move(-3600)
    collect(sandbox)
    assert fake.runs == 4


def test_only_one_query_at_a_time_even_with_force(sandbox, fake) -> None:
    directory = sandbox.state / "claude_code"
    files.ensure_private_dir(sandbox.state)
    files.ensure_private_dir(directory)
    with files.locked(directory / "collect.lock", time.monotonic()):
        assert collect(sandbox, "--force") == 0
    assert "em andamento" in sandbox.output
    assert fake.runs == 0


# CA10


def test_a_signal_ends_the_query_and_the_claude_process(sandbox, fake) -> None:
    fake.write("signal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)")
    child = subprocess.Popen(
        [sys.executable, "-m", "metreo", "claude", "collect"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 20
    while not fake.runs and time.monotonic() < deadline:
        time.sleep(0.05)
    started = time.monotonic()
    child.send_signal(signal.SIGTERM)
    assert child.wait(10) == 128 + signal.SIGTERM
    assert time.monotonic() - started < 6
    assert wait_gone([fake.records("start")[0]["pid"]])


# CA12


def test_only_initialize_and_get_usage_with_the_exact_arguments(sandbox, fake) -> None:
    body = (
        "request = {'type': 'control_request', 'request_id': 'p1',\n"
        "           'request': {'subtype': 'can_use_tool'}}\n"
        f"first = recv()\nsend(request)\nanswer(first, {{}})\nrecv()\nanswer(recv(), {usage()!r})\n"
        "wait_eof()"
    )
    fake.write(body)
    assert collect(sandbox) == 0, sandbox.output
    received = fake.records("recv")
    requests = [m["request"] for m in received if m["type"] == "control_request"]
    assert requests == [
        {"subtype": "initialize"},
        {"subtype": "get_usage", "skip_behaviors": True},
    ]
    assert not any(m["type"] == "user" for m in received)
    (refusal,) = [m["response"] for m in received if m["type"] == "control_response"]
    assert (refusal["subtype"], refusal["request_id"]) == ("error", "p1")
    (start,) = fake.records("start")
    assert tuple(start["argv"]) == CLAUDE_ARGS
    assert CLAUDE_ARGS == (
        *("-p", "--input-format", "stream-json", "--output-format", "stream-json"),
        *("--verbose", "--safe-mode", "--setting-sources", "", "--strict-mcp-config"),
        *("--tools", "", "--no-session-persistence"),
    )
    assert start["cwd"] == str(sandbox.state / "claude_code")


# A lista da spec, por extenso: comparar com a constante do código não provaria nada.
ALLOWED_ENV = (
    *("PATH", "HOME", "USER", "LOGNAME", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ"),
    *("TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"),
    *("DBUS_SESSION_BUS_ADDRESS", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS"),
    *("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"),
    *("http_proxy", "https_proxy", "no_proxy", "all_proxy"),
)


def test_child_environment_is_exactly_the_allowed_one(tmp_path) -> None:
    allowed = {name: f"valor-{name}" for name in ALLOWED_ENV} | {"HOME": str(tmp_path)}
    others = (
        *("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL"),
        *("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "METREO_OPENCODE_GO_API_KEY"),
        *("AWS_PROFILE", "NODE_OPTIONS", "LD_PRELOAD", "PYTHONPATH", "XDG_STATE_HOME"),
    )
    environ = allowed | dict.fromkeys(others, "fora") | {"DISABLE_AUTOUPDATER": "0"}
    profile = os.path.realpath(tmp_path / ".claude")
    assert child_env(environ, profile) == allowed | {"DISABLE_AUTOUPDATER": "1"}
    # Uma variável ausente não é criada.
    assert child_env({"HOME": str(tmp_path)}, profile) == {
        "HOME": str(tmp_path),
        "DISABLE_AUTOUPDATER": "1",
    }


def test_secrets_never_reach_the_claude_process(sandbox, fake, monkeypatch) -> None:
    forbidden = (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "METREO_OPENCODE_GO_API_KEY",
    )
    for name in forbidden:
        monkeypatch.setenv(name, "segredo")
    monkeypatch.setenv("https_proxy", "http://proxy.invalid")
    assert collect(sandbox) == 0
    env = fake.records("start")[0]["env"]
    assert not set(forbidden) & set(env)
    # O Python do falso pode criar `LC_CTYPE` ao iniciar.
    assert set(env) - {"LC_CTYPE"} <= {*ALLOWED_ENV, "DISABLE_AUTOUPDATER", "CLAUDE_CONFIG_DIR"}
    assert env["DISABLE_AUTOUPDATER"] == "1"
    assert env["https_proxy"] == "http://proxy.invalid"


def test_config_dir_variable_follows_the_profile(tmp_path) -> None:
    home = tmp_path / "home"
    default = os.path.realpath(home / ".claude")
    other = os.path.realpath(tmp_path / "outro")
    base = {"HOME": str(home)}
    assert "CLAUDE_CONFIG_DIR" not in child_env(base, default)
    assert child_env(base, other)["CLAUDE_CONFIG_DIR"] == other
    pointing = base | {"CLAUDE_CONFIG_DIR": f"{other}/"}
    assert child_env(pointing, other)["CLAUDE_CONFIG_DIR"] == f"{other}/"
    assert "CLAUDE_CONFIG_DIR" not in child_env(pointing, default)


# CA13


_opened: list[str] | None = None


def _record_open(event: str, args: tuple) -> None:
    if event == "open" and _opened is not None:
        _opened.append(os.fsdecode(args[0]) if isinstance(args[0], (str, bytes)) else "")


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    """Caminhos que este processo tenta abrir, mesmo que o erro seja engolido."""
    found: list[str] = []
    # Um gancho de auditoria não pode ser removido: fora do teste, ele não faz nada.
    if not getattr(_record_open, "installed", False):
        sys.addaudithook(_record_open)
        _record_open.installed = True
    monkeypatch.setattr(sys.modules[__name__], "_opened", found)
    return found


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (answering(usage(extra="SENTINELA-resposta")), None),
        (
            "print('SENTINELA-texto', file=sys.stderr)\nprint('SENTINELA-saida')",
            "invalid_response",
        ),
        (
            "recv()\nsend({'type': 'control_response', 'response': {'subtype': 'error',\n"
            "      'request_id': 'metreo-initialize', 'error': 'SENTINELA-erro'}})",
            "process_error",
        ),
    ],
)
def test_credentials_are_not_read_and_no_process_text_is_kept(
    sandbox, fake, opened, body, reason
) -> None:
    credentials = sandbox.config / ".credentials.json"
    credentials.write_text('{"token": "SENTINELA-credencial"}')
    credentials.chmod(0)
    fake.write(body)
    opened.clear()  # a criação acima também é uma abertura
    assert collect(sandbox) == (0 if reason is None else 1), sandbox.output
    assert snapshot(sandbox)["failure_reason"] == reason
    assert any(path.startswith(str(sandbox.state)) for path in opened)  # o gancho vê as aberturas
    assert not [path for path in opened if path.endswith(".credentials.json")]
    assert "SENTINELA" not in sandbox.output
    for path in sandbox.state.rglob("*"):
        if path.is_file():
            assert b"SENTINELA" not in path.read_bytes(), path


# CA14


def statusline(state, used, seconds, duration):
    data = {
        "session_id": "s",
        "cost": {"total_api_duration_ms": duration},
        "rate_limits": {"five_hour": {"used_percentage": used}},
    }
    moment = NOW + timedelta(seconds=seconds)
    return apply_capture(state, json.dumps(data).encode(), "/config", moment, moment) or state


def queried(state, used, seconds):
    moment = NOW + timedelta(seconds=seconds)
    read = UsageRead({"five_hour": WindowUsage(used, None)}, moment)
    return apply_usage(state, moment, read)


def test_the_most_recent_reading_of_each_window_wins() -> None:
    state = statusline(statusline(None, 10, 0, 1), 20, 1, 2)
    state = queried(state, 30, 5)
    assert state.windows["five_hour"].used_percentage == 30
    # A execução sem leitura nova não devolve o valor velho.
    state = statusline(state, 20, 6, 2)
    assert state.windows["five_hour"].used_percentage == 30
    state = statusline(state, 40, 7, 3)
    assert state.windows["five_hour"].used_percentage == 40
    # Uma resposta anterior à captura não a substitui.
    assert queried(state, 50, 6).windows["five_hour"].used_percentage == 40


def test_statusline_captures_while_a_query_is_running(sandbox, fake) -> None:
    """CA15: a consulta não segura a trava que a `statusLine` espera por só 0,2 s."""
    lock = str(sandbox.state / "claude_code" / "capture.lock")
    probe = (
        "import fcntl\n"
        f"with open({lock!r}, 'a') as handle:\n"
        "    try:\n"
        "        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "        record('lock', 'livre')\n"
        "    except OSError:\n"
        "        record('lock', 'presa')\n"
    )
    fake.write(probe + answering(usage()))
    assert collect(sandbox) == 0, sandbox.output
    assert fake.records("lock") == ["livre"]


# CA15 e CA16


def status_after(state, seconds):
    result = build_result(state, True, NOW + timedelta(seconds=seconds), 0)
    return result.status, result.failure_reason


def failed_query(state, seconds, reason=FailureReason.TIMEOUT):
    return apply_usage(state, NOW + timedelta(seconds=seconds), failure=reason)


def test_failed_query_keeps_the_state_while_a_reading_is_recent() -> None:
    state = failed_query(queried(CaptureState("/config"), 30, 0), 10)
    assert status_after(state, 10) == (CollectorStatus.OK, None)
    assert status_after(state, 180) == (CollectorStatus.OK, None)
    assert status_after(state, 181) == (CollectorStatus.FAILED, FailureReason.TIMEOUT)
    assert state.windows["five_hour"].used_percentage == 30
    assert state.windows["five_hour"].captured_at == NOW
    # Uma captura boa da statusline volta o estado para `ok`.
    state = statusline(statusline(state, 40, 200, 1), 41, 201, 2)
    assert status_after(state, 202) == (CollectorStatus.OK, None)


def test_statusline_failure_waits_while_the_last_good_query_is_recent() -> None:
    """CA16."""
    state = queried(CaptureState("/config"), 30, 0)
    state = apply_capture(state, b"nada", "/config", NOW, NOW + timedelta(seconds=10))
    assert status_after(state, 180) == (CollectorStatus.OK, None)
    assert status_after(state, 181) == (CollectorStatus.FAILED, FailureReason.INVALID_RESPONSE)


@pytest.mark.parametrize("names", [["five_hour"], ["five_hour", "seven_day"]])
def test_invalid_statusline_percentage_waits_while_the_last_good_query_is_recent(names) -> None:
    """CA16: o percentual fora da faixa não passa por `failure`."""
    both = {"five_hour": WindowUsage(30, None), "seven_day": WindowUsage(10, None)}
    state = apply_usage(CaptureState("/config"), NOW, UsageRead(both, NOW))
    for seconds, used in ((5, 20), (10, 150)):
        limits = {name: {"used_percentage": used} for name in names}
        raw = {
            "session_id": "s",
            "cost": {"total_api_duration_ms": seconds},
            "rate_limits": limits,
        }
        moment = NOW + timedelta(seconds=seconds)
        # A primeira execução da sessão só é lembrada; a segunda traz a leitura nova.
        state = apply_capture(state, json.dumps(raw).encode(), "/config", moment, moment)
    assert all(state.windows[name].invalid for name in names)

    recent = build_result(state, True, NOW + timedelta(seconds=180), 0)
    assert recent.status is CollectorStatus.OK
    assert [metric.remaining_percent for metric in recent.metrics] == [70, 90]
    # Sem consulta boa recente, o percentual inválido volta a contar.
    late = build_result(state, True, NOW + timedelta(seconds=181), 0)
    if len(names) == 2:
        assert (late.status, late.failure_reason) == (
            CollectorStatus.FAILED,
            FailureReason.INVALID_RESPONSE,
        )
    else:
        assert [metric.remaining_percent for metric in late.metrics] == [None, 90]


def test_invalid_percentage_of_a_window_the_query_did_not_bring_still_counts() -> None:
    old = NOW - timedelta(seconds=60)
    windows = {"seven_day": claude_code.WindowState(10.0, None, old, invalid=True)}
    state = queried(CaptureState("/config", windows), 30, 0)
    result = build_result(state, True, NOW, 0)
    assert [metric.remaining_percent for metric in result.metrics] == [70, None]


def test_failure_keeps_the_last_value_and_becomes_failed_without_a_recent_one(
    sandbox, fake
) -> None:
    """CA15: integração."""
    assert collect(sandbox) == 0
    fake.write("sys.exit(1)")
    assert collect(sandbox, "--force") == 1
    assert "process_error" in sandbox.output
    assert snapshot(sandbox)["status"] == "ok"
    age_capture(sandbox, 200)
    # Um pulo depois que a leitura venceu atualiza o estado sem abrir o `claude`.
    assert collect(sandbox) == 1
    assert fake.runs == 2
    found = snapshot(sandbox)
    assert (found["status"], found["failure_reason"]) == ("failed", "process_error")
    assert remaining(sandbox) == {"5h": 75.0, "7d": 90.0}
    assert found["last_success_at"] is not None


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("time.sleep(60)", "timeout"),
        ("print('isto não é JSON', flush=True)\nwait_eof()", "invalid_response"),
        (answering({"rate_limits_available": False, "rate_limits": None}), "auth_error"),
    ],
)
def test_failures_of_the_process(sandbox, fake, monkeypatch, body, reason) -> None:
    """CA15."""
    monkeypatch.setattr(claude_usage, "TIMEOUT", 1.0)
    fake.write(body)
    assert collect(sandbox) == 1
    assert snapshot(sandbox)["failure_reason"] == reason


# CA17


def profile_of_the_run(fake) -> str | None:
    return fake.records("start")[-1]["env"].get("CLAUDE_CONFIG_DIR")


def test_registered_profile_wins_over_the_environment(sandbox, fake) -> None:
    registered = str(sandbox.switch_profile("registrado"))
    sandbox.install()
    sandbox.switch_profile("outro")
    assert collect(sandbox) == 0
    assert os.path.realpath(profile_of_the_run(fake)) == registered
    assert stored(sandbox).config_dir == registered


def test_readings_of_one_profile_never_show_as_another(sandbox, fake) -> None:
    assert collect(sandbox) == 0
    other = sandbox.switch_profile("outro")
    fake.write("sys.exit(1)")
    # O intervalo do perfil anterior não vale para este, e a leitura dele some.
    assert collect(sandbox) == 1
    assert stored(sandbox).config_dir == str(other)
    assert stored(sandbox).windows == {}
    assert snapshot(sandbox)["metrics"] == []


def test_install_discards_an_unregistered_capture_of_another_profile(sandbox, fake) -> None:
    assert collect(sandbox) == 0
    sandbox.switch_profile("outro")
    sandbox.install()
    assert not sandbox.capture.exists()
    assert not sandbox.snapshot.exists()


def test_registry_changed_during_the_query_discards_the_result(sandbox, fake) -> None:
    registry = json.dumps({"version": 1, "config_dir": "/outro"})
    directory = sandbox.state / "claude_code"
    change = f"open({str(directory / 'install.json')!r}, 'w').write({registry!r})\n"
    fake.write(change + answering(usage()))
    assert collect(sandbox) == 1
    assert "descartado" in sandbox.output
    assert not sandbox.capture.exists()
    assert not sandbox.snapshot.exists()


# CA18


def test_claude_is_searched_in_the_path_and_then_in_the_home(tmp_path) -> None:
    home = tmp_path / "home"
    places = [tmp_path / "bin", home / ".local/bin", home / ".claude/local"]
    for place in places:
        FakeClaude(place, "")
    environ = {"PATH": str(places[0]), "HOME": str(home)}
    for place in places:
        assert find_claude(environ) == str(place / "claude")
        (place / "claude").unlink()
    assert find_claude(environ) is None


def test_absent_claude_is_harness_not_found(sandbox, fake, monkeypatch) -> None:
    assert collect(sandbox) == 0
    fake.path.unlink()
    monkeypatch.setenv("PATH", str(sandbox.root / "bin"))
    assert collect(sandbox, "--force") == 1
    assert "não encontrado" in sandbox.output
    assert snapshot(sandbox)["status"] == "ok"
    age_capture(sandbox, 200)
    assert collect(sandbox, "--force") == 1
    assert snapshot(sandbox)["status"] == "absent"
    assert claude.INTERVAL.total_seconds() == 90
    assert claude.INTERVAL_AFTER_FAILURE.total_seconds() == 300

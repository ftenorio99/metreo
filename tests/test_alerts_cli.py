"""`metreo alerts` e a avaliação ao fim das coletas (issue #17)."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import pytest

from codex_fake import Fake
from metreo.core.alerts import ActiveAlert, AlertError, AlertEvent, AlertKind, AlertView
from metreo.core.presentation import format_local
from metreo.core.provider_health import Provider, ProviderIncident, Scope, Severity
from metreo.core.snapshot import Harness, QuotaIdentity, WindowKind
from metreo.interfaces.cli import alerts as cli
from metreo.interfaces.cli import antigravity, codex, health, opencode_go
from metreo.interfaces.cli.main import main
from metreo.storage import alert_settings, alerts, dedup, files, snapshots
from test_codex_cli import standard
from test_status_cli import metric, snapshot, tree

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
ACCOUNT = "acct-0123456789abcdef"
FORMATS = [[], ["--json"], ["--statusline"], ["--tmux"]]
COLLECTS = [
    (["codex", "collect"], codex),
    (["antigravity", "collect"], antigravity),
    (["opencode-go", "collect"], opencode_go),
    (["health", "collect"], health),
]


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "xdg" / "metreo"


@pytest.fixture
def evaluations(monkeypatch):
    """Conta as avaliações, sem deixar de fazê-las."""
    seen = []
    original = alerts.refresh

    def counting(*args):
        seen.append(None)
        return original(*args)

    monkeypatch.setattr(alerts, "refresh", counting)
    return seen


def seed(state, remaining=9.0, *, now=None, harness=Harness.CODEX_CLI, **options):
    """Grava uma leitura de agora, com um horário de renovação à frente."""
    now = (now or datetime.now(UTC)).replace(microsecond=0)
    directory = state / harness.value
    files.ensure_private_dir(directory)
    reading = metric(harness, remaining, now=now, account=ACCOUNT, **options)
    snapshots.save_snapshot(directory / "snapshot.json", snapshot(harness, reading, now=now))


def run(capsys, *argv):
    capsys.readouterr()
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def document(capsys):
    code, out, err = run(capsys, "alerts", "--json")
    assert (code, err) == (0, "")
    return json.loads(out)


def kinds(items):
    return [item["kind"] for item in items]


def test_tests_never_reach_the_real_vault(fake_vault):
    """CA22."""
    assert shutil.which("secret-tool") == str(fake_vault / "secret-tool")
    assert os.environ["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={fake_vault}/no-bus"


# --- quando avaliar ----------------------------------------------------------------------


@pytest.mark.parametrize(("argv", "module"), COLLECTS)
@pytest.mark.parametrize(("code", "expected"), [(0, 1), (1, 1), (2, 0), (130, 0), (143, 0)])
def test_each_collection_evaluates_once_after_exit_0_or_1(
    monkeypatch, evaluations, argv, module, code, expected
):
    """CA1."""
    monkeypatch.setattr(module, "collect", lambda *args: code)
    assert main(argv) == code
    assert len(evaluations) == expected


def test_failed_skipped_and_concurrent_collections_evaluate_too(
    state, tmp_path, monkeypatch, capsys, evaluations, fake_vault
):
    """CA1: coleta que falhou, foi pulada pelo intervalo ou já estava em andamento."""
    monkeypatch.setenv("PATH", str(fake_vault))
    assert run(capsys, "codex", "collect")[0] == 1
    assert run(capsys, "codex", "collect")[0] == 1  # pulada: a anterior não achou o codex
    directory = state / "codex_cli"
    with files.locked(directory / "collect.lock", time.monotonic()):
        code, _, err = run(capsys, "codex", "collect")
    assert code == 0
    assert "outra coleta já está em andamento" in err
    assert len(evaluations) == 3
    assert run(capsys, "codex", "collect", "--codex", str(tmp_path / "nada"))[0] == 2
    assert len(evaluations) == 3


def test_evaluation_starts_after_the_write_and_the_lock(
    state, tmp_path, monkeypatch, capsys, fake_vault
):
    """CA2: snapshot gravado, `collect.lock` solta, código mantido e nada no stderr."""
    Fake(tmp_path / "bin", standard())
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{fake_vault}:/usr/bin:/bin")
    monkeypatch.chdir(tmp_path)
    original = alerts.refresh
    seen = []

    def checking(*args):
        with files.locked(state / "codex_cli" / "collect.lock", time.monotonic()):
            seen.append((state / "codex_cli" / "snapshot.json").exists())
        return original(*args)

    monkeypatch.setattr(alerts, "refresh", checking)
    assert run(capsys, "codex", "collect") == (0, "", "")
    assert seen == [True]
    assert (state / "alerts" / "quota.json").exists()


@pytest.mark.parametrize("code", [0, 1])
def test_each_failed_domain_gets_one_line_and_the_code_is_kept(monkeypatch, capsys, code):
    """CA2."""
    view = AlertView(quota_error=AlertError.KEY_UNAVAILABLE, incident_error=AlertError.LOCK_TIMEOUT)
    monkeypatch.setattr(alerts, "refresh", lambda *args: view)
    assert cli.after_collect(code) == code
    assert capsys.readouterr().err == (
        "alertas: franquias não avaliados (key_unavailable)\n"
        "alertas: incidentes não avaliados (lock_timeout)\n"
    )


@pytest.mark.parametrize(
    ("signum", "expected"), [(signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)]
)
def test_signal_during_the_evaluation_ends_without_leftovers(state, tmp_path, signum, expected):
    """CA3."""
    binaries = tmp_path / "bin"
    Fake(binaries, standard())
    pid_file = tmp_path / "vault.pid"
    tool = binaries / "secret-tool"
    tool.write_text(
        f"#!{sys.executable}\n"
        "import os, time\n"
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(30)\n"
    )
    tool.chmod(0o755)
    environ = dict(os.environ, PATH=f"{binaries}:/usr/bin:/bin")
    child = subprocess.Popen(
        [sys.executable, "-m", "metreo", "codex", "collect"],
        env=environ,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 20
    while not (pid_file.exists() and pid_file.read_text()):
        assert time.monotonic() < deadline
        time.sleep(0.01)
    stored = (state / "codex_cli" / "snapshot.json").read_bytes()
    child.send_signal(signum)
    out, err = child.communicate(timeout=20)
    assert child.returncode == expected
    assert b"Traceback" not in out + err
    assert (state / "codex_cli" / "snapshot.json").read_bytes() == stored
    assert not os.path.exists(f"/proc/{int(pid_file.read_text())}")


def test_queries_do_not_evaluate(state, monkeypatch, capsys, tmp_path):
    """CA4: `status`, `claude statusline` e `alerts` não avaliam; a TUI, em test_tui_alerts."""
    seed(state)
    called = []
    monkeypatch.setattr(alerts, "refresh", lambda *args: called.append(None))
    before = tree(tmp_path)

    def no_process(*args, **kwargs):
        raise AssertionError("o status não inicia processo")

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "Popen", no_process)
        for options in FORMATS:
            assert run(capsys, "status", *options)[0] == 0
    assert tree(tmp_path) == before
    run(capsys, "claude", "statusline", "--config-dir", str(tmp_path), "--state-dir", str(state))
    assert run(capsys, "alerts")[0] == 0
    assert called == []


# --- metreo alerts -----------------------------------------------------------------------


def identity(group="default", window="5h", resets_at=NOW):
    return QuotaIdentity(
        harness=Harness.CODEX_CLI,
        account=ACCOUNT,
        limit_group=group,
        window=window,
        window_kind=WindowKind.FIXED,
        window_duration=18000,
        resets_at=resets_at,
    )


def incident(title="Falha na API", severity=Severity.MINOR):
    return ProviderIncident(
        id="abc",
        title=title,
        severity=severity,
        scope=Scope.PROVIDER,
        started_at=NOW,
        updated_at=None,
        resolved_at=None,
        link="https://status.example/abc",
    )


def open_incident(severity, identifier="abc", data=None, current=True):
    return ActiveAlert(
        kind=AlertKind.INCIDENT_OPENED,
        current=current,
        provider=Provider.OPENAI,
        incident_id=identifier,
        severity=severity,
        incident=data,
    )


def quota(kind, current=True, group="default", with_identity=True, window="5h"):
    return ActiveAlert(
        kind=kind,
        current=current,
        harness=Harness.CODEX_CLI,
        window=window,
        identity=identity(group) if with_identity else None,
    )


def event(number, kind=AlertKind.QUOTA_CRITICAL, **fields):
    fields.setdefault("harness", Harness.CODEX_CLI)
    fields.setdefault("window", "5h")
    fields.setdefault("identity", identity())
    return AlertEvent(id=f"{number}" * 64, kind=kind, at=NOW + timedelta(hours=number), **fields)


def show(monkeypatch, capsys, view, *options):
    monkeypatch.setattr(alerts, "read", lambda clock: view)
    return run(capsys, "alerts", *options)


def test_text_lists_active_in_order_and_events_newest_first(monkeypatch, capsys):
    """CA5."""
    view = AlertView(
        active=(
            quota(AlertKind.PACE_DEFICIT, current=False),
            open_incident(Severity.MINOR, data=incident()),
            quota(AlertKind.QUOTA_CRITICAL, group="premium"),
            open_incident(Severity.CRITICAL, "xyz", incident("Queda", Severity.CRITICAL)),
            ActiveAlert(
                kind=AlertKind.BLOCKED,
                current=True,
                harness=Harness.CODEX_CLI,
                identity=identity("premium"),
            ),
        ),
        events=(event(1), event(2, AlertKind.WINDOW_RENEWED)),
    )
    code, out, err = show(monkeypatch, capsys, view)
    assert (code, err) == (0, "")
    assert out.splitlines() == [
        "Alertas ativos",
        "  bloqueio · Codex CLI",
        "  franquia crítica · Codex CLI · janela premium 5h",
        "  incidente · OpenAI · severidade crítica · Queda",
        "  incidente · OpenAI · severidade baixa · Falha na API",
        "  déficit de ritmo · Codex CLI · janela 5h · não confirmado pela leitura atual",
        "",
        "Eventos das últimas 24 h",
        f"  janela renovada · Codex CLI · janela 5h · em {format_local(NOW + timedelta(hours=2))}",
        f"  franquia crítica · Codex CLI · janela 5h · em {format_local(NOW + timedelta(hours=1))}",
    ]
    assert ACCOUNT not in out
    code, out, _ = show(monkeypatch, capsys, AlertView())
    assert (code, out) == (
        0,
        "Alertas ativos\n  nenhum alerta ativo\n\n"
        "Eventos das últimas 24 h\n  nenhum evento nas últimas 24 h\n",
    )


def test_unknown_identity_and_incident_are_not_invented(monkeypatch, capsys):
    """CA6."""
    view = AlertView(
        active=(
            quota(AlertKind.QUOTA_CRITICAL, with_identity=False),
            ActiveAlert(kind=AlertKind.BLOCKED, current=True, harness=Harness.CODEX_CLI),
            open_incident(Severity.MAJOR, "inc-9"),
        )
    )
    out = show(monkeypatch, capsys, view)[1]
    assert "  franquia crítica · Codex CLI · janela 5h\n" in out
    assert "  bloqueio · Codex CLI\n" in out
    assert "  incidente · OpenAI · severidade alta · id inc-9\n" in out
    assert "default" not in out


def test_json_has_every_key(monkeypatch, capsys):
    """CA7."""
    view = AlertView(
        active=(open_incident(Severity.MINOR), quota(AlertKind.QUOTA_CRITICAL, current=False)),
        events=(
            event(1),
            event(
                2,
                AlertKind.INCIDENT_OPENED,
                harness=None,
                window=None,
                identity=None,
                provider=Provider.OPENAI,
                incident_id="abc",
                severity=Severity.MINOR,
                incident=incident(),
            ),
        ),
    )
    code, out, err = show(monkeypatch, capsys, view, "--json")
    assert (code, err) == (0, "")
    found = json.loads(out)
    assert set(found) == {
        "format_version",
        "generated_at",
        "active",
        "events",
        "quota_error",
        "incident_error",
        "pace",
    }
    assert found["format_version"] == 1
    assert found["generated_at"].endswith("Z")
    assert found["quota_error"] is found["incident_error"] is None
    assert found["pace"] == {"deficit_threshold": None, "error": None}
    common = {
        "kind",
        "harness",
        "account",
        "limit_group",
        "window",
        "resets_at",
        "provider",
        "incident",
    }
    critical, provider_alert = found["active"]
    assert set(critical) == set(provider_alert) == common | {"current"}
    assert critical == {
        "kind": "quota_critical",
        "current": False,
        "harness": "codex_cli",
        "account": ACCOUNT,
        "limit_group": "default",
        "window": "5h",
        "resets_at": "2026-12-22T12:00:00.000000Z",
        "provider": None,
        "incident": None,
    }
    assert provider_alert["incident"] == {
        "id": "abc",
        "severity": "minor",
        "title": None,
        "scope": None,
        "started_at": None,
        "resolved_at": None,
        "link": None,
    }
    first, second = found["events"]
    assert set(first) == set(second) == common | {"id", "at"}
    assert first["at"] < second["at"]
    assert second["incident"]["title"] == "Falha na API"
    assert second["incident"]["scope"] == "provider"
    assert second["incident"]["resolved_at"] is None


@pytest.mark.parametrize(
    ("damaged", "line"),
    [
        ("quota.json", "alertas de franquia indisponíveis"),
        ("incidents.json", "alertas de incidente indisponíveis"),
        ("settings.json", "limiar de ritmo indisponível"),
    ],
)
def test_partial_failure_shows_the_rest_and_exits_1(state, capsys, damaged, line):
    """CA8."""
    seed(state)
    assert cli.after_collect(0) == 0  # grava a chave e o estado das franquias
    (state / "alerts" / damaged).write_text("{broken")
    code, out, err = run(capsys, "alerts")
    assert code == 1
    assert "nenhum alerta ativo" not in out
    assert "Eventos das últimas 24 h" in out
    assert line in err
    active = out.split("Eventos das últimas 24 h")[0].splitlines()
    assert active[0] == "Alertas ativos" and f"  {line}" in active
    assert any("franquia crítica" in found for found in active) is (damaged != "quota.json")
    code, out, err = run(capsys, "alerts", "--json")
    assert code == 1
    found = json.loads(out)
    errors = [found["quota_error"], found["incident_error"], found["pace"]["error"]]
    assert errors.count("corrupt_state") == 1
    assert line in err


def test_pace_error_without_alerts_is_said_on_stdout(state, capsys):
    """#60, CA3 e CA4."""
    assert cli.after_collect(0) == 0
    (state / "alerts").mkdir(parents=True, exist_ok=True)
    (state / "alerts" / "settings.json").write_text("{broken")
    code, out, err = run(capsys, "alerts")
    assert code == 1
    assert out == (
        "Alertas ativos\n  limiar de ritmo indisponível\n\n"
        "Eventos das últimas 24 h\n  nenhum evento nas últimas 24 h\n"
    )
    assert "limiar de ritmo indisponível" in err


@pytest.mark.parametrize("domain", ["quota_error", "incident_error"])
def test_text_does_not_deny_events_it_could_not_read(monkeypatch, capsys, domain):
    """#60, CA2 e CA3."""
    view = AlertView(**{domain: AlertError.LOCK_TIMEOUT})
    code, out, _ = show(monkeypatch, capsys, view)
    assert code == 1
    assert out.endswith("Eventos das últimas 24 h\n  os eventos podem estar incompletos\n")
    view = AlertView(events=(event(1),), **{domain: AlertError.LOCK_TIMEOUT})
    _, out, _ = show(monkeypatch, capsys, view)
    assert "franquia crítica" in out
    assert "nenhum evento" not in out and "incompletos" not in out


def test_unexpected_error_hides_the_exception(monkeypatch, capsys):
    """CA8."""

    def fail(clock):
        raise RuntimeError("synthetic secret")

    monkeypatch.setattr(alerts, "read", fail)
    assert run(capsys, "alerts") == (1, "", "metreo: erro interno do METREO\n")


def test_query_changes_and_creates_no_alert_file(state, capsys):
    """CA9."""
    names = ("quota.json", "incidents.json", "settings.json", "dedup.json")
    assert run(capsys, "alerts")[0] == 0
    assert not any((state / "alerts" / name).exists() for name in names)
    seed(state)
    assert cli.after_collect(0) == 0
    alert_settings.save(10)
    dedup.claim("a" * 64, datetime.now(UTC))
    before = {name: (state / "alerts" / name).read_bytes() for name in names if name[0] != "i"}
    for options in ([], ["--json"]):
        assert run(capsys, "alerts", *options)[0] == 0
    assert {name: (state / "alerts" / name).read_bytes() for name in before} == before
    assert not (state / "alerts" / "incidents.json").exists()


# --- limiar de ritmo ---------------------------------------------------------------------


def test_pace_saves_evaluates_and_shows_the_value(state, capsys, evaluations):
    """CA10."""
    assert run(capsys, "alerts", "pace") == (0, "alerta de ritmo: desligado\n", "")
    assert evaluations == []
    code, out, err = run(capsys, "alerts", "pace", "--deficit", "10")
    assert (code, err) == (0, "")
    assert out == "alerta de ritmo: ligado, com déficit a partir de 10 pp\n"
    assert alert_settings.load() == 10
    assert len(evaluations) == 1
    assert run(capsys, "alerts", "pace")[1] == out
    assert run(capsys, "alerts", "pace", "--off") == (0, "alerta de ritmo: desligado\n", "")
    assert alert_settings.load() is None
    assert len(evaluations) == 2


def test_pace_keeps_code_0_when_the_evaluation_fails(monkeypatch, capsys):
    """CA10."""
    view = AlertView(quota_error=AlertError.UNREADABLE)
    monkeypatch.setattr(alerts, "refresh", lambda *args: view)
    code, out, err = run(capsys, "alerts", "pace", "--deficit", "5")
    assert (code, err) == (0, "alertas: franquias não avaliados (unreadable)\n")
    assert "5 pp" in out


@pytest.mark.parametrize(("value", "stored"), [("1.1", 1.1), ("100", 100.0)])
def test_accepted_deficits(capsys, value, stored):
    """CA11."""
    assert run(capsys, "alerts", "pace", "--deficit", value)[0] == 0
    assert alert_settings.load() == stored


@pytest.mark.parametrize(
    "argv",
    [
        *(
            ["alerts", "pace", "--deficit", value]
            for value in ("1", "100.1", "0", "-5", "nan", "inf", "abc", "", "1,5")
        ),
        ["alerts", "pace", "--deficit", "10", "--off"],
        ["alerts", "--json", "pace"],
        ["alerts", "pace", "--json"],
    ],
)
def test_rejected_options_change_nothing(state, capsys, evaluations, argv):
    """CA11."""
    code, out, err = run(capsys, *argv)
    assert (code, out) == (2, "")
    for value in ("100.1", "-5", "nan", "inf", "abc"):
        assert value not in err
    assert not state.exists()
    assert evaluations == []


def pace_ids(found):
    return [item["current"] for item in found["active"] if item["kind"] == "pace_deficit"]


def test_saved_threshold_applies_to_a_collection_in_another_process(state, capsys, tmp_path):
    """CA12: déficit de exatamente 10 pp, avaliado por outro processo."""
    now = datetime.now(UTC).replace(microsecond=0)
    # Metade da janela de 5 h pela frente: saldo ideal 50%.
    seed(state, 40.0, now=now, resets_in=timedelta(hours=2, minutes=30))
    assert run(capsys, "alerts", "pace", "--deficit", "10")[0] == 0
    (state / "alerts" / "quota.json").unlink()
    program = (
        "import sys\n"
        "from datetime import datetime\n"
        "from metreo.interfaces.cli import alerts\n"
        "from metreo.interfaces.cli.main import main\n"
        f"alerts._utcnow = lambda: datetime.fromisoformat({now.isoformat()!r})\n"
        "sys.exit(main(['health', 'collect', '--provider', 'google']))\n"
    )
    child = subprocess.run([sys.executable, "-c", program], capture_output=True, timeout=30)
    assert child.returncode == 0, child.stderr
    assert pace_ids(document(capsys)) == [True]
    assert run(capsys, "alerts", "pace", "--off")[0] == 0
    assert pace_ids(document(capsys)) == []


def test_damaged_settings_are_preserved_and_collections_go_on(state, capsys):
    """CA13."""
    seed(state)
    files.ensure_private_dir(state / "alerts")
    path = state / "alerts" / "settings.json"
    path.write_text("{broken")
    for options in ([], ["--deficit", "10"], ["--off"]):
        code, out, err = run(capsys, "alerts", "pace", *options)
        assert (code, out) == (1, "")
        assert "Recuperação de estado local" in err
    code, _, err = run(capsys, "health", "collect", "--provider", "google")
    assert code == 0
    assert "alertas: limiar de ritmo ignorado (corrupt_state)" in err
    assert path.read_text() == "{broken"
    found = json.loads(run(capsys, "alerts", "--json")[1])
    assert kinds(found["active"]) == ["quota_critical"]


# --- conjunto ----------------------------------------------------------------------------


def test_missing_reset_shows_the_alert_again(state, capsys):
    """CA24."""
    past = datetime.now(UTC) - timedelta(hours=1)
    seed(state, now=past, resets_in=timedelta(minutes=30))
    alerts.refresh(cli.evaluate_quota, cli.evaluate_incidents, lambda: past)
    assert document(capsys)["active"] == []
    seed(state, resets_in=None)
    assert cli.after_collect(0) == 0
    (alert,) = document(capsys)["active"]
    assert (alert["kind"], alert["current"], alert["resets_at"]) == ("quota_critical", True, None)
    assert "franquia crítica · Codex CLI · janela 5h\n" in run(capsys, "alerts")[1]


def test_interrupted_pace_ends_with_130_and_no_traceback(monkeypatch, capsys):
    """CA10: `Ctrl+C` na gravação do limiar, antes de a avaliação tratar os sinais."""

    def interrupted(threshold):
        raise KeyboardInterrupt

    monkeypatch.setattr(alert_settings, "save", interrupted)
    assert run(capsys, "alerts", "pace", "--deficit", "10") == (130, "", "")

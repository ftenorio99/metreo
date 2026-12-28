"""Entrega das notificações pelos gatilhos da CLI (issue #68)."""

import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import pytest

from metreo.core.alerts import AlertEvent, AlertKind, AlertView
from metreo.core.provider_health import Provider, Severity
from metreo.core.snapshot import Harness
from metreo.interfaces.cli import alerts as cli
from metreo.interfaces.cli import health
from metreo.interfaces.notifications import delivery
from metreo.storage import alert_settings, alerts, dedup, files, notification_settings, records
from test_alerts_cli import run, seed

# Guardado antes de o `conftest` trocar o auxiliar pelo falso.
REAL_RUN = delivery.run_backend
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
UNAVAILABLE = "alertas: notificações indisponíveis neste ambiente\n"
NOT_DELIVERED = "alertas: notificação não entregue\n"
COLLECT = ["health", "collect", "--provider", "google"]
PACE = ["alerts", "pace", "--off"]
TRIGGERS = [COLLECT, PACE]


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(health, "collect", lambda *args: 0)
    return tmp_path / "xdg" / "metreo"


def event(number, *, at=None, kind=AlertKind.QUOTA_CRITICAL, window="5h"):
    at = at or datetime.now(UTC) - timedelta(minutes=30) + timedelta(seconds=number)
    return AlertEvent(
        id=f"{number:064x}", kind=kind, at=at, harness=Harness.CODEX_CLI, window=window
    )


@pytest.fixture
def view(monkeypatch):
    """A avaliação devolve os eventos desta lista."""
    events = []
    monkeypatch.setattr(alerts, "refresh", lambda *args: AlertView(events=tuple(events)))
    return events


def claimed(state):
    path = state / "alerts" / "dedup.json"
    return {entry["id"] for entry in records.read_entries(path)}


def content(path):
    """O que há no caminho, para conferir que foi preservado."""
    return sorted(path.iterdir()) if path.is_dir() else path.read_bytes()


def windows(messages):
    return [message["body"].split(" · ")[1] for message in messages]


# --- entrega -----------------------------------------------------------------------------


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_each_trigger_notifies_the_real_event_once(state, capsys, notifications, trigger):
    """CA1: do estado ao auxiliar, por uma coleta e por `alerts pace`."""
    seed(state)
    assert run(capsys, *trigger)[0::2] == (0, "")
    assert notifications.actions == ["check", "send"]
    assert [m["title"] for m in notifications.sent] == ["Franquia crítica"]
    assert [timeout for _, _, timeout in notifications.calls] == [3.0, 5.0]
    assert run(capsys, *trigger)[0::2] == (0, "")
    assert notifications.actions == ["check", "send"]


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_pending_events_go_oldest_first_within_one_hour(
    view, capsys, notifications, monkeypatch, trigger
):
    """CA1: os sete tipos; exatamente 1 h entra, mais que isso não."""
    monkeypatch.setattr(cli, "_utcnow", lambda: NOW)
    hour = timedelta(hours=1)
    view.extend(
        AlertEvent(
            id=f"{number:064x}",
            kind=kind,
            at=NOW - timedelta(minutes=number),
            harness=Harness.CODEX_CLI,
            provider=Provider.OPENAI,
            severity=Severity.MINOR,
            window=f"w{number}",
        )
        for number, kind in enumerate(AlertKind, start=1)
    )
    view.append(event(20, at=NOW - hour, window="limite"))
    view.append(event(21, at=NOW - hour - timedelta(microseconds=1), window="velho"))
    assert run(capsys, *trigger)[0::2] == (0, "")
    sent = notifications.sent
    assert len(sent) == 8
    assert windows(sent)[0] == "janela limite"
    assert sent[1]["title"] == "Déficit de ritmo"
    assert sent[-1]["title"] == "Franquia crítica"
    assert not any("velho" in m["body"] for m in sent)


@pytest.mark.parametrize("code", [2, 130, 143])
def test_other_exit_codes_and_refused_pace_do_not_notify(
    state, capsys, notifications, monkeypatch, code
):
    """CA1."""
    seed(state)
    monkeypatch.setattr(health, "collect", lambda *args: code)
    assert run(capsys, *COLLECT)[0] == code
    assert run(capsys, "alerts", "pace", "--deficit", "abc")[0] == 2
    assert notifications.calls == []


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_without_pending_events_no_helper_starts(view, capsys, notifications, trigger):
    """CA2."""
    assert run(capsys, *trigger)[0::2] == (0, "")
    view.append(event(1, at=datetime.now(UTC) - timedelta(hours=2)))
    assert run(capsys, *trigger)[0::2] == (0, "")
    assert notifications.calls == []


def test_queries_neither_notify_nor_claim(state, capsys, notifications):
    """CA3: o que só foi exibido ainda é notificado pelo gatilho seguinte.

    A TUI e o indicador não podem importar a entrega (`test_architecture.py`).
    """
    seed(state)
    alerts.refresh(cli.evaluate_quota, cli.evaluate_incidents, lambda: datetime.now(UTC))
    for argv in (["alerts"], ["alerts", "--json"], ["alerts", "pace"], ["status"]):
        assert run(capsys, *argv)[0] == 0
    assert run(capsys, "status", "--statusline")[0] == 0
    assert notifications.calls == []
    assert not (state / "alerts" / "dedup.json").exists()
    assert run(capsys, *COLLECT)[0] == 0
    assert len(notifications.sent) == 1


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_at_most_ten_per_trigger_and_the_rest_later(state, view, capsys, notifications, trigger):
    """CA7."""
    view.extend(event(number, window=f"w{number}") for number in range(1, 12))
    assert run(capsys, *trigger)[0::2] == (0, "")
    assert windows(notifications.sent) == [f"janela w{n}" for n in range(1, 11)]
    assert claimed(state) == {e.id for e in view[:10]}
    assert run(capsys, *trigger)[0::2] == (0, "")
    assert windows(notifications.sent)[10:] == ["janela w11"]


# --- vários processos --------------------------------------------------------------------


def helper(tmp_path, body):
    """Auxiliar falso, rodado como o real; `action` e `log` ficam disponíveis no `body`."""
    script = tmp_path / "helper.py"
    log = tmp_path / "helper.log"
    script.write_text(f"import os, sys, time\naction = sys.argv[1]\nlog = {str(log)!r}\n{body}\n")
    return script, log


def child(script, argv, **options):
    program = (
        "import sys\n"
        "from metreo.interfaces.cli import health\n"
        "from metreo.interfaces.cli.main import main\n"
        "from metreo.interfaces.notifications import delivery\n"
        "delivery.PYTHON = sys.executable\n"
        f"delivery.BACKEND = {str(script)!r}\n"
        "health.collect = lambda *args: 0\n"
        f"sys.exit(main({argv!r}))\n"
    )
    return subprocess.Popen(
        [sys.executable, "-c", program], stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options
    )


def test_processes_deliver_each_event_once(state, tmp_path):
    """CA6: dois gatilhos simultâneos e um repetido, em processos diferentes."""
    seed(state)
    seed(state, harness=Harness.ANTIGRAVITY)
    # O `check` demora, para os dois processos se cruzarem antes da reivindicação.
    script, log = helper(
        tmp_path,
        "if action == 'check':\n    time.sleep(0.5)\n"
        "else:\n    open(log, 'ab').write(sys.stdin.buffer.read() + b'\\n')",
    )
    children = [child(script, argv) for argv in (COLLECT, PACE)]
    for process in [*children, child(script, COLLECT)]:
        _, errors = process.communicate(timeout=30)
        assert (process.returncode, errors) == (0, b"")
    delivered = [m["body"] for line in log.read_text().splitlines() for m in json.loads(line)]
    assert sorted(body.split(" · ")[0] for body in delivered) == ["Antigravity", "Codex CLI"]


# --- preferência -------------------------------------------------------------------------


def test_notify_shows_and_saves_without_evaluating(state, capsys, notifications, monkeypatch):
    """CA8."""

    def refresh(*args):
        raise AssertionError("notify não avalia")

    monkeypatch.setattr(alerts, "refresh", refresh)
    path = state / "alerts" / "notifications.json"
    on, off = "notificações: ligadas\n", "notificações: desligadas\n"
    assert run(capsys, "alerts", "notify") == (0, on, "")
    assert run(capsys, "alerts", "notify", "--on") == (0, on, "")
    assert not path.exists()
    assert run(capsys, "alerts", "notify", "--off") == (0, off, "")
    before = path.read_bytes(), path.stat().st_ino
    assert run(capsys, "alerts", "notify", "--off") == (0, off, "")
    assert (path.read_bytes(), path.stat().st_ino) == before
    assert run(capsys, "alerts", "notify") == (0, off, "")
    assert run(capsys, "alerts", "notify", "--on") == (0, on, "")
    assert notification_settings.load().since is not None
    assert notifications.calls == []


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_events_before_turning_back_on_are_not_notified(view, capsys, notifications, trigger):
    """CA8."""
    view.append(event(1, window="antes"))
    assert run(capsys, "alerts", "notify", "--off")[0] == 0
    assert run(capsys, "alerts", "notify", "--on")[0] == 0
    view.append(event(2, at=datetime.now(UTC), window="depois"))
    assert run(capsys, *trigger)[0::2] == (0, "")
    assert windows(notifications.sent) == ["janela depois"]


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_disabled_evaluates_without_helper_or_claim(state, capsys, notifications, trigger):
    """CA9."""
    seed(state)
    assert run(capsys, "alerts", "notify", "--off")[0] == 0
    assert run(capsys, *trigger)[0::2] == (0, "")
    assert (state / "alerts" / "quota.json").exists()
    assert notifications.calls == []
    assert not (state / "alerts" / "dedup.json").exists()


@pytest.mark.parametrize("changes", [[False], [False, True]])
def test_change_during_the_check_does_not_alter_the_delivery(view, capsys, notifications, changes):
    """CA8 e CA9."""
    view.append(event(1))

    def change():
        for enabled in changes:
            notification_settings.save(enabled, lambda: datetime.now(UTC))

    notifications.on_check = change
    assert run(capsys, *COLLECT)[0::2] == (0, "")
    assert len(notifications.sent) == 1
    notifications.on_check = None
    view.append(event(2))
    assert run(capsys, *COLLECT)[0::2] == (0, "")
    assert len(notifications.sent) == 1  # desligada, ou o evento é anterior ao `since`


@pytest.mark.parametrize(
    "argv",
    [["alerts", "notify", "--on", "--off"], ["alerts", "--json", "notify", "--off"]],
)
def test_rejected_options_save_nothing(state, capsys, argv):
    """CA10."""
    assert run(capsys, *argv)[0:2] == (2, "")
    assert not state.exists()


@pytest.mark.parametrize(
    "damage",
    [
        lambda path: path.write_text("{broken SENTINELA"),
        lambda path: path.write_text(json.dumps({"schema_version": 2, "entries": []})),
        lambda path: path.mkdir(),
    ],
    ids=["corrompido", "outra-versão", "ilegível"],
)
def test_damaged_preference_stops_notifying(state, view, capsys, notifications, damage):
    """CA10 e CA16."""
    view.append(event(1))
    path = state / "alerts" / "notifications.json"
    files.ensure_private_dir(path.parent)
    damage(path)
    before = content(path)
    for options in ([], ["--on"], ["--off"]):
        code, out, err = run(capsys, "alerts", "notify", *options)
        assert (code, out) == (1, "")
        assert "Recuperação de estado local" in err
        assert str(state) not in err and "SENTINELA" not in err
    for trigger in TRIGGERS:
        code, _, err = run(capsys, *trigger)
        assert code == 0
        assert err.count("\n") == 1
        assert "preferência indisponível" in err
        assert str(state) not in err and "SENTINELA" not in err
    assert notifications.calls == []
    assert content(path) == before


# --- falhas ------------------------------------------------------------------------------


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_missing_service_claims_nothing_and_retries(
    state, view, capsys, notifications, monkeypatch, trigger
):
    """CA12: o auxiliar de verdade, sem D-Bus da sessão nem interpretador."""
    view.append(event(1))
    monkeypatch.setattr(delivery, "run_backend", REAL_RUN)
    for python in (delivery.PYTHON, "/nao/existe/python3"):
        monkeypatch.setattr(delivery, "PYTHON", python)
        assert run(capsys, *trigger)[0::2] == (0, UNAVAILABLE)
    assert not (state / "alerts" / "dedup.json").exists()
    monkeypatch.setattr(delivery, "run_backend", notifications.run)
    assert run(capsys, *trigger)[0::2] == (0, "")
    assert len(notifications.sent) == 1


@pytest.fixture
def slow(tmp_path, monkeypatch):
    """Auxiliar que trava na ação escolhida, com prazos curtos."""

    def install(action):
        script, log = helper(
            tmp_path,
            f"if action == {action!r}:\n"
            "    open(log, 'w').write(str(os.getpid()))\n    time.sleep(30)",
        )
        monkeypatch.setattr(delivery, "run_backend", REAL_RUN)
        monkeypatch.setattr(delivery, "PYTHON", sys.executable)
        monkeypatch.setattr(delivery, "BACKEND", str(script))
        monkeypatch.setattr(delivery, "CHECK_SECONDS", 1.0)
        monkeypatch.setattr(delivery, "SEND_SECONDS", 1.0)
        return log

    return install


def test_deadlines_are_three_and_five_seconds():
    """CA15."""
    assert (delivery.CHECK_SECONDS, delivery.SEND_SECONDS) == (3.0, 5.0)


def test_expired_check_kills_the_helper_and_claims_nothing(state, view, capsys, slow):
    """CA12 e CA15."""
    view.append(event(1))
    log = slow("check")
    assert run(capsys, *COLLECT)[0::2] == (0, UNAVAILABLE)
    assert not os.path.exists(f"/proc/{int(log.read_text())}")
    assert not (state / "alerts" / "dedup.json").exists()


def test_expired_send_is_never_retried(state, view, capsys, slow):
    """CA13 e CA15."""
    view.append(event(1))
    log = slow("send")
    assert run(capsys, *PACE)[0::2] == (0, NOT_DELIVERED)
    assert not os.path.exists(f"/proc/{int(log.read_text())}")
    assert claimed(state) == {view[0].id}
    log.unlink()
    assert run(capsys, *PACE)[0::2] == (0, "")
    assert not log.exists()


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_failed_send_keeps_the_code_and_is_not_retried(
    state, view, capsys, notifications, monkeypatch, trigger
):
    """CA13."""
    view.append(event(1))
    notifications.failing = {"send"}
    monkeypatch.setattr(health, "collect", lambda *args: 1)
    assert run(capsys, *trigger)[0::2] == (1 if trigger == COLLECT else 0, NOT_DELIVERED)
    notifications.failing = set()
    assert run(capsys, *trigger)[2] == ""
    assert notifications.actions == ["check", "send"]


@pytest.mark.parametrize(
    ("damage", "code"),
    [
        (lambda path: path.write_text("{broken SENTINELA"), "corrupt_state"),
        (lambda path: path.mkdir(), "unreadable"),
    ],
)
def test_unreadable_deduplication_suspends_before_any_helper(
    state, view, capsys, notifications, damage, code
):
    """CA14(a) e CA16."""
    path = state / "alerts" / "dedup.json"
    files.ensure_private_dir(path.parent)
    damage(path)
    before = content(path)
    view.append(event(1, at=datetime.now(UTC) - timedelta(hours=2)))
    assert run(capsys, *COLLECT)[0::2] == (0, "")  # sem evento nos prazos, nem consulta
    view.append(event(2))
    for trigger in TRIGGERS:
        assert run(capsys, *trigger)[0::2] == (0, f"alertas: notificações suspensas ({code})\n")
    assert notifications.calls == []
    assert content(path) == before


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (records.CorruptState, "corrupt_state"),
        (records.StorageLimit, "storage_limit"),
        (files.LockTimeout, "lock_timeout"),
        (records.StorageError, "unreadable"),
    ],
)
@pytest.mark.parametrize("successes", [0, 2])
def test_failed_claim_delivers_only_what_was_claimed(
    view, capsys, notifications, monkeypatch, failure, code, successes
):
    """CA14(b) e CA16."""
    view.extend(event(number, window=f"w{number}") for number in range(1, 5))
    claim = dedup.claim
    calls = []

    def failing(event_id, now):
        calls.append(event_id)
        if len(calls) > successes:
            raise failure("SENTINELA /caminho")
        return claim(event_id, now)

    monkeypatch.setattr(dedup, "claim", failing)
    assert run(capsys, *COLLECT)[0::2] == (0, f"alertas: notificações suspensas ({code})\n")
    assert len(calls) == successes + 1
    assert windows(notifications.sent) == [f"janela w{n}" for n in range(1, successes + 1)]
    assert notifications.actions == ["check", "send"][: 2 if successes else 1]


def test_double_failure_writes_both_lines_in_order(view, capsys, notifications, monkeypatch):
    """CA14: a suspensão e depois o envio."""
    view.extend(event(number) for number in (1, 2))
    claim = dedup.claim

    def failing(event_id, now):
        if event_id == view[1].id:
            raise records.StorageLimit("cheio")
        return claim(event_id, now)

    monkeypatch.setattr(dedup, "claim", failing)
    notifications.failing = {"send"}
    expected = "alertas: notificações suspensas (storage_limit)\n" + NOT_DELIVERED
    assert run(capsys, *PACE)[0::2] == (0, expected)


def test_event_claimed_by_another_process_is_not_sent(view, capsys, notifications, monkeypatch):
    """CA6: `claim` confere de novo com a trava."""
    view.append(event(1))
    notifications.on_check = lambda: dedup.claim(view[0].id, datetime.now(UTC))
    assert run(capsys, *COLLECT)[0::2] == (0, "")
    assert notifications.actions == ["check"]


# --- o auxiliar --------------------------------------------------------------------------


def test_helper_gets_text_on_stdin_and_a_minimal_environment(tmp_path, monkeypatch):
    """CA5."""
    script, log = helper(
        tmp_path,
        "import json\n"
        "json.dump({'argv': sys.argv[1:], 'stdin': sys.stdin.read(),\n"
        "    'env': open('/proc/self/environ').read().split('\\0')[:-1]}, open(log, 'w'))",
    )
    monkeypatch.setattr(delivery, "PYTHON", sys.executable)
    monkeypatch.setattr(delivery, "BACKEND", str(script))
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/falso")
    bus = os.environ["DBUS_SESSION_BUS_ADDRESS"]
    assert REAL_RUN("send", b'[{"title": "SENTINELA"}]', 10) is True
    found = json.loads(log.read_text())
    assert found["argv"] == ["send"]
    assert found["stdin"] == '[{"title": "SENTINELA"}]'
    assert sorted(found["env"]) == [f"DBUS_SESSION_BUS_ADDRESS={bus}", "XDG_RUNTIME_DIR=/run/falso"]
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS")
    assert REAL_RUN("check", b"", 10) is True
    assert json.loads(log.read_text())["env"] == []


@pytest.mark.parametrize("stage", ["check", "send"])
@pytest.mark.parametrize("trigger", [COLLECT, ["alerts", "pace", "--deficit", "10"]])
@pytest.mark.parametrize(
    ("signum", "expected"), [(signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)]
)
def test_signal_during_the_helper_ends_without_orphan(
    state, tmp_path, signum, expected, trigger, stage
):
    """CA15: por uma coleta e por `alerts pace`."""
    seed(state)
    script, log = helper(
        tmp_path,
        f"if action == {stage!r}:\n    open(log, 'w').write(str(os.getpid()))\n    time.sleep(30)",
    )
    process = child(script, trigger)
    deadline = time.monotonic() + 20
    while not (log.exists() and log.read_text()):
        assert time.monotonic() < deadline
        time.sleep(0.01)
    process.send_signal(signum)
    out, errors = process.communicate(timeout=20)
    assert process.returncode == expected
    assert out == b""
    assert b"Traceback" not in errors
    assert not os.path.exists(f"/proc/{int(log.read_text())}")
    if trigger != COLLECT:
        assert alert_settings.load() == 10

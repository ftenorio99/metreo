"""Quando o indicador relê os alertas e consulta o cofre (issue #67)."""

from datetime import UTC, datetime
from functools import partial

import pytest

from conftest import FAKE_KEY
from metreo.core.alerts import AlertError, AlertKind
from metreo.intelligence.alerts import evaluate_incidents, evaluate_quota
from metreo.interfaces.gnome.state import StateReader
from metreo.storage import alerts, files, secret_store
from test_alerts_cli import seed


class Vault:
    """Cofre e relógios falsos sobre um estado com alerta de franquia."""

    def __init__(self, monkeypatch) -> None:
        self.lookups = 0
        self.key: str | None = FAKE_KEY
        self.seconds = 0.0
        monkeypatch.setattr(secret_store, "lookup_strict", self.lookup)
        self.reader = StateReader(monotonic=lambda: self.seconds)

    def lookup(self, attributes, *, environ):
        self.lookups += 1
        return self.key

    def cycle(self, seconds: float, *, force=False):
        self.seconds = seconds
        before = self.lookups
        plan = self.reader.plan(force=force)
        found = self.reader.read(plan)
        return plan, found, self.lookups - before


@pytest.fixture
def vault(tmp_path, monkeypatch) -> Vault:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    found = Vault(monkeypatch)
    seed(files.state_dir())
    alerts.refresh(evaluate_quota, evaluate_incidents, partial(datetime.now, UTC))
    return found


def kinds(found) -> list[AlertKind]:
    return [alert.kind for alert in found.alerts.active]


def test_alerts_are_reread_only_on_change_or_after_5_minutes(vault, monkeypatch) -> None:
    """CA11."""
    plan, found, lookups = vault.cycle(0)
    assert plan.alerts and lookups == 1 and kinds(found) == [AlertKind.QUOTA_CRITICAL]

    reads = []
    original = alerts.read
    monkeypatch.setattr(alerts, "read", lambda *a, **k: reads.append(None) or original(*a, **k))
    plan, found, lookups = vault.cycle(30)
    assert (plan.alerts, lookups, reads) == (False, 0, [])
    assert kinds(found) == [AlertKind.QUOTA_CRITICAL]

    seed(files.state_dir(), remaining=8.0)
    assert vault.cycle(60)[2] == 1
    assert vault.cycle(359)[0].alerts is False
    assert vault.cycle(360)[2] == 1


@pytest.mark.parametrize("name", ["alerts/incidents.json", "provider_health/openai/health.json"])
def test_alert_and_health_files_also_trigger_a_read(vault, name) -> None:
    """CA11."""
    vault.cycle(0)
    path = files.state_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    assert vault.cycle(30)[0].alerts


def test_read_with_error_counts_but_an_unfinished_one_does_not(vault, monkeypatch) -> None:
    """CA11: sem nenhuma leitura terminada, todo ciclo lê."""
    original = alerts.read

    def broken(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(alerts, "read", broken)
    with pytest.raises(RuntimeError):
        vault.cycle(0)
    monkeypatch.setattr(alerts, "read", original)
    vault.key = None
    plan, found, _ = vault.cycle(30)
    assert plan.alerts and found.alerts.quota_error is AlertError.KEY_UNAVAILABLE
    assert vault.cycle(60)[0].alerts is False


def test_missing_key_keeps_the_vault_quiet_for_10_minutes(vault) -> None:
    """CA12: o exemplo da spec."""
    vault.key = None
    _, found, lookups = vault.cycle(0)
    assert lookups == 1 and found.alerts.quota_error is AlertError.KEY_UNAVAILABLE

    assert vault.cycle(30)[0].alerts is False
    plan, found, lookups = vault.cycle(300)
    assert (plan.alerts, plan.quota, lookups) == (True, False, 0)
    assert found.alerts.quota_error is AlertError.KEY_UNAVAILABLE

    vault.key = FAKE_KEY
    plan, found, lookups = vault.cycle(600)
    assert (plan.quota, lookups, found.alerts.quota_error) == (True, 1, None)
    assert kinds(found) == [AlertKind.QUOTA_CRITICAL]


def test_forced_read_consults_at_once_and_restarts_the_10_minutes(vault) -> None:
    """CA12."""
    vault.key = None
    vault.cycle(0)
    plan, _, lookups = vault.cycle(100, force=True)
    assert (plan.alerts, plan.quota, lookups) == (True, True, 1)
    assert vault.cycle(600)[2] == 0
    seed(files.state_dir(), remaining=8.0)
    assert vault.cycle(699)[2] == 0
    seed(files.state_dir(), remaining=7.0)
    assert vault.cycle(700)[2] == 1

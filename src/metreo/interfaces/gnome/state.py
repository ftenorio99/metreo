"""Leitura do estado compartilhado para o indicador e quando reler os alertas (issue #67).

Só lê: não coleta, não avalia e não usa a rede. Os alertas de franquia consultam o cofre,
que pode pedir a senha: por isso só são relidos quando o estado muda ou a cada 5 min, e
depois de uma falha da chave o cofre fica 10 min sem consulta (ADR 0007).
"""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from metreo.core.alerts import ActiveAlert, AlertError
from metreo.core.provider_health import Provider
from metreo.core.snapshot import Harness
from metreo.storage import alert_settings, alerts, files, provider_health, snapshots

ALERTS_SECONDS = 300.0
KEY_RETRY_SECONDS = 600.0
_ALERT_FILES = ("quota.json", "incidents.json", "settings.json")


@dataclass(frozen=True)
class AlertsReading:
    active: tuple[ActiveAlert, ...] = ()
    quota_error: AlertError | None = None
    incident_error: AlertError | None = None
    pace_error: snapshots.ReadError | None = None


@dataclass(frozen=True)
class Reading:
    """O que o menu mostra: os snapshots e a saúde de `at`, e a última leitura de alertas."""

    at: datetime
    snapshots: Mapping[Harness, snapshots.SnapshotRead]
    health: Mapping[Provider, provider_health.HealthRead]
    alerts: AlertsReading


@dataclass(frozen=True)
class Plan:
    """O que uma leitura vai fazer, decidido antes de ela começar."""

    started: float
    signature: tuple
    alerts: bool
    quota: bool

    @property
    def consults_vault(self) -> bool:
        return self.alerts and self.quota


def _boot_time() -> float:
    # Conta também o tempo em suspensão, ao contrário de `time.monotonic`.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _mark(path: Path) -> tuple[int, int, int] | str:
    try:
        found = path.stat()
    except OSError as error:
        return type(error).__name__
    return found.st_ino, found.st_size, found.st_mtime_ns


def _signature(state: Path) -> tuple:
    """Inode, tamanho e `mtime` dos arquivos de alertas, de snapshot e de saúde."""
    paths = [state / "alerts" / name for name in _ALERT_FILES]
    paths += [state / harness.value / "snapshot.json" for harness in Harness]
    paths += [provider_health.directory(state, p) / "health.json" for p in Provider]
    return tuple(_mark(path) for path in paths)


class StateReader:
    """`plan` e `read` são chamados um de cada vez: nunca há duas leituras em paralelo."""

    def __init__(
        self,
        clock: Callable[[], datetime] = _utcnow,
        monotonic: Callable[[], float] = _boot_time,
    ) -> None:
        self._clock = clock
        self._monotonic = monotonic
        self._alerts: AlertsReading | None = None
        self._signature: tuple = ()
        self._started = 0.0
        self._key_failed_at: float | None = None

    def plan(self, *, force: bool = False) -> Plan:
        """`force` faz a leitura completa, com o cofre (o item de tentar de novo)."""
        now = self._monotonic()
        signature = _signature(files.state_dir())
        due = (
            force
            or self._alerts is None
            or signature != self._signature
            or now - self._started >= ALERTS_SECONDS
        )
        waiting = self._key_failed_at is not None and now - self._key_failed_at < KEY_RETRY_SECONDS
        return Plan(now, signature, alerts=due, quota=due and (force or not waiting))

    def read(self, plan: Plan) -> Reading:
        state = files.state_dir()
        at = self._clock()
        found = snapshots.read_all(state)
        health = provider_health.read_all(state)
        if plan.alerts:
            # Antes de ler: uma leitura que falhe também conta como a última.
            self._signature, self._started = plan.signature, plan.started
            self._alerts = self._read_alerts(plan)
        return Reading(at, found, health, self._alerts)

    def _read_alerts(self, plan: Plan) -> AlertsReading:
        view = alerts.read(self._clock, quota=plan.quota)
        _, pace_error = alert_settings.read()
        quota_error = view.quota_error
        if plan.quota:
            failed = quota_error is AlertError.KEY_UNAVAILABLE
            self._key_failed_at = plan.started if failed else None
        else:
            # Sem consultar o cofre, o aviso da última falha continua.
            quota_error = AlertError.KEY_UNAVAILABLE
        return AlertsReading(view.active, quota_error, view.incident_error, pace_error)

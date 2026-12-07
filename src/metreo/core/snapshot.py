"""Modelo de snapshot: identidade da franquia, métrica e estado de um coletor (SPEC-4)."""

import math
import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .drift import DriftFinding
from .validation import (
    SnapshotContractError,
    require_instance,
    require_int,
    require_tuple,
    to_optional_utc,
    to_utc,
)

__all__ = [
    "Availability",
    "Blocking",
    "CollectorSnapshot",
    "CollectorStatus",
    "Completeness",
    "FailureReason",
    "Harness",
    "Precision",
    "QuotaIdentity",
    "QuotaMetric",
    "SnapshotContractError",
    "Source",
    "WindowKind",
]


class Harness(StrEnum):
    CLAUDE_CODE = "claude_code"
    CODEX_CLI = "codex_cli"
    ANTIGRAVITY = "antigravity"
    OPENCODE_GO = "opencode_go"


class Source(StrEnum):
    CLAUDE_STATUSLINE = "claude_statusline"
    CODEX_APP_SERVER = "codex_app_server"
    AGY_USAGE = "agy_usage"
    OPENCODE_GO_API = "opencode_go_api"


_SOURCE_HARNESS = {
    Source.CLAUDE_STATUSLINE: Harness.CLAUDE_CODE,
    Source.CODEX_APP_SERVER: Harness.CODEX_CLI,
    Source.AGY_USAGE: Harness.ANTIGRAVITY,
    Source.OPENCODE_GO_API: Harness.OPENCODE_GO,
}


class WindowKind(StrEnum):
    FIXED = "fixed"
    ROLLING = "rolling"
    UNKNOWN = "unknown"


class Availability(StrEnum):
    AVAILABLE = "available"
    WAITING = "waiting"
    UNAVAILABLE = "unavailable"


class Precision(StrEnum):
    NATIVE = "native"
    ESTIMATED = "estimated"


class Completeness(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNKNOWN = "unknown"


class Blocking(StrEnum):
    FREE = "free"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"


class CollectorStatus(StrEnum):
    OK = "ok"
    WAITING = "waiting"
    FAILED = "failed"
    ABSENT = "absent"
    DISABLED = "disabled"


class FailureReason(StrEnum):
    TIMEOUT = "timeout"
    PROCESS_ERROR = "process_error"
    NETWORK_ERROR = "network_error"
    AUTH_ERROR = "auth_error"
    HTTP_ERROR = "http_error"
    INVALID_RESPONSE = "invalid_response"
    SCHEMA_DRIFT = "schema_drift"
    INTERNAL_ERROR = "internal_error"


_ACCOUNT = re.compile(r"[A-Za-z0-9_.@+-]{1,128}")
_LIMIT_GROUP = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_DURATION = re.compile(r"([1-9][0-9]{0,8})([mhd])")
_UNIT_SECONDS = {"m": 60, "h": 3600, "d": 86400}
# Quantidade a partir da qual a duração deveria usar a unidade seguinte.
_NEXT_UNIT = {"m": 60, "h": 24}
_NAMED_WINDOWS = frozenset({"rolling", "weekly", "monthly", "unknown"})


@dataclass(frozen=True, kw_only=True)
class QuotaIdentity:
    harness: Harness
    account: str | None = None
    limit_group: str
    window: str
    window_kind: WindowKind
    window_duration: int | None = None
    resets_at: datetime | None = None

    def __post_init__(self) -> None:
        require_instance(self.harness, Harness, "harness")
        if self.account is not None and not _matches(_ACCOUNT, self.account):
            raise SnapshotContractError("valor inválido no campo 'account'")
        if not _matches(_LIMIT_GROUP, self.limit_group):
            raise SnapshotContractError("valor inválido no campo 'limit_group'")
        require_instance(self.window_kind, WindowKind, "window_kind")
        if self.window_duration is not None:
            require_int(self.window_duration, "window_duration", minimum=1)
        self._check_window()
        resets_at = to_optional_utc(self.resets_at, "resets_at")
        if resets_at is not None:
            object.__setattr__(self, "resets_at", resets_at.replace(microsecond=0))

    def _check_window(self) -> None:
        window = require_instance(self.window, str, "window")
        if window in _NAMED_WINDOWS:
            if window != "monthly" and self.window_duration is not None:
                raise SnapshotContractError("'window' nomeada não aceita 'window_duration'")
            if window == "rolling" and self.window_kind is not WindowKind.ROLLING:
                raise SnapshotContractError("'window' incompatível com 'window_kind'")
            return
        match = _DURATION.fullmatch(window)
        if match is None:
            raise SnapshotContractError("valor inválido no campo 'window'")
        amount, unit = int(match[1]), match[2]
        if unit in _NEXT_UNIT and amount % _NEXT_UNIT[unit] == 0:
            raise SnapshotContractError("'window' não está na maior unidade exata")
        if self.window_duration != amount * _UNIT_SECONDS[unit]:
            raise SnapshotContractError("'window_duration' diverge de 'window'")

    @property
    def series_key(self) -> tuple[Harness, str | None, str, str]:
        return (self.harness, self.account, self.limit_group, self.window)

    @property
    def cycle_key(self) -> tuple[Harness, str | None, str, str, datetime] | None:
        if self.window_kind is not WindowKind.FIXED or self.resets_at is None:
            return None
        return (*self.series_key, self.resets_at)


def _matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


@dataclass(frozen=True, kw_only=True)
class QuotaMetric:
    identity: QuotaIdentity
    remaining_percent: float | None = None
    availability: Availability
    precision: Precision
    completeness: Completeness
    source: Source
    blocking: Blocking
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        require_instance(self.identity, QuotaIdentity, "identity")
        require_instance(self.availability, Availability, "availability")
        require_instance(self.precision, Precision, "precision")
        require_instance(self.completeness, Completeness, "completeness")
        require_instance(self.source, Source, "source")
        require_instance(self.blocking, Blocking, "blocking")
        if _SOURCE_HARNESS[self.source] is not self.identity.harness:
            raise SnapshotContractError("'source' incompatível com 'harness'")

        value = self.remaining_percent
        if value is not None:
            object.__setattr__(self, "remaining_percent", _percent(value))
        object.__setattr__(self, "observed_at", to_optional_utc(self.observed_at, "observed_at"))

        has_value = self.remaining_percent is not None
        if self.availability is Availability.AVAILABLE and not has_value:
            raise SnapshotContractError("'available' exige 'remaining_percent'")
        if self.availability is Availability.WAITING and has_value:
            raise SnapshotContractError("'waiting' não aceita 'remaining_percent'")
        if has_value is not (self.observed_at is not None):
            raise SnapshotContractError("'observed_at' existe se, e só se, há valor")

    @property
    def has_value(self) -> bool:
        return self.remaining_percent is not None


def _percent(value: object) -> float:
    # A comparação vem antes da conversão: NaN falha nela e inteiros enormes não estouram.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SnapshotContractError("tipo inválido no campo 'remaining_percent'")
    if not 0 <= value <= 100 or not math.isfinite(value):
        raise SnapshotContractError("'remaining_percent' fora do intervalo de 0 a 100")
    return float(value)


def check_series(metrics: tuple[QuotaMetric, ...], harness: Harness) -> None:
    """Rejeita métricas de outro harness e séries repetidas."""
    if any(metric.identity.harness is not harness for metric in metrics):
        raise SnapshotContractError("há métrica de outro harness em 'metrics'")
    if len({metric.identity.series_key for metric in metrics}) != len(metrics):
        raise SnapshotContractError("há série repetida em 'metrics'")


@dataclass(frozen=True, kw_only=True)
class CollectorSnapshot:
    harness: Harness
    generation: int
    status: CollectorStatus
    status_at: datetime
    metrics: tuple[QuotaMetric, ...] = ()
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    failure_reason: FailureReason | None = None
    drift_findings: tuple[DriftFinding, ...] = ()

    def __post_init__(self) -> None:
        require_instance(self.harness, Harness, "harness")
        require_instance(self.status, CollectorStatus, "status")
        disabled = self.status is CollectorStatus.DISABLED
        require_int(self.generation, "generation", minimum=1 if disabled else 0)
        object.__setattr__(self, "status_at", to_utc(self.status_at, "status_at"))
        for name in ("last_attempt_at", "last_success_at"):
            object.__setattr__(self, name, to_optional_utc(getattr(self, name), name))
        metrics = require_tuple(self.metrics, QuotaMetric, "metrics")
        findings = require_tuple(self.drift_findings, DriftFinding, "drift_findings")
        object.__setattr__(self, "metrics", metrics)
        object.__setattr__(self, "drift_findings", findings)
        check_series(metrics, self.harness)

        if self.failure_reason is not None:
            require_instance(self.failure_reason, FailureReason, "failure_reason")
        if (self.failure_reason is not None) is not (self.status is CollectorStatus.FAILED):
            raise SnapshotContractError("'failure_reason' existe se, e só se, o estado é 'failed'")
        inactive = (CollectorStatus.FAILED, CollectorStatus.ABSENT, CollectorStatus.DISABLED)
        if self.status in inactive and any(
            metric.availability is not Availability.UNAVAILABLE for metric in metrics
        ):
            raise SnapshotContractError("'status' exige todas as métricas 'unavailable'")
        if self.last_attempt_at is None and not disabled:
            raise SnapshotContractError("'last_attempt_at' só é ausente em 'disabled'")
        if self.status is CollectorStatus.OK and any(f.category.is_breaking for f in findings):
            raise SnapshotContractError("'drift_findings' de quebra não cabe em 'ok'")

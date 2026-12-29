"""Coletor do Claude Code: a statusline, a consulta de uso e o resultado da coleta (SPEC-5).

Funções puras. Do stdin só ficam os valores de `rate_limits`, o resumo SHA-256 do
`session_id` e o tempo de API; da consulta, os valores das duas janelas e quando ela foi
tentada. Nada mais é guardado.
"""

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from metreo.core.drift import DriftCategory, DriftFinding, Field, Obj, Scalar, check_shape
from metreo.core.merge import CollectionResult
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    Source,
    WindowKind,
)
from metreo.core.staleness import DEFAULT_POLICIES

from .claude_usage import UsageRead

STATE_VERSION = 1
MAX_SESSIONS = 32

# Chave no stdin -> (janela do contrato, duração em segundos).
WINDOWS = {"five_hour": ("5h", 18000), "seven_day": ("7d", 604800)}
_RESET_SLACK = 86400
_PERCENT_TOLERANCE = 0.001

_WINDOW_SHAPE = Obj(
    {
        "used_percentage": Field(Scalar("number")),
        "resets_at": Field(Scalar(("integer", "number")), required=False),
    }
)
_SHAPE = Obj(
    {
        "rate_limits": Field(Obj({name: Field(_WINDOW_SHAPE, required=False) for name in WINDOWS})),
        "session_id": Field(Scalar("string")),
        "cost": Field(Obj({"total_api_duration_ms": Field(Scalar("number"))})),
    }
)
_RECORDED_FAILURES = (FailureReason.INVALID_RESPONSE, FailureReason.SCHEMA_DRIFT)


class CorruptState(ValueError):
    """`capture.json` ilegível como estado, ou de versão desconhecida."""


@dataclass(frozen=True)
class WindowState:
    used_percentage: float | None = None
    resets_at: float | None = None
    captured_at: datetime | None = None
    invalid: bool = False


@dataclass(frozen=True)
class SessionState:
    digest: str
    started_at: datetime
    api_duration_ms: float
    # Últimos valores brutos enviados por esta sessão, para notar mudança.
    windows: Mapping[str, Mapping[str, float]] = field(default_factory=dict)


@dataclass(frozen=True)
class UsageState:
    """A consulta de uso: última tentativa, último sucesso e por que a última falhou."""

    attempted_at: datetime
    succeeded_at: datetime | None = None
    failure: FailureReason | None = None
    # O `claude` não foi encontrado.
    absent: bool = False

    @property
    def failed(self) -> bool:
        return self.absent or self.failure is not None


@dataclass(frozen=True)
class CaptureState:
    config_dir: str
    windows: Mapping[str, WindowState] = field(default_factory=dict)
    failure: FailureReason | None = None
    drift_findings: tuple[DriftFinding, ...] = ()
    # Da vista há mais tempo para a mais recente.
    sessions: tuple[SessionState, ...] = ()
    usage: UsageState | None = None


def apply_usage(
    state: CaptureState,
    attempted_at: datetime,
    read: UsageRead | None = None,
    failure: FailureReason | None = None,
) -> CaptureState:
    """Aplica uma consulta. Sem `read` nem `failure`, o `claude` não foi encontrado.

    Vale a leitura mais recente de cada janela, e uma falha não mexe em nenhuma.
    """
    previous = state.usage
    if read is None:
        succeeded_at = None if previous is None else previous.succeeded_at
        usage = UsageState(attempted_at, succeeded_at, failure, absent=failure is None)
        return replace(state, usage=usage)
    windows = dict(state.windows)
    for name, found in read.windows.items():
        stored = windows.get(name)
        if stored is not None and stored.captured_at and stored.captured_at > read.received_at:
            continue
        values = {"used_percentage": found.used_percentage}
        if found.resets_at is not None:
            values["resets_at"] = found.resets_at
        updated = _apply_window(stored, values, WINDOWS[name][1], read.received_at)
        if updated is not None:
            windows[name] = updated
    usage = UsageState(attempted_at, read.received_at)
    return replace(state, windows=windows, usage=usage)


def _is_recent(moment: datetime | None, now: datetime) -> bool:
    """Dentro da validade de uma leitura."""
    max_age = DEFAULT_POLICIES[Harness.CLAUDE_CODE].max_age
    return moment is not None and timedelta(0) <= now - moment <= max_age


def apply_capture(
    state: CaptureState | None,
    raw_stdin: bytes,
    config_dir: str,
    started_at: datetime,
    now: datetime,
) -> CaptureState | None:
    """Devolve o estado novo, ou `None` quando nada muda."""
    if not raw_stdin:
        return None
    if state is None or state.config_dir != config_dir:
        state = CaptureState(config_dir)
    try:
        payload = json.loads(raw_stdin.decode("utf-8"))
    except ValueError, RecursionError:
        payload = None
    if not isinstance(payload, dict):
        return replace(state, failure=FailureReason.INVALID_RESPONSE)

    session_id = payload.get("session_id")
    digest = None
    if isinstance(session_id, str):
        digest = hashlib.sha256(session_id.encode("utf-8", "surrogatepass")).hexdigest()
    known = next((s for s in state.sessions if s.digest == digest), None)
    if known is not None and started_at < known.started_at:
        return None

    cost = payload.get("cost")
    duration = cost.get("total_api_duration_ms") if isinstance(cost, dict) else None
    identified = digest is not None and _is_number(duration)

    limits = payload.get("rate_limits")
    if isinstance(limits, dict):
        limits = {key: value for key, value in limits.items() if key != "spend_limit"}
    if "rate_limits" not in payload or limits == {}:
        if not identified:
            return None
        return _remember(state, known, digest, started_at, duration, {})

    projection = {"rate_limits": limits}
    if "session_id" in payload:
        projection["session_id"] = session_id
    if "cost" in payload:
        projection["cost"] = cost
        if isinstance(cost, dict):
            projection["cost"] = {k: v for k, v in cost.items() if k == "total_api_duration_ms"}
    findings = check_shape(projection, _SHAPE)
    if any(f.category.is_breaking for f in findings) or not limits.keys() & WINDOWS.keys():
        # A sessão conta como vista, mas a base dela não muda.
        sessions = state.sessions
        if known is not None:
            sessions = (*(s for s in sessions if s is not known), known)
        return replace(
            state, failure=FailureReason.SCHEMA_DRIFT, drift_findings=findings, sessions=sessions
        )

    received = {
        name: {k: v for k, v in limits[name].items() if k in ("used_percentage", "resets_at")}
        for name in WINDOWS
        if name in limits
    }
    fresh = known is not None and (
        duration > known.api_duration_ms
        or (duration == known.api_duration_ms and _changed(known.windows, received))
    )
    state = _remember(state, known, digest, started_at, duration, received)
    if not fresh:
        return state

    windows = dict(state.windows)
    for name, values in received.items():
        updated = _apply_window(windows.get(name), values, WINDOWS[name][1], now)
        if updated is not None:
            windows[name] = updated
    return replace(state, windows=windows, failure=None, drift_findings=findings)


def _changed(
    before: Mapping[str, Mapping[str, float]], after: Mapping[str, Mapping[str, float]]
) -> bool:
    return any(
        before[name].get(key) != value
        for name, values in after.items()
        if name in before
        for key, value in values.items()
    )


def _remember(
    state: CaptureState,
    known: SessionState | None,
    digest: str,
    started_at: datetime,
    duration: float,
    received: Mapping[str, Mapping[str, float]],
) -> CaptureState:
    # Duração menor substitui a base; senão, o que deixou de vir continua lembrado.
    windows = {}
    if known is not None and duration >= known.api_duration_ms:
        windows = {name: dict(values) for name, values in known.windows.items()}
    for name, values in received.items():
        windows[name] = {**windows.get(name, {}), **values}
    session = SessionState(digest, started_at, duration, windows)
    others = tuple(s for s in state.sessions if s.digest != digest)
    return replace(state, sessions=(*others, session)[-MAX_SESSIONS:])


def _apply_window(
    stored: WindowState | None, values: Mapping[str, float], duration: int, now: datetime
) -> WindowState | None:
    """Devolve a janela nova, ou `None` quando a leitura dela é ignorada."""
    moment = now.timestamp()
    resets_at = values.get("resets_at")
    if resets_at is not None and (resets_at <= 0 or resets_at > moment + duration + _RESET_SLACK):
        resets_at = None
    if resets_at is not None and resets_at <= moment:
        return None

    used = values["used_percentage"]
    if -_PERCENT_TOLERANCE <= used <= 0:
        used = 0
    elif 100 <= used <= 100 + _PERCENT_TOLERANCE:
        used = 100
    if not 0 <= used <= 100:
        return replace(stored or WindowState(), invalid=True)

    if resets_at is None and stored is not None and (stored.resets_at or 0) > moment:
        resets_at = stored.resets_at
    return WindowState(float(used), resets_at, now)


def build_result(
    state: CaptureState | None,
    harness_present: bool,
    now: datetime,
    generation: int,
    *,
    read_failure: FailureReason | None = None,
) -> CollectionResult:
    """Converte o estado em resultado; quem lê informa leitura impossível ou corrompida."""

    def result(status: CollectorStatus, **extra) -> CollectionResult:
        return CollectionResult(
            harness=Harness.CLAUDE_CODE,
            status=status,
            attempted_at=now,
            generation=generation,
            complete_listing=False,
            **extra,
        )

    if not harness_present:
        return result(CollectorStatus.ABSENT)
    if read_failure is not None:
        return result(CollectorStatus.FAILED, failure_reason=read_failure)
    if state is None:
        return result(CollectorStatus.WAITING)
    usage = state.usage
    # A falha só da statusline não conta enquanto a última consulta boa é recente.
    consulted_at = usage.succeeded_at if usage and _is_recent(usage.succeeded_at, now) else None
    if state.failure is not None and consulted_at is None:
        findings = state.drift_findings if state.failure is FailureReason.SCHEMA_DRIFT else ()
        return result(CollectorStatus.FAILED, failure_reason=state.failure, drift_findings=findings)
    # A falha da consulta só muda o estado quando não resta leitura recente.
    if usage and usage.failed:
        if not any(_is_recent(window.captured_at, now) for window in state.windows.values()):
            if usage.absent:
                return result(CollectorStatus.ABSENT)
            return result(CollectorStatus.FAILED, failure_reason=usage.failure)

    windows = {name: state.windows[name] for name in WINDOWS if name in state.windows}
    if consulted_at is not None:
        # Vale também para um percentual inválido da statusline, se a janela tem leitura da
        # consulta ou mais nova que ela.
        windows = {
            name: replace(window, invalid=False)
            if window.captured_at is not None and window.captured_at >= consulted_at
            else window
            for name, window in windows.items()
        }
    if not any(w.used_percentage is not None or w.invalid for w in windows.values()):
        return result(CollectorStatus.WAITING)
    if all(w.invalid for w in windows.values()):
        return result(CollectorStatus.FAILED, failure_reason=FailureReason.INVALID_RESPONSE)
    return result(
        CollectorStatus.OK,
        metrics=tuple(_metric(name, window) for name, window in windows.items()),
        drift_findings=tuple(f for f in state.drift_findings if not f.category.is_breaking),
    )


def _metric(name: str, window: WindowState) -> QuotaMetric:
    label, duration = WINDOWS[name]
    usable = not window.invalid
    resets_at = None
    if usable and window.resets_at is not None:
        resets_at = datetime.fromtimestamp(window.resets_at, UTC)
    return QuotaMetric(
        identity=QuotaIdentity(
            harness=Harness.CLAUDE_CODE,
            limit_group="default",
            window=label,
            window_kind=WindowKind.FIXED,
            window_duration=duration,
            resets_at=resets_at,
        ),
        remaining_percent=round(100 - window.used_percentage, 6) if usable else None,
        availability=Availability.AVAILABLE if usable else Availability.UNAVAILABLE,
        precision=Precision.NATIVE,
        completeness=Completeness.COMPLETE,
        source=Source.CLAUDE_STATUSLINE,
        blocking=Blocking.UNKNOWN,
        observed_at=window.captured_at if usable else None,
    )


def dump_state(state: CaptureState) -> bytes:
    document = {
        "version": STATE_VERSION,
        "config_dir": state.config_dir,
        "windows": {
            name: {
                "used_percentage": window.used_percentage,
                "resets_at": window.resets_at,
                "captured_at": window.captured_at and window.captured_at.isoformat(),
                "invalid": window.invalid,
            }
            for name, window in state.windows.items()
        },
        "failure": state.failure and state.failure.value,
        "drift_findings": [
            {
                "path": list(f.path),
                "category": f.category.value,
                "expected": f.expected and list(f.expected),
                "found": f.found,
                "count": f.count,
            }
            for f in state.drift_findings
        ],
        "sessions": [
            {
                "digest": s.digest,
                "started_at": s.started_at.isoformat(),
                "api_duration_ms": s.api_duration_ms,
                "windows": s.windows,
            }
            for s in state.sessions
        ],
    }
    if state.usage is not None:
        usage = state.usage
        document["usage"] = {
            "attempted_at": usage.attempted_at.isoformat(),
            "succeeded_at": usage.succeeded_at and usage.succeeded_at.isoformat(),
            "failure": usage.failure and usage.failure.value,
            "absent": usage.absent,
        }
    return json.dumps(document).encode("ascii")


def parse_state(data: bytes) -> CaptureState:
    try:
        document = json.loads(data.decode("utf-8"))
        _check(type(document["version"]) is int and document["version"] == STATE_VERSION)
        _check(isinstance(document["config_dir"], str))
        failure = document["failure"]
        if failure is not None:
            failure = FailureReason(failure)
            _check(failure in _RECORDED_FAILURES)
        return CaptureState(
            config_dir=document["config_dir"],
            windows={
                name: _parse_window(raw)
                for name, raw in document["windows"].items()
                if name in WINDOWS
            },
            failure=failure,
            drift_findings=tuple(
                DriftFinding(
                    path=tuple(f["path"]),
                    category=DriftCategory(f["category"]),
                    expected=None if f["expected"] is None else tuple(f["expected"]),
                    found=f["found"],
                    count=f["count"],
                )
                for f in document["drift_findings"]
            ),
            sessions=tuple(_parse_session(raw) for raw in document["sessions"]),
            usage=_parse_usage(document.get("usage")),
        )
    except KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError, RecursionError:
        raise CorruptState("estado de captura inválido") from None


def _parse_window(raw: dict) -> WindowState:
    used, resets_at, invalid = raw["used_percentage"], raw["resets_at"], raw["invalid"]
    captured_at = None if raw["captured_at"] is None else _parse_moment(raw["captured_at"])
    _check(used is None or (_is_number(used) and 0 <= used <= 100))
    _check((used is None) == (captured_at is None) and isinstance(invalid, bool))
    # Sem valor, uma janela só existe marcada como inválida.
    _check(used is not None or invalid)
    if resets_at is not None:
        _check(_is_number(resets_at) and resets_at > 0)
        datetime.fromtimestamp(resets_at, UTC)
    return WindowState(used, resets_at, captured_at, invalid)


def _parse_usage(raw: dict | None) -> UsageState | None:
    if raw is None:
        return None
    succeeded_at, failure, absent = raw["succeeded_at"], raw["failure"], raw["absent"]
    _check(isinstance(absent, bool))
    return UsageState(
        _parse_moment(raw["attempted_at"]),
        None if succeeded_at is None else _parse_moment(succeeded_at),
        None if failure is None else FailureReason(failure),
        absent,
    )


def _parse_session(raw: dict) -> SessionState:
    windows = raw["windows"]
    _check(isinstance(raw["digest"], str) and _is_number(raw["api_duration_ms"]))
    _check(all(_is_number(v) for values in windows.values() for v in values.values()))
    return SessionState(
        raw["digest"], _parse_moment(raw["started_at"]), raw["api_duration_ms"], windows
    )


def _parse_moment(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    _check(moment.utcoffset() == timedelta(0))
    return moment


def _is_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def _check(condition: bool) -> None:
    if not condition:
        raise CorruptState("estado de captura inválido")

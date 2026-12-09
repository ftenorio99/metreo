"""Conversão da saída JSON do Antigravity CLI para o contrato de snapshot (SPEC-7)."""

import json
import math
import os
import re
import selectors
import signal
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from metreo.core.drift import DriftFinding, Field, ListOf, Obj, Scalar, check_shape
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
    SnapshotContractError,
    Source,
    WindowKind,
)

MAX_OUTPUT_BYTES = 1_048_576
MAX_GROUPS = 64
MAX_BUCKETS_PER_GROUP = 64
TIMEOUT = 30.0
TERMINATE_GRACE = 2.0
_READ_CHUNK = 65_536
_DURATION = re.compile(r"([1-9][0-9]{0,8})([mhd])")
_SLUG = re.compile(r"[^a-z0-9_.-]+")


class AntigravityFailure(Exception):
    """Falha sanitizada da invocação do CLI."""

    def __init__(self, reason: FailureReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


class AntigravityInterrupted(Exception):
    """Sinal recebido durante a consulta."""

    def __init__(self, signum: int) -> None:
        self.signum = signum
        super().__init__(signum)


class _Cancellation(Protocol):
    def fileno(self) -> int: ...

    def requested(self) -> int | None: ...


class _DuplicateKey(ValueError):
    pass


_WINDOW = Obj(
    {
        "id": Field(Scalar("string")),
        "window": Field(Scalar("string")),
        "remaining_fraction": Field(Scalar("number")),
        "reset_time": Field(Scalar("string", nullable=True), required=False),
    }
)
_GROUP = Obj(
    {
        "name": Field(Scalar("string")),
        "description": Field(Scalar("string", nullable=True), required=False),
        "buckets": Field(ListOf(_WINDOW)),
    }
)
SHAPE = Obj(
    {
        "status": Field(Scalar("string")),
        "command": Field(Obj({"data": Field(Obj({"groups": Field(ListOf(_GROUP))}))})),
    }
)


def failure_result(
    status: CollectorStatus,
    reason: FailureReason | None = None,
    *,
    attempted_at: datetime,
    generation: int,
) -> CollectionResult:
    """Cria um resultado sem métricas para ausência ou falha."""
    return CollectionResult(
        harness=Harness.ANTIGRAVITY,
        status=status,
        attempted_at=attempted_at,
        generation=generation,
        failure_reason=reason,
    )


def build_result(
    body: object, *, attempted_at: datetime, observed_at: datetime, generation: int
) -> CollectionResult:
    """Valida e converte o JSON de agy usage --json."""

    def failed(reason: FailureReason, findings: tuple[DriftFinding, ...] = ()) -> CollectionResult:
        return CollectionResult(
            harness=Harness.ANTIGRAVITY,
            status=CollectorStatus.FAILED,
            attempted_at=attempted_at,
            generation=generation,
            failure_reason=reason,
            drift_findings=findings,
        )

    findings = check_shape(body, SHAPE)
    if any(finding.category.is_breaking for finding in findings):
        return failed(FailureReason.SCHEMA_DRIFT, findings)
    assert isinstance(body, Mapping)

    if body["status"] != "SUCCESS":
        return failed(FailureReason.PROCESS_ERROR)

    groups = body["command"]["data"]["groups"]
    if len(groups) > MAX_GROUPS or any(
        len(group["buckets"]) > MAX_BUCKETS_PER_GROUP for group in groups
    ):
        return failed(FailureReason.INVALID_RESPONSE)

    prepared: list[tuple[str, Mapping, tuple[str, WindowKind, int | None]]] = []
    group_names: list[str] = []
    for group in groups:
        slug = _SLUG.sub("-", group["name"].lower()).strip("-")
        buckets = group["buckets"]
        ids = [bucket["id"] for bucket in buckets]
        if any(bucket_id.startswith("gemini-") for bucket_id in ids):
            prefix = "gemini"
        elif any(bucket_id.startswith("3p-") for bucket_id in ids):
            prefix = "claude-agy"
        else:
            prefix = "agy"
        limit_group = f"{prefix}-{slug}"
        if not slug or len(limit_group) > 64:
            return failed(FailureReason.INVALID_RESPONSE)
        group_names.append(limit_group)
        for bucket in buckets:
            window = _window(bucket["window"])
            if window is None:
                return failed(FailureReason.INVALID_RESPONSE)
            prepared.append((limit_group, bucket, window))

    if any(count > 1 for count in Counter(group_names).values()):
        return failed(FailureReason.INVALID_RESPONSE)

    series_keys = [(limit_group, window[0]) for limit_group, _bucket, window in prepared]
    if any(count > 1 for count in Counter(series_keys).values()):
        return failed(FailureReason.INVALID_RESPONSE)

    if not prepared:
        return CollectionResult(
            harness=Harness.ANTIGRAVITY,
            status=CollectorStatus.WAITING,
            attempted_at=attempted_at,
            generation=generation,
        )

    metrics: list[QuotaMetric] = []
    for limit_group, bucket, (name, kind, duration) in prepared:
        resets_at = _reset_time(bucket.get("reset_time"))
        if resets_at is _OMIT:
            continue
        fraction = bucket["remaining_fraction"]
        if isinstance(fraction, bool) or not isinstance(fraction, (int, float)):
            return failed(FailureReason.INVALID_RESPONSE)
        if isinstance(fraction, float) and not math.isfinite(fraction):
            return failed(FailureReason.SCHEMA_DRIFT, findings)
        has_value = 0 <= fraction <= 1
        remaining = fraction * 100 if has_value else None
        try:
            identity = QuotaIdentity(
                harness=Harness.ANTIGRAVITY,
                account=None,
                limit_group=limit_group,
                window=name,
                window_kind=kind,
                window_duration=duration,
                resets_at=resets_at,
            )
        except SnapshotContractError:
            continue
        metrics.append(
            QuotaMetric(
                identity=identity,
                remaining_percent=remaining,
                availability=(Availability.AVAILABLE if has_value else Availability.UNAVAILABLE),
                precision=Precision.NATIVE,
                completeness=Completeness.COMPLETE,
                source=Source.AGY_USAGE,
                blocking=Blocking.UNKNOWN,
                observed_at=observed_at if has_value else None,
            )
        )

    if not metrics:
        return failed(FailureReason.INVALID_RESPONSE)
    return CollectionResult(
        harness=Harness.ANTIGRAVITY,
        status=CollectorStatus.OK,
        attempted_at=attempted_at,
        generation=generation,
        metrics=tuple(metrics),
        complete_listing=False,
        drift_findings=findings,
    )


def _window(value: str) -> tuple[str, WindowKind, int | None] | None:
    if not value:
        return None
    if value == "weekly":
        return ("7d", WindowKind.FIXED, 604_800)
    if value == "5h":
        return ("5h", WindowKind.FIXED, 18_000)
    match = _DURATION.fullmatch(value)
    if match is None:
        return ("unknown", WindowKind.UNKNOWN, None)
    amount = int(match[1])
    unit = match[2]
    if (unit == "m" and amount % 60 == 0) or (unit == "h" and amount % 24 == 0):
        return None
    seconds = amount * {"m": 60, "h": 3_600, "d": 86_400}[unit]
    return (value, WindowKind.FIXED, seconds)


_OMIT = object()
_EPOCH_SENTINEL = "1970-01-01T00:00:00Z"


def _reset_time(value: str | None) -> datetime | None | object:
    if value is None or value == _EPOCH_SENTINEL:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return _OMIT
        return parsed.astimezone(UTC).replace(microsecond=0)
    except OverflowError, OSError, ValueError:
        return _OMIT


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey
        result[key] = value
    return result


def _parse_json(raw: bytes) -> object:
    try:
        text = raw.decode("utf-8")
        return json.loads(text, object_pairs_hook=_unique_object)
    except UnicodeDecodeError, ValueError, RecursionError:
        raise AntigravityFailure(FailureReason.INVALID_RESPONSE) from None


def read_usage(
    executable: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float = TIMEOUT,
    monotonic: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    cancel: _Cancellation | None = None,
) -> tuple[object, datetime]:
    """Executa uma consulta única, com saída limitada e limpeza do grupo de processos."""
    deadline = monotonic() + timeout
    try:
        process = subprocess.Popen(
            [executable, "usage", "--json"],
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=cwd,
            env=dict(env),
            close_fds=True,
            start_new_session=True,
        )
    except OSError:
        raise AntigravityFailure(FailureReason.PROCESS_ERROR) from None

    assert process.stdout is not None
    descriptor = process.stdout.fileno()
    output = bytearray()
    eof = False
    interrupted: int | None = None
    failure: FailureReason | None = None
    try:
        os.set_blocking(descriptor, False)
        with selectors.DefaultSelector() as selector:
            selector.register(descriptor, selectors.EVENT_READ, "stdout")
            if cancel is not None:
                selector.register(cancel.fileno(), selectors.EVENT_READ, "signal")
            while not eof or process.poll() is None:
                if cancel is not None and cancel.requested() is not None:
                    interrupted = cancel.requested()
                    break
                remaining = deadline - monotonic()
                if remaining <= 0:
                    failure = FailureReason.TIMEOUT
                    break
                events = selector.select(min(remaining, 0.05))
                for key, _ in events:
                    if key.data == "signal":
                        try:
                            os.read(key.fd, 4096)
                        except BlockingIOError:
                            pass
                        if cancel is not None and cancel.requested() is not None:
                            interrupted = cancel.requested()
                            break
                    else:
                        try:
                            chunk = os.read(
                                descriptor, min(_READ_CHUNK, MAX_OUTPUT_BYTES + 1 - len(output))
                            )
                        except BlockingIOError:
                            continue
                        if not chunk:
                            eof = True
                            selector.unregister(descriptor)
                        else:
                            output.extend(chunk)
                            if len(output) > MAX_OUTPUT_BYTES:
                                failure = FailureReason.INVALID_RESPONSE
                                break
                if interrupted is not None or failure is not None:
                    break
    except OSError:
        failure = FailureReason.PROCESS_ERROR
    finally:
        process.stdout.close()
        _terminate_group(process, monotonic=monotonic)

    if interrupted is not None:
        raise AntigravityInterrupted(interrupted)
    if cancel is not None and cancel.requested() is not None:
        raise AntigravityInterrupted(cancel.requested())
    if failure is not None:
        raise AntigravityFailure(failure)
    if process.returncode != 0:
        raise AntigravityFailure(FailureReason.PROCESS_ERROR)
    received_at = now()
    return _parse_json(bytes(output)), received_at


def _terminate_group(process: subprocess.Popen[bytes], *, monotonic: Callable[[], float]) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    end = monotonic() + TERMINATE_GRACE
    while monotonic() < end:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            break
        try:
            process.wait(timeout=min(0.05, max(0.0, end - monotonic())))
        except subprocess.TimeoutExpired:
            pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=TERMINATE_GRACE)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()

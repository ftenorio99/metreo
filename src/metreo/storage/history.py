"""Histórico limitado de observações de franquia (SPEC-9)."""

from datetime import datetime

from metreo.core.serialization import _metric_from_dict, _metric_to_dict
from metreo.core.snapshot import Harness, QuotaMetric
from metreo.core.validation import to_utc
from metreo.storage import files, records


def _key(metric: QuotaMetric) -> tuple:
    identity = metric.identity
    return (identity.harness.value, identity.account or "", identity.limit_group, identity.window)


def _validate(metric: QuotaMetric, harness: Harness, now: datetime) -> None:
    if (
        not isinstance(metric, QuotaMetric)
        or metric.identity.harness is not harness
        or not metric.has_value
        or metric.observed_at is None
        or metric.observed_at > now
    ):
        raise ValueError("observação inválida")


def _load(path, harness: Harness, now: datetime) -> list[QuotaMetric]:
    result = []
    seen = set()
    try:
        for entry in records.read_entries(path):
            metric = _metric_from_dict(entry, harness)
            _validate(metric, harness, now)
            key = (_key(metric), metric.observed_at)
            if key in seen:
                raise ValueError
            seen.add(key)
            result.append(metric)
    except ValueError, TypeError, KeyError, OverflowError:
        raise records.CorruptState("histórico inválido") from None
    return sorted(result, key=lambda m: (m.observed_at, _key(m)))


@records.sanitize_io
def read_history(harness: Harness, now: datetime) -> tuple[QuotaMetric, ...]:
    if not isinstance(harness, Harness):
        raise ValueError("harness inválido")
    now = to_utc(now, "now")
    path = files.state_dir() / harness.value / "history.json"
    return tuple(m for m in _load(path, harness, now) if m.observed_at >= now - records.RETENTION)


@records.sanitize_io
def append_history(harness: Harness, metrics: tuple[QuotaMetric, ...], now: datetime) -> None:
    if not isinstance(harness, Harness) or not isinstance(metrics, (tuple, list)):
        raise ValueError("histórico inválido")
    now = to_utc(now, "now")
    for metric in metrics:
        _validate(metric, harness, now)
    directory = files.state_dir() / harness.value
    files.ensure_private_dir(directory)
    with records.lock(directory / "history.lock"):
        path = directory / "history.json"
        previous = _load(path, harness, now)
        by_key = {(_key(m), m.observed_at): m for m in previous}
        for metric in metrics:
            key = (_key(metric), metric.observed_at)
            if key in by_key and by_key[key] != metric:
                raise ValueError("observação conflitante")
            by_key[key] = metric
        kept = sorted(
            (m for m in by_key.values() if m.observed_at >= now - records.RETENTION),
            key=lambda m: (m.observed_at, _key(m)),
        )[-records.MAX_ENTRIES :]
        records.write_entries(path, [_metric_to_dict(m) for m in kept])

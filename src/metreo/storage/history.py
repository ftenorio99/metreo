"""Histórico limitado de observações de franquia (SPEC-9)."""

import re
from dataclasses import replace
from datetime import datetime

from metreo.core.serialization import _metric_from_dict, _metric_to_dict
from metreo.core.snapshot import Harness, QuotaIdentity, QuotaMetric
from metreo.core.validation import to_utc
from metreo.storage import files, history_key, records

_PSEUDONYM = re.compile(r"[0-9a-f]{64}")


def _key(metric: QuotaMetric) -> tuple:
    identity = metric.identity
    return (identity.harness.value, identity.account or "", identity.limit_group, identity.window)


def _validate(metric: QuotaMetric, harness: Harness, now: datetime | None) -> None:
    # Com now=None (entradas já gravadas), um horário posterior ao relógio atual não é
    # corrupção: o relógio pode ter regredido (NTP, suspensão). Só a entrada é recusada.
    if (
        not isinstance(metric, QuotaMetric)
        or metric.identity.harness is not harness
        or not metric.has_value
        or metric.observed_at is None
        or (now is not None and metric.observed_at > now)
    ):
        raise ValueError("observação inválida")


def _load(path, harness: Harness, key: bytes) -> list[QuotaMetric]:
    result = []
    seen = set()
    try:
        for entry in records.read_entries(path, key_check=history_key.fingerprint(key)):
            metric = _metric_from_dict(entry, harness)
            _validate(metric, harness, None)
            identity = metric.identity
            if _PSEUDONYM.fullmatch(identity.limit_group) is None or (
                identity.account is not None and _PSEUDONYM.fullmatch(identity.account) is None
            ):
                raise ValueError
            entry_key = (_key(metric), metric.observed_at)
            if entry_key in seen:
                raise ValueError
            seen.add(entry_key)
            result.append(metric)
    except ValueError, TypeError, KeyError, OverflowError:
        raise records.CorruptState("histórico inválido") from None
    return sorted(result, key=lambda m: (m.observed_at, _key(m)))


@records.sanitize_io
def pseudonymize_identity(identity: QuotaIdentity) -> QuotaIdentity:
    key = history_key.get_key(create=False)
    if key is None:
        raise history_key.HistoryKeyError("chave do histórico ausente")
    return history_key.pseudonymize(identity, key)


@records.sanitize_io
def read_history(
    harness: Harness, now: datetime, identity: QuotaIdentity | None = None
) -> tuple[QuotaMetric, ...]:
    if not isinstance(harness, Harness):
        raise ValueError("harness inválido")
    if identity is not None and (
        not isinstance(identity, QuotaIdentity) or identity.harness is not harness
    ):
        raise ValueError("identidade inválida")
    now = to_utc(now, "now")
    path = files.state_dir() / harness.value / "history.json"
    key = history_key.get_key(create=False)
    if key is None:
        return ()
    pseudonym = None if identity is None else history_key.pseudonymize(identity, key)
    return tuple(
        m
        for m in _load(path, harness, key)
        if now - records.RETENTION <= m.observed_at <= now
        and (pseudonym is None or m.identity.series_key == pseudonym.series_key)
    )


@records.sanitize_io
def read_history_by_pseudonym(
    harness: Harness, identity: QuotaIdentity, now: datetime
) -> tuple[QuotaMetric, ...]:
    if not isinstance(identity, QuotaIdentity) or identity.harness is not harness:
        raise ValueError("identidade inválida")
    return tuple(
        m for m in read_history(harness, now) if m.identity.series_key == identity.series_key
    )


@records.sanitize_io
def append_history(harness: Harness, metrics: tuple[QuotaMetric, ...], now: datetime) -> None:
    if not isinstance(harness, Harness) or not isinstance(metrics, (tuple, list)):
        raise ValueError("histórico inválido")
    now = to_utc(now, "now")
    for metric in metrics:
        _validate(metric, harness, now)
    key = history_key.get_key(create=True)
    assert key is not None
    pseudonyms = tuple(
        replace(m, identity=history_key.pseudonymize(m.identity, key)) for m in metrics
    )
    directory = files.state_dir() / harness.value
    files.ensure_private_dir(directory)
    with records.lock(directory / "history.lock"):
        path = directory / "history.json"
        previous = _load(path, harness, key)
        by_key = {(_key(m), m.observed_at): m for m in previous}
        for metric in pseudonyms:
            entry_key = (_key(metric), metric.observed_at)
            if entry_key in by_key and by_key[entry_key] != metric:
                raise ValueError("observação conflitante")
            by_key[entry_key] = metric
        kept = sorted(
            (m for m in by_key.values() if m.observed_at >= now - records.RETENTION),
            key=lambda m: (m.observed_at, _key(m)),
        )[-records.MAX_ENTRIES :]
        records.write_entries(
            path, [_metric_to_dict(m) for m in kept], key_check=history_key.fingerprint(key)
        )

"""Estado persistente do motor de alertas, compartilhado entre interfaces (issue #16, ADR 0005).

`refresh` avalia e grava sob `alerts/state.lock`; `read` só lê, pois a gravação é atômica.
As franquias (`quota.json`) e os incidentes (`incidents.json`) falham separadamente. Nenhum dos
dois levanta exceção por falha de estado: o erro vai no `AlertView`.

As funções de avaliação chegam como argumento porque `storage` não importa `intelligence`.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from metreo.core.alerts import (
    INCIDENT_KINDS,
    AccountRecord,
    AlertError,
    AlertRecord,
    AlertView,
    EventRecord,
    IncidentRecord,
    PaceSetting,
    SeriesRecord,
    build_view,
    from_entry,
    to_entry,
)
from metreo.core.provider_health import Provider
from metreo.core.snapshot import CollectorStatus, Harness
from metreo.core.validation import to_utc
from metreo.storage import files, history_key, provider_health, records, snapshots

_QUOTA = "quota.json"
_INCIDENTS = "incidents.json"
_KEY_CHECK = re.compile(r"[0-9a-f]{64}")

Evaluate = Callable[..., tuple[tuple[AlertRecord, ...], tuple[EventRecord, ...]]]


def refresh(
    evaluate_quota: Evaluate, evaluate_incidents: Evaluate, clock: Callable[[], datetime]
) -> AlertView:
    """Avalia o estado persistido, grava o que mudou e devolve a visão resultante."""
    # Ensaio sem dados: um parâmetro inválido da avaliação falha antes de tocar no disco.
    evaluate_quota((), {}, clock())
    state = files.state_dir()
    directory = state / "alerts"
    try:
        key, quota_error = _key_for_refresh(state)
        files.ensure_private_dir(directory)
        with records.lock(directory / "state.lock"):
            # Relógio, snapshots e saúde vêm depois da trava: quem esperou por ela não pode
            # avaliar um estado mais antigo que o já avaliado.
            now = to_utc(clock(), "now")
            reads = snapshots.read_all(state)
            health = provider_health.read_all(state)
            quota: tuple[AlertRecord, ...] = ()
            if key is not None:
                try:
                    pseudonyms = _pseudonymized(reads, key)
                    quota = _update(
                        directory / _QUOTA,
                        lambda old: evaluate_quota(old, pseudonyms, now),
                        history_key.fingerprint(key),
                    )
                except OSError as error:
                    quota_error = _classify(error)
            incidents: tuple[AlertRecord, ...] = ()
            incident_error = None
            try:
                current = {provider: read.health for provider, read in health.items()}
                incidents = _update(
                    directory / _INCIDENTS, lambda old: evaluate_incidents(old, current, now)
                )
            except OSError as error:
                incident_error = _classify(error)
            return _view((*quota, *incidents), now, reads, health, key, quota_error, incident_error)
    except OSError as error:
        failure = _classify(error)
        return AlertView(quota_error=failure, incident_error=failure)


def read(clock: Callable[[], datetime], *, quota: bool = True) -> AlertView:
    """Os alertas e eventos que a última avaliação deixou, sem avaliar nem gravar.

    Com `quota=False`, só os incidentes: `quota.json` não é lido e o cofre não é consultado.
    """
    now = to_utc(clock(), "now")
    state = files.state_dir()
    directory = state / "alerts"
    reads = snapshots.read_all(state)
    health = provider_health.read_all(state)

    key, found, quota_error = None, (), None
    try:
        if quota and (directory / _QUOTA).exists():
            key = history_key.get_key(create=False)
            if key is None:
                quota_error = AlertError.KEY_UNAVAILABLE
            else:
                found = _load(directory / _QUOTA, history_key.fingerprint(key))
    except OSError as error:
        quota_error = _classify(error)

    incidents, incident_error = (), None
    try:
        incidents = _load(directory / _INCIDENTS, None)
    except OSError as error:
        incident_error = _classify(error)
    return _view((*found, *incidents), now, reads, health, key, quota_error, incident_error)


def _key_for_refresh(state: Path) -> tuple[bytes | None, AlertError | None]:
    """A chave só é pedida ao cofre quando há franquia a avaliar ou estado de franquias."""
    stored = (state / "alerts" / _QUOTA).exists()
    reads = snapshots.read_all(state)
    if not stored and not any(r.snapshot and r.snapshot.metrics for r in reads.values()):
        return None, None
    try:
        # Com estado já gravado, uma chave nova não o leria: nunca é criada outra.
        key = history_key.get_key(create=not stored)
    except OSError as error:
        return None, _classify(error)
    return key, None if key is not None else AlertError.KEY_UNAVAILABLE


def _classify(error: OSError) -> AlertError:
    match error:
        case history_key.HistoryKeyError():
            return AlertError.KEY_UNAVAILABLE
        case records.CorruptState():
            return AlertError.CORRUPT_STATE
        case records.StorageLimit():
            return AlertError.STORAGE_LIMIT
        case files.LockTimeout():
            return AlertError.LOCK_TIMEOUT
        case _:
            return AlertError.UNREADABLE


def _load(path: Path, key_check: str | None) -> tuple[AlertRecord, ...]:
    """`key_check` identifica o arquivo das franquias; o dos incidentes não o tem."""
    try:
        entries = records.read_entries(path, key_check=key_check)
    except records.CorruptState:
        if key_check is not None and _made_with_another_key(path, key_check):
            raise history_key.HistoryKeyError("chave dos alertas divergente") from None
        raise
    allowed = (
        (IncidentRecord, EventRecord)
        if key_check is None
        else (SeriesRecord, AccountRecord, EventRecord, PaceSetting)
    )
    found: dict = {}
    try:
        for entry in entries:
            record = from_entry(entry)
            identity = (type(record), record.key)
            if not isinstance(record, allowed) or identity in found:
                raise ValueError
            if isinstance(record, EventRecord) and (record.kind in INCIDENT_KINDS) != (
                key_check is None
            ):
                raise ValueError
            found[identity] = record
    except ValueError, TypeError, KeyError, OverflowError:
        raise records.CorruptState("estado de alertas inválido") from None
    return tuple(found.values())


def _made_with_another_key(path: Path, key_check: str) -> bool:
    """Um arquivo íntegro de outra chave não é corrupção: a chave é que diverge."""
    with path.open("rb") as stream:
        raw = stream.read(records.MAX_BYTES + 1)
    if len(raw) > records.MAX_BYTES:
        return False
    try:
        doc = json.loads(raw.decode("utf-8"))
    except UnicodeError, ValueError, RecursionError:
        return False
    if not isinstance(doc, dict) or doc.get("schema_version") != 1:
        return False
    other = doc.get("key_check")
    return isinstance(other, str) and bool(_KEY_CHECK.fullmatch(other)) and other != key_check


def _update(
    path: Path,
    evaluate: Callable[[tuple[AlertRecord, ...]], tuple],
    key_check: str | None = None,
) -> tuple[AlertRecord, ...]:
    old = _load(path, key_check)
    new, _ = evaluate(old)
    entries = _ordered(new)
    if entries != _ordered(old):
        if len(entries) > records.MAX_ENTRIES:
            raise records.StorageLimit("limite de alertas atingido")
        records.write_entries(path, entries, key_check=key_check)
    return new


def _ordered(found: tuple[AlertRecord, ...]) -> list[dict]:
    return sorted((to_entry(r) for r in found), key=lambda e: json.dumps(e, sort_keys=True))


def _pseudonymized(reads: Mapping[Harness, snapshots.SnapshotRead], key: bytes) -> dict:
    result = {}
    for harness, found in reads.items():
        snapshot = found.snapshot
        if snapshot is not None:
            metrics = tuple(
                replace(m, identity=history_key.pseudonymize(m.identity, key))
                for m in snapshot.metrics
            )
            snapshot = replace(snapshot, metrics=metrics)
        result[harness] = snapshot
    return result


def _view(
    found: tuple[AlertRecord, ...],
    now: datetime,
    reads: Mapping[Harness, snapshots.SnapshotRead],
    health: Mapping[Provider, provider_health.HealthRead],
    key: bytes | None,
    quota_error: AlertError | None,
    incident_error: AlertError | None,
) -> AlertView:
    series: dict = {}
    accounts: dict = {}
    disabled = set()
    for harness, read_result in reads.items():
        snapshot = read_result.snapshot
        if snapshot is None:
            continue
        if snapshot.status is CollectorStatus.DISABLED:
            disabled.add(harness)
        if key is None:
            continue
        for metric in snapshot.metrics:
            pseudonym = history_key.pseudonymize(metric.identity, key)
            series[pseudonym.series_key] = metric.identity
            accounts.setdefault((harness, pseudonym.account), metric.identity)
    incidents = {
        (provider, incident.id): incident
        for provider, read_result in health.items()
        if read_result.health is not None
        for incident in read_result.health.incidents
    }
    active, events = build_view(
        found,
        now,
        series=series,
        accounts=accounts,
        disabled=frozenset(disabled),
        incidents=incidents,
    )
    return AlertView(active, events, quota_error, incident_error)

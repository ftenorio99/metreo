"""Persistência, concorrência e falhas do motor de alertas (issue #16)."""

import json
import multiprocessing
import os
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest

from metreo.core.alerts import AlertError, AlertKind, AlertView
from metreo.core.provider_health import (
    Provider,
    ProviderHealth,
    ProviderIncident,
    QueryResult,
    Scope,
    Severity,
)
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorSnapshot,
    CollectorStatus,
    Completeness,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    Source,
    WindowKind,
)
from metreo.intelligence.alerts import evaluate_incidents, evaluate_quota
from metreo.storage import alerts, dedup, files, provider_health, records, secret_store, snapshots

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
ACCOUNT = "synthetic-secret-account"
GROUP = "synthetic-secret-group"
TITLE = "synthetic incident title"
LINK = "https://status.example/synthetic-link"


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    vault = tmp_path / "fake-vault"

    def lookup(attributes, *, environ):
        return vault.read_text() if vault.exists() else None

    def store(attributes, label, secret, *, environ):
        vault.write_text(secret)

    monkeypatch.setattr(secret_store, "lookup_strict", lookup)
    monkeypatch.setattr(secret_store, "store", store)
    return tmp_path / "xdg" / "metreo"


def quota_metric(remaining=9, at=NOW, *, window="5h", blocking=Blocking.FREE):
    return QuotaMetric(
        identity=QuotaIdentity(
            harness=Harness.CODEX_CLI,
            account=ACCOUNT,
            limit_group=GROUP,
            window=window,
            window_kind=WindowKind.FIXED,
            window_duration={"5h": 18000, "7d": 604800}[window],
            resets_at=NOW + timedelta(hours=4),
        ),
        remaining_percent=remaining,
        availability=Availability.AVAILABLE,
        precision=Precision.NATIVE,
        completeness=Completeness.COMPLETE,
        source=Source.CODEX_APP_SERVER,
        blocking=blocking,
        observed_at=at,
    )


def write_snapshot(state, remaining=9, at=NOW, *, metrics=None, status=CollectorStatus.OK):
    directory = state / "codex_cli"
    directory.mkdir(parents=True, exist_ok=True)
    snapshots.save_snapshot(
        directory / "snapshot.json",
        CollectorSnapshot(
            harness=Harness.CODEX_CLI,
            generation=1,
            status=status,
            status_at=at,
            last_attempt_at=at,
            metrics=metrics or (quota_metric(remaining, at),),
        ),
    )


def write_health(state, at=NOW):
    incident = ProviderIncident(
        id="abc",
        title=TITLE,
        severity=Severity.MINOR,
        scope=Scope.PROVIDER,
        started_at=NOW,
        updated_at=None,
        resolved_at=None,
        link=LINK,
    )
    provider_health.directory(state, Provider.OPENAI).mkdir(parents=True, exist_ok=True)
    provider_health.save(
        state,
        ProviderHealth(
            provider=Provider.OPENAI,
            result=QueryResult.OK,
            incidents=(incident,),
            last_attempt_at=at,
            last_success_at=at,
        ),
    )


def refresh(at=NOW, **options):
    return alerts.refresh(partial(evaluate_quota, **options), evaluate_incidents, lambda: at)


def read(at=NOW):
    return alerts.read(lambda: at)


def kinds(view):
    return sorted(event.kind for event in view.events)


def engine_files(state):
    return {
        path.name: path.read_bytes()
        for path in (state / "alerts").glob("*.json")
        if path.name != "dedup.json"
    }


BOTH = sorted([AlertKind.QUOTA_CRITICAL, AlertKind.INCIDENT_OPENED])


def test_read_returns_what_the_last_refresh_left_without_writing(state):
    assert read() == AlertView()
    assert not state.exists()
    write_snapshot(state)
    write_health(state)
    view = refresh(deficit_threshold=50)
    assert view.quota_error is view.incident_error is None
    assert kinds(view) == sorted([*BOTH, AlertKind.PACE_DEFICIT])
    before = engine_files(state)
    with files.locked(state / "alerts/state.lock", float("inf")):
        assert read() == view
    assert engine_files(state) == before
    identity = next(a.identity for a in view.active if a.kind is AlertKind.QUOTA_CRITICAL)
    assert (identity.account, identity.limit_group) == (ACCOUNT, GROUP)
    (incident,) = [a for a in view.active if a.kind is AlertKind.INCIDENT_OPENED]
    assert incident.incident.title == TITLE


def test_refresh_and_read_list_the_alerts_in_the_same_order(state):
    windows = ("7d", "5h")
    write_snapshot(state, metrics=tuple(quota_metric(50, window=w) for w in windows))
    refresh()
    blocked = [quota_metric(window=w, blocking=Blocking.BLOCKED) for w in windows]
    write_snapshot(state, metrics=tuple(blocked))
    view = refresh()
    assert sorted(alert.kind for alert in view.active) == sorted(
        [AlertKind.BLOCKED, AlertKind.QUOTA_CRITICAL, AlertKind.QUOTA_CRITICAL]
    )
    assert read() == view


def test_disabled_harness_hides_its_alerts_without_a_new_event(state):
    write_snapshot(state)
    first = refresh()
    assert [alert.kind for alert in first.active] == [AlertKind.QUOTA_CRITICAL]
    metric = replace(quota_metric(), availability=Availability.UNAVAILABLE)
    later = NOW + timedelta(seconds=1)
    write_snapshot(state, at=later, metrics=(metric,), status=CollectorStatus.DISABLED)
    for view in (refresh(later), read(later)):
        assert view.quota_error is None
        assert view.active == ()
        assert [event.id for event in view.events] == [event.id for event in first.events]


def test_events_reach_every_interface_for_a_day_and_one_claims_them(state):
    write_snapshot(state)
    write_health(state)
    first = refresh()
    write_snapshot(state, at=NOW + timedelta(hours=1))
    assert refresh(NOW + timedelta(hours=1)).events == first.events
    day = NOW + timedelta(hours=24)
    assert [e.id for e in read(day).events] == [e.id for e in first.events]
    assert read(day + timedelta(seconds=1)).events == ()
    event = first.events[0]
    assert len(event.id) == 64
    assert [dedup.claim(event.id, NOW), dedup.claim(event.id, NOW)] == [True, False]


def _refresh_worker(queue, barrier, at):
    original = records.read_entries

    def slow_read(*args, **kwargs):
        # Alarga o intervalo entre ler e gravar: sem a trava, os processos se atropelariam.
        entries = original(*args, **kwargs)
        time.sleep(0.05)
        return entries

    records.read_entries = slow_read
    barrier.wait(10)
    queue.put([event.id for event in refresh(at).events])


def test_concurrent_processes_generate_each_occurrence_once(state):
    write_snapshot(state)
    write_health(state)
    context = multiprocessing.get_context("fork")
    queue, barrier = context.Queue(), context.Barrier(6)
    # O `id` depende do instante: com relógios diferentes, uma ocorrência repetida apareceria.
    children = [
        context.Process(
            target=_refresh_worker, args=(queue, barrier, NOW + timedelta(microseconds=i))
        )
        for i in range(6)
    ]
    for child in children:
        child.start()
    results = [queue.get(timeout=20) for _ in children]
    for child in children:
        child.join(10)
        assert child.exitcode == 0
    # Todos veem os mesmos dois eventos: nenhum foi gerado de novo.
    assert len({tuple(result) for result in results}) == 1
    assert len(results[0]) == 2
    before = engine_files(state)
    last = context.Process(
        target=_refresh_worker, args=(queue, context.Barrier(1), NOW + timedelta(seconds=1))
    )
    last.start()
    assert queue.get(timeout=20) == results[0]
    last.join(10)
    assert engine_files(state) == before


def _waiting_worker(queue, go, ready, moment):
    go.wait(20)
    original = records.lock

    def signalling_lock(path):
        if path.name == "state.lock":
            ready.set()
        return original(path)

    records.lock = signalling_lock
    queue.put(
        alerts.refresh(
            evaluate_quota,
            evaluate_incidents,
            lambda: datetime.fromtimestamp(moment.value, UTC),
        )
    )


@pytest.mark.parametrize(
    ("older", "newer", "expected"),
    [(9, 50, [AlertKind.INCIDENT_OPENED]), (50, 9, BOTH)],
)
def test_data_and_clock_are_read_after_the_engine_lock(state, older, newer, expected):
    write_snapshot(state, remaining=50)
    refresh()
    write_snapshot(state, remaining=older, at=NOW + timedelta(seconds=1))
    later = NOW + timedelta(seconds=30)
    context = multiprocessing.get_context("fork")
    queue, go, ready = context.Queue(), context.Event(), context.Event()
    moment = context.Value("d", (NOW + timedelta(seconds=1)).timestamp())
    child = context.Process(target=_waiting_worker, args=(queue, go, ready, moment))
    # Criado antes da trava: um `fork` com ela aberta a herdaria.
    child.start()
    calls = []

    def clock():
        calls.append(None)
        # A primeira leitura é a do ensaio; a segunda ocorre já com a trava.
        if len(calls) == 2:
            go.set()
            assert ready.wait(4)
            # Com o outro à espera, chegam dados mais novos, que este processo avalia.
            write_snapshot(state, remaining=newer, at=later)
            write_health(state, at=later)
            moment.value = later.timestamp()
        return later

    view = alerts.refresh(evaluate_quota, evaluate_incidents, clock)
    assert kinds(view) == expected
    assert sorted(alert.kind for alert in view.active) == expected
    assert all(alert.current for alert in view.active)
    before = engine_files(state)
    assert queue.get(timeout=20) == view
    child.join(10)
    assert child.exitcode == 0
    assert engine_files(state) == before


def test_unreadable_harness_or_provider_does_not_stop_the_others(state):
    write_snapshot(state)
    write_health(state)
    broken = [
        state / Harness.CLAUDE_CODE / "snapshot.json",
        provider_health.directory(state, Provider.ANTHROPIC) / "health.json",
    ]
    for path in broken:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{broken")
    assert snapshots.read_all(state)[Harness.CLAUDE_CODE].error is not None
    assert provider_health.read_all(state)[Provider.ANTHROPIC].error is not None
    view = refresh()
    assert view.quota_error is view.incident_error is None
    assert kinds(view) == BOTH


def test_files_are_private_and_hold_no_original_identity(state, monkeypatch):
    write_snapshot(state)
    write_health(state)
    seen = []
    original = files.os.replace

    def recording_replace(source, target):
        with open(source, "rb") as stream:
            seen.append(stream.read())
        original(source, target)

    monkeypatch.setattr(files.os, "replace", recording_replace)
    previous = os.umask(0)
    try:
        refresh(deficit_threshold=50)
    finally:
        os.umask(previous)
    directory = state / "alerts"
    assert directory.stat().st_mode & 0o777 == 0o700
    for path in directory.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600
    written = b"".join([*seen, *engine_files(state).values()])
    for secret in (ACCOUNT, GROUP, TITLE, LINK):
        assert secret.encode() not in written
    (directory / "quota.json").write_text(f'{{"{ACCOUNT}":')
    with pytest.raises(records.CorruptState) as error:
        alerts._load(directory / "quota.json", "0" * 64)
    assert ACCOUNT not in repr(error.value) + str(error.value.__context__ or "")


def _read_worker(queue, at):
    queue.put(read(at))


def test_missing_reset_is_seen_by_a_read_in_another_process(state):
    """Issue #17, CA24."""
    write_snapshot(state)
    refresh()
    later = NOW + timedelta(hours=5)
    assert read(later).active == ()
    metric = quota_metric(at=later)
    metric = replace(metric, identity=replace(metric.identity, resets_at=None))
    write_snapshot(state, at=later, metrics=(metric,))
    view = refresh(later)
    assert [(a.kind, a.current) for a in view.active] == [(AlertKind.QUOTA_CRITICAL, True)]
    context = multiprocessing.get_context("fork")
    queue = context.Queue()
    child = context.Process(target=_read_worker, args=(queue, later))
    child.start()
    assert queue.get(timeout=20) == view
    child.join(10)


def test_invalid_threshold_fails_before_touching_the_disk(state):
    with pytest.raises(ValueError):
        refresh(deficit_threshold=1)
    assert not state.exists()


@pytest.mark.parametrize("failure", ["unavailable", "missing", "divergent"])
def test_without_the_key_only_quotas_are_suspended(state, tmp_path, monkeypatch, failure):
    write_snapshot(state, remaining=50)
    refresh()
    vault = tmp_path / "fake-vault"
    key = vault.read_text()
    before = (state / "alerts/quota.json").read_bytes()
    write_snapshot(state)
    write_health(state)
    lookup = secret_store.lookup_strict
    if failure == "unavailable":

        def unavailable(attributes, *, environ):
            raise secret_store.SecretStoreUnavailable("synthetic secret")

        monkeypatch.setattr(secret_store, "lookup_strict", unavailable)
    elif failure == "missing":
        vault.unlink()
    else:
        vault.write_text("1" * 64)
    for view in (refresh(), read()):
        assert view.quota_error is AlertError.KEY_UNAVAILABLE
        assert view.incident_error is None
        assert kinds(view) == [AlertKind.INCIDENT_OPENED]
    assert (state / "alerts/quota.json").read_bytes() == before
    monkeypatch.setattr(secret_store, "lookup_strict", lookup)
    vault.write_text(key)
    assert kinds(refresh()) == BOTH
    assert kinds(refresh()) == BOTH


def test_state_of_another_key_is_preserved(state):
    write_snapshot(state)
    refresh()
    path = state / "alerts/quota.json"
    doc = json.loads(path.read_text())
    path.write_text(json.dumps(doc | {"key_check": "0" * 64}))
    before = path.read_bytes()
    assert refresh().quota_error is AlertError.KEY_UNAVAILABLE
    assert path.read_bytes() == before


@pytest.mark.parametrize("name", ["quota.json", "incidents.json"])
@pytest.mark.parametrize("damage", ["corrupt", "version", "oversized"])
def test_damaged_file_is_preserved_and_only_its_domain_fails(state, name, damage):
    write_snapshot(state)
    write_health(state)
    refresh()
    path = state / "alerts" / name
    if damage == "corrupt":
        path.write_text("{broken")
    elif damage == "version":
        path.write_text(json.dumps(json.loads(path.read_text()) | {"schema_version": 2}))
    else:
        path.write_bytes(b" " * (records.MAX_BYTES + 1))
    before = path.read_bytes()
    for view in (refresh(), read()):
        quota = name == "quota.json"
        assert view.quota_error is (AlertError.CORRUPT_STATE if quota else None)
        assert view.incident_error is (None if quota else AlertError.CORRUPT_STATE)
        assert kinds(view) == [AlertKind.INCIDENT_OPENED if quota else AlertKind.QUOTA_CRITICAL]
    assert path.read_bytes() == before


def test_lock_limit_and_system_failures_are_reported(state, monkeypatch):
    write_snapshot(state)
    write_health(state)
    refresh()
    before = engine_files(state)
    write_snapshot(state, remaining=50, at=NOW + timedelta(seconds=1))

    monkeypatch.setattr(records, "LOCK_SECONDS", 0.05)
    with files.locked(state / "alerts/state.lock", float("inf")):
        view = refresh(NOW + timedelta(seconds=1))
    assert view == AlertView(
        quota_error=AlertError.LOCK_TIMEOUT, incident_error=AlertError.LOCK_TIMEOUT
    )

    def fail(*args, **kwargs):
        raise OSError("synthetic secret")

    with monkeypatch.context() as patch:
        patch.setattr(files.os, "replace", fail)
        view = refresh(NOW + timedelta(seconds=1))
    assert view.quota_error is AlertError.UNREADABLE
    assert engine_files(state) == before
    assert not list((state / "alerts").glob(".metreo-*"))


def test_entry_limit_on_write_is_reported_without_partial_write(state, monkeypatch):
    write_snapshot(state)
    write_health(state)
    monkeypatch.setattr(records, "MAX_ENTRIES", 1)
    view = refresh()
    assert view.quota_error is view.incident_error is AlertError.STORAGE_LIMIT
    assert engine_files(state) == {}


def test_read_without_quota_leaves_the_vault_alone_and_keeps_incidents(state, monkeypatch):
    """Issue #67, CA11 e CA12: a leitura só dos incidentes."""
    write_snapshot(state)
    write_health(state)
    refresh()
    monkeypatch.setattr(
        secret_store, "lookup_strict", lambda *a, **k: pytest.fail("o cofre foi consultado")
    )
    view = alerts.read(lambda: NOW, quota=False)
    assert kinds(view) == [AlertKind.INCIDENT_OPENED]
    assert (view.quota_error, view.incident_error) == (None, None)

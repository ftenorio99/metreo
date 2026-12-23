"""Regras do motor de alertas (F8, issue #16)."""

from datetime import UTC, datetime, timedelta

import pytest

from metreo.core.alerts import (
    AccountRecord,
    AlertKind,
    EventRecord,
    IncidentRecord,
    SeriesRecord,
    build_view,
)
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
    FailureReason,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    Source,
    WindowKind,
)
from metreo.intelligence.alerts import evaluate_incidents, evaluate_quota

T0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
RESET = T0 + timedelta(hours=4)
HARNESS = Harness.CODEX_CLI
DAY = timedelta(days=1)
KEEP = object()


def metric(
    at,
    remaining=9,
    *,
    kind=WindowKind.FIXED,
    resets_at=KEEP,
    blocking=Blocking.UNKNOWN,
    window="5h",
    observed_at=None,
    availability=Availability.AVAILABLE,
):
    if resets_at is KEEP:
        resets_at = RESET
    return QuotaMetric(
        identity=QuotaIdentity(
            harness=HARNESS,
            limit_group="default",
            window=window,
            window_kind=kind,
            window_duration={"5h": 18000, "7d": 604800}[window],
            resets_at=resets_at,
        ),
        remaining_percent=remaining,
        availability=availability,
        precision=Precision.NATIVE,
        completeness=Completeness.COMPLETE,
        source=Source.CODEX_APP_SERVER,
        blocking=blocking,
        observed_at=None if remaining is None else (observed_at or at),
    )


def snapshot(at, *metrics, status=CollectorStatus.OK):
    return CollectorSnapshot(
        harness=HARNESS,
        generation=1,
        status=status,
        status_at=at,
        last_attempt_at=at,
        metrics=metrics,
        failure_reason=FailureReason.TIMEOUT if status is CollectorStatus.FAILED else None,
    )


class Engine:
    """Guarda os registros entre avaliações, como o armazenamento faz."""

    def __init__(self, **options):
        self.records = ()
        self.options = options
        self.now = T0

    def run(self, seconds, *metrics, status=CollectorStatus.OK, **options):
        """Avalia `seconds` depois de T0; cada métrica é um dicionário de `metric`."""
        self.now = T0 + timedelta(seconds=seconds)
        built = tuple(metric(self.now, **fields) for fields in metrics)
        return self.feed(snapshot(self.now, *built, status=status), **options)

    def feed(self, current, **options):
        self.records, events = evaluate_quota(
            self.records, {HARNESS: current}, self.now, **(self.options | options)
        )
        return [event.kind for event in events]

    def active(self):
        return [alert.kind for alert in build_view(self.records, self.now)[0]]

    def of(self, cls):
        return [record for record in self.records if isinstance(record, cls)]


CRITICAL = [AlertKind.QUOTA_CRITICAL]
BLOCKED = [AlertKind.BLOCKED]
RENEWED = [AlertKind.WINDOW_RENEWED]
PACE = [AlertKind.PACE_DEFICIT]


@pytest.mark.parametrize(("remaining", "expected"), [(10.0, CRITICAL), (10.1, []), (0, CRITICAL)])
def test_critical_threshold_on_first_reading(remaining, expected):
    engine = Engine()
    assert engine.run(0, {"remaining": remaining}) == expected
    assert engine.active() == expected


def test_critical_fires_once_per_fixed_cycle_and_ends_above_the_margin():
    engine = Engine()
    assert engine.run(0, {"remaining": 9}) == CRITICAL
    assert engine.run(1, {"remaining": 11.0}) == []
    assert engine.active() == CRITICAL
    assert engine.run(2, {"remaining": 50}) == []
    assert engine.active() == []
    assert engine.run(3, {"remaining": 9}) == []
    assert engine.active() == CRITICAL


def test_critical_rearms_after_confirmed_renewal():
    engine = Engine()
    engine.run(0, {"remaining": 9, "resets_at": T0 + timedelta(seconds=10)})
    assert engine.run(20, {"remaining": 9}) == RENEWED + CRITICAL


def test_critical_rearms_when_reset_is_postponed_only_with_a_reading_above_the_margin():
    later = RESET + timedelta(seconds=61)
    engine = Engine()
    assert engine.run(0, {"remaining": 9}) == CRITICAL
    assert engine.run(1, {"remaining": 50, "resets_at": later}) == []
    assert engine.run(2, {"remaining": 9, "resets_at": later}) == CRITICAL


def test_a_sliding_reset_does_not_repeat_the_critical_event():
    engine = Engine()
    assert engine.run(0, {"remaining": 9}) == CRITICAL
    for step in range(1, 4):
        moved = RESET + timedelta(seconds=120 * step)
        assert engine.run(step, {"remaining": 9, "resets_at": moved}) == []


@pytest.mark.parametrize(
    ("kind", "resets_at"),
    [(WindowKind.ROLLING, RESET), (WindowKind.UNKNOWN, RESET), (WindowKind.FIXED, None)],
)
@pytest.mark.parametrize(("recovered", "expected"), [(11, []), (11.1, CRITICAL)])
def test_critical_without_cycle_rearms_only_above_the_margin(kind, resets_at, recovered, expected):
    engine = Engine()
    reading = {"kind": kind, "resets_at": resets_at}
    assert engine.run(0, reading | {"remaining": 9}) == CRITICAL
    assert engine.run(1, reading | {"remaining": recovered}) == []
    assert engine.run(2, reading | {"remaining": 9}) == expected


def test_critical_rearms_when_the_source_stops_sending_an_expired_reset():
    engine = Engine()
    reset = T0 + timedelta(seconds=10)
    assert engine.run(0, {"remaining": 9, "resets_at": reset}) == CRITICAL
    # Antes de vencer, o horário guardado ainda define o ciclo.
    assert engine.run(1, {"remaining": 50, "resets_at": None}) == []
    assert engine.run(2, {"remaining": 9, "resets_at": None}) == []
    # Um horário vencido que a fonte ainda informa não encerra o ciclo.
    assert engine.run(11, {"remaining": 50, "resets_at": reset}) == []
    assert engine.run(12, {"remaining": 9, "resets_at": reset}) == []
    assert engine.run(13, {"remaining": 11, "resets_at": None}) == []
    assert engine.run(14, {"remaining": 9, "resets_at": None}) == []
    assert engine.run(15, {"remaining": 11.1, "resets_at": None}) == []
    assert engine.run(16, {"remaining": 9, "resets_at": None}) == CRITICAL


def current_by_kind(engine):
    return {a.kind: a.current for a in build_view(engine.records, engine.now)[0]}


def test_critical_returns_when_a_later_reading_has_no_reset():
    """Issue #17, CA24: o horário venceu e a fonte deixou de informá-lo."""
    engine = Engine()
    reset = T0 + timedelta(seconds=10)
    assert engine.run(0, {"remaining": 9, "resets_at": reset}) == CRITICAL
    # Uma leitura sem horário anterior ao vencimento não mantém o alerta depois dele.
    assert engine.run(1, {"remaining": 9, "resets_at": None}) == []
    engine.now = reset
    assert engine.active() == []
    # Só o relógio: nova avaliação sem leitura válida posterior continua omitindo.
    assert engine.feed(snapshot(reset, metric(T0 + timedelta(seconds=1), 9, resets_at=None))) == []
    assert engine.active() == []
    # `observed_at` igual ao vencimento já conta como posterior, sem gerar evento.
    assert engine.run(10, {"remaining": 9, "resets_at": None}) == []
    assert current_by_kind(engine) == {AlertKind.QUOTA_CRITICAL: True}
    # A leitura antiga depois disso deixa o alerta como não confirmado.
    engine.now = T0 + timedelta(hours=1)
    engine.feed(None)
    assert current_by_kind(engine) == {AlertKind.QUOTA_CRITICAL: False}
    assert engine.run(3601, {"remaining": 11, "resets_at": None}) == []
    assert engine.active() == CRITICAL
    assert engine.run(3602, {"remaining": 11.1, "resets_at": None}) == []
    assert engine.active() == []


def test_a_new_reset_after_the_missing_one_still_renews():
    """Issue #17, CA24: o horário guardado não é apagado."""
    engine = Engine()
    reset = T0 + timedelta(seconds=10)
    engine.run(0, {"remaining": 9, "resets_at": reset})
    engine.run(20, {"remaining": 9, "resets_at": None})
    assert engine.run(30, {"remaining": 50, "resets_at": RESET}) == RENEWED
    assert engine.of(SeriesRecord)[0].reset_missing is False


@pytest.mark.parametrize("end", ["renewal", "off"])
def test_pace_returns_as_not_current_without_a_reset(end):
    """Issue #17, CA24."""
    engine = Engine(deficit_threshold=10)
    assert engine.run(0, pace(30, 0)) == PACE
    later = (RESET - T0).total_seconds() + 1
    assert engine.run(later, {"remaining": 50, "resets_at": None}) == []
    assert current_by_kind(engine) == {AlertKind.PACE_DEFICIT: False}
    if end == "renewal":
        following = RESET + timedelta(hours=5)
        assert engine.run(later + 1, {"remaining": 100, "resets_at": following}) == RENEWED
    else:
        engine.run(later + 1, {"remaining": 50, "resets_at": None}, deficit_threshold=None)
    assert engine.active() == []


def test_pace_never_fires_without_a_reset():
    """Issue #17, CA24."""
    engine = Engine(deficit_threshold=10)
    engine.run(0, {"remaining": 90, "resets_at": T0 + timedelta(seconds=10)})
    assert engine.run(20, {"remaining": 20, "resets_at": None}) == []
    assert engine.active() == []


def blocking(value, **fields):
    return {"remaining": 50, "blocking": value} | fields


def test_blocking_fires_once_per_account_on_free_to_blocked():
    engine = Engine()
    free = [blocking(Blocking.FREE), blocking(Blocking.FREE, window="7d")]
    blocked = [blocking(Blocking.BLOCKED), blocking(Blocking.BLOCKED, window="7d")]
    assert engine.run(0, *free) == []
    assert engine.run(1, blocking(Blocking.UNKNOWN)) == []
    assert engine.run(2, *blocked) == BLOCKED
    assert engine.active() == BLOCKED
    assert engine.run(3, blocking(Blocking.UNKNOWN)) == []
    assert engine.run(4, *blocked) == []
    assert engine.run(5, *free) == []
    assert engine.active() == []
    assert engine.run(6, *blocked) == BLOCKED


def test_blocking_already_present_is_active_without_event():
    engine = Engine()
    assert engine.run(0, blocking(Blocking.BLOCKED)) == []
    assert engine.active() == BLOCKED


def test_blocking_and_pace_without_valid_reading_stay_active_as_not_current():
    engine = Engine(deficit_threshold=10)
    engine.run(0, blocking(Blocking.FREE))
    engine.run(1, {"remaining": 20, "blocking": Blocking.BLOCKED})

    def current():
        return {a.kind: a.current for a in build_view(engine.records, engine.now)[0]}

    both = {AlertKind.BLOCKED, AlertKind.PACE_DEFICIT}
    assert current() == dict.fromkeys(both, True)
    engine.run(2, {"remaining": 20, "observed_at": T0 - DAY})
    assert current() == dict.fromkeys(both, False)
    # O harness que some dos snapshots tem o mesmo efeito.
    engine.run(3, {"remaining": 20, "blocking": Blocking.BLOCKED})
    assert current() == dict.fromkeys(both, True)
    engine.run(4)
    assert current() == dict.fromkeys(both, False)


def unread(value, **fields):
    """Métrica sem leitura válida, mas com bloqueio conhecido."""
    return blocking(value, remaining=None, availability=Availability.UNAVAILABLE, **fields)


@pytest.mark.parametrize(
    ("metrics", "expected"),
    [
        # Leituras válidas decidem, mesmo contra uma métrica sem leitura.
        ([blocking(Blocking.FREE), unread(Blocking.BLOCKED, window="7d")], False),
        ([blocking(Blocking.FREE), blocking(Blocking.BLOCKED, window="7d")], True),
        ([unread(Blocking.BLOCKED), unread(Blocking.BLOCKED, window="7d")], True),
        ([blocking(Blocking.UNKNOWN), unread(Blocking.FREE, window="7d")], False),
        ([unread(Blocking.BLOCKED), unread(Blocking.FREE, window="7d")], None),
        ([blocking(Blocking.UNKNOWN)], None),
    ],
)
def test_account_situation(metrics, expected):
    engine = Engine()
    engine.run(0, *metrics)
    assert [r.blocked for r in engine.of(AccountRecord)] == ([] if expected is None else [expected])


@pytest.mark.parametrize(
    ("status", "age", "known"),
    [
        (CollectorStatus.OK, 180, True),
        (CollectorStatus.OK, 181, False),
        (CollectorStatus.OK, -1, False),
        (CollectorStatus.WAITING, 0, False),
    ],
)
def test_metrics_without_valid_reading_require_a_recent_ok_snapshot(status, age, known):
    engine = Engine()
    current = snapshot(
        T0 - timedelta(seconds=age),
        metric(T0, None, blocking=Blocking.BLOCKED, availability=Availability.UNAVAILABLE),
        status=status,
    )
    engine.feed(current)
    assert bool(engine.of(AccountRecord)) is known


def test_renewal_needs_a_later_reset_seen_after_the_stored_one():
    stored = T0 + timedelta(seconds=10)
    engine = Engine()
    reading = {"remaining": 50}
    assert engine.run(0, reading | {"resets_at": stored}) == []
    # A passagem do relógio sobre a mesma leitura não renova.
    engine.now = stored + DAY
    assert engine.feed(snapshot(T0, metric(T0, 50, resets_at=stored))) == []
    assert engine.run(20, reading | {"resets_at": None}) == []
    assert engine.of(SeriesRecord)[0].resets_at == stored
    assert engine.run(30, reading | {"resets_at": stored + timedelta(seconds=60)}) == []
    assert engine.of(SeriesRecord)[0].resets_at == stored + timedelta(seconds=60)
    assert engine.run(90, reading | {"resets_at": RESET}) == RENEWED


@pytest.mark.parametrize("kind", [WindowKind.ROLLING, WindowKind.UNKNOWN])
def test_windows_that_are_not_fixed_never_renew(kind):
    engine = Engine()
    engine.run(0, {"kind": kind, "resets_at": T0 + timedelta(seconds=10)})
    assert AlertKind.WINDOW_RENEWED not in engine.run(20, {"kind": kind})


def test_a_reset_postponed_before_expiry_is_not_a_renewal():
    engine = Engine()
    engine.run(0, {"remaining": 50, "resets_at": T0 + timedelta(hours=1)})
    assert engine.run(1, {"remaining": 50}) == []
    assert engine.of(SeriesRecord)[0].resets_at == RESET


def pace(deficit, at, **fields):
    """Restante que produz o déficit pedido, em pp, na janela de 5 h no instante `at`."""
    ideal = 100 * (RESET - (T0 + timedelta(seconds=at))).total_seconds() / 18000
    return {"remaining": ideal - deficit} | fields


def test_pace_deficit_has_hysteresis_and_rearms_on_renewal():
    engine = Engine(deficit_threshold=10)
    assert engine.run(0, pace(10.0, 0)) == PACE
    assert engine.run(1, pace(9.1, 1)) == []
    assert engine.run(2, pace(10.0, 2)) == []
    assert engine.active() == PACE
    assert engine.run(3, pace(9.0, 3)) == []
    assert engine.active() == []
    assert engine.run(4, pace(10.0, 4)) == PACE
    renewed = {"remaining": 20, "resets_at": RESET + timedelta(hours=3), "observed_at": RESET}
    engine.now = RESET
    assert engine.feed(snapshot(RESET, metric(RESET, **renewed))) == RENEWED + PACE


def test_pace_without_threshold_keeps_its_records_and_shows_nothing():
    engine = Engine()
    assert engine.run(0, pace(50, 0)) == []
    assert engine.active() == []
    assert engine.run(1, pace(50, 1), deficit_threshold=10) == PACE
    before = engine.of(SeriesRecord)[0]
    assert engine.run(2, pace(0, 2)) == []
    assert engine.active() == []
    after = engine.of(SeriesRecord)[0]
    assert (after.pace_cycle, after.pace_current) == (before.pace_cycle, before.pace_current)


def test_unavailable_index_neither_fires_nor_ends_the_pace_alert():
    engine = Engine(deficit_threshold=10)
    assert engine.run(0, pace(30, 0)) == PACE
    # Renovação distante demais para a duração da janela: ICS incompatível.
    assert engine.run(1, {"remaining": 50, "resets_at": T0 + DAY}) == []
    (alert,) = build_view(engine.records, engine.now)[0]
    assert (alert.kind, alert.current) == (AlertKind.PACE_DEFICIT, False)


@pytest.mark.parametrize("value", [1, 0, -5, 101, float("nan"), float("inf"), True, "10"])
def test_invalid_threshold_is_rejected(value):
    with pytest.raises(ValueError):
        evaluate_quota((), {}, T0, deficit_threshold=value)


@pytest.mark.parametrize(
    "current",
    [
        None,
        snapshot(T0, metric(T0, 50), status=CollectorStatus.WAITING),
        snapshot(
            T0,
            metric(T0, 50, availability=Availability.UNAVAILABLE),
            status=CollectorStatus.FAILED,
        ),
        snapshot(T0, metric(T0 - timedelta(seconds=181), 50)),
        snapshot(T0, metric(T0 + timedelta(seconds=1), 50)),
        snapshot(T0, metric(T0, None, availability=Availability.UNAVAILABLE)),
    ],
)
def test_data_without_valid_reading_keeps_the_alert_as_not_current(current):
    engine = Engine()
    engine.run(0, {"remaining": 9})
    assert engine.feed(current) == []
    (alert,) = build_view(engine.records, engine.now)[0]
    assert (alert.kind, alert.current) == (AlertKind.QUOTA_CRITICAL, False)


def test_state_is_dropped_after_ninety_days_unseen():
    engine = Engine()
    engine.run(0, {"remaining": 50, "blocking": Blocking.FREE})
    first = engine.records
    engine.run(3600, {"remaining": 50, "blocking": Blocking.FREE})
    assert engine.records == first
    engine.run(86401, {"remaining": 50, "blocking": Blocking.FREE, "resets_at": RESET})
    seen = engine.now
    assert {r.seen_at for r in engine.records} == {seen}
    engine.now = seen + 90 * DAY
    engine.feed(None)
    engine.feed(snapshot(engine.now))
    assert len(engine.records) == 2
    engine.now += timedelta(seconds=1)
    engine.feed(snapshot(engine.now))
    assert engine.records == ()


# --- Incidentes ---------------------------------------------------------------------------


def incident(severity=Severity.MINOR, *, resolved=False, identifier="abc"):
    return ProviderIncident(
        id=identifier,
        title="Título do incidente",
        severity=severity,
        scope=Scope.PROVIDER,
        started_at=T0,
        updated_at=None,
        resolved_at=T0 if resolved else None,
        link="https://status.example/abc",
    )


def health(at, *incidents):
    return ProviderHealth(
        provider=Provider.OPENAI,
        result=QueryResult.OK,
        incidents=incidents,
        last_attempt_at=at,
        last_success_at=at,
    )


class Incidents:
    def __init__(self):
        self.records = ()
        self.now = T0

    def run(self, *incidents, after=timedelta(minutes=1), reading=KEEP):
        self.now += after
        if reading is KEEP:
            reading = health(self.now, *incidents)
        self.records, events = evaluate_incidents(
            self.records, {Provider.OPENAI: reading}, self.now
        )
        return [event.kind for event in events]

    def active(self):
        return build_view(self.records, self.now)[0]


OPENED = [AlertKind.INCIDENT_OPENED]
CHANGED = [AlertKind.INCIDENT_SEVERITY_CHANGED]
RESOLVED = [AlertKind.INCIDENT_RESOLVED]


def test_incident_opens_changes_severity_resolves_and_reopens():
    engine = Incidents()
    assert engine.run(incident()) == OPENED
    assert engine.run(incident()) == []
    assert engine.run(incident(Severity.MAJOR)) == CHANGED
    assert engine.run(incident(Severity.UNKNOWN)) == []
    assert engine.active()[0].severity is Severity.MAJOR
    assert engine.run(incident(Severity.MAJOR)) == []
    assert engine.run(incident(Severity.CRITICAL, resolved=True)) == RESOLVED
    assert engine.active() == ()
    assert engine.run(incident(resolved=True)) == []
    assert engine.run(incident()) == OPENED


def test_incident_first_seen_resolved_has_no_event():
    engine = Incidents()
    assert engine.run(incident(resolved=True)) == []
    assert engine.active() == ()


def test_incident_that_leaves_the_list_returns_without_event():
    engine = Incidents()
    engine.run(incident())
    assert engine.run() == []
    assert engine.active() == ()
    assert engine.run(incident()) == []
    assert len(engine.active()) == 1
    engine.run()
    assert engine.run(incident(Severity.MAJOR)) == CHANGED


def test_long_running_incident_is_opened_only_once():
    engine = Incidents()
    events = []
    for _ in range(46):
        events += engine.run(incident(), after=DAY)
    assert events == OPENED
    assert len([r for r in engine.records if isinstance(r, IncidentRecord)]) == 1


@pytest.mark.parametrize("reading", [None, health(T0 - timedelta(minutes=15)), health(T0 + DAY)])
def test_health_without_valid_reading_keeps_the_incident_as_not_current(reading):
    engine = Incidents()
    engine.run(incident())
    assert engine.run(reading=reading) == []
    (alert,) = engine.active()
    assert (alert.kind, alert.current) == (AlertKind.INCIDENT_OPENED, False)


def test_events_last_twenty_four_hours_and_have_distinct_ids():
    engine = Incidents()
    engine.run(incident())
    opened_at = engine.now
    engine.run(incident(resolved=True))
    engine.run(incident())
    events = [r for r in engine.records if isinstance(r, EventRecord)]
    assert len({r.id for r in events}) == 3
    engine.run(incident(), after=opened_at + DAY - engine.now)
    assert len([r for r in engine.records if isinstance(r, EventRecord)]) == 3
    engine.run(incident(), after=timedelta(seconds=1))
    assert len([r for r in engine.records if isinstance(r, EventRecord)]) == 2

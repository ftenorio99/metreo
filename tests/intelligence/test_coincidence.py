"""Coincidência no tempo entre sinais locais e incidentes (issue #15)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from metreo.core.provider_health import HealthState, Provider
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    FailureReason,
    Harness,
)
from metreo.intelligence.coincidence import SignalKind, find_coincidences
from test_status_cli import NOW, health, incident, metric, snapshot

SECOND = timedelta(seconds=1)
SIGNAL = NOW - timedelta(hours=1)


def failed(*metrics, at=SIGNAL, reason=FailureReason.TIMEOUT):
    stored = snapshot(Harness.CODEX_CLI, *metrics, state=CollectorStatus.FAILED)
    return replace(stored, last_attempt_at=at, failure_reason=reason)


def degraded(*incidents, **kwargs):
    return health(HealthState.DEGRADED, *incidents, **kwargs)


def around(started, resolved=None):
    """Incidente em instantes relativos ao sinal."""
    return incident(
        started=NOW - SIGNAL - started,
        resolved=None if resolved is None else NOW - SIGNAL - resolved,
    )


@pytest.mark.parametrize(
    ("window", "expected"),
    [
        (around(SECOND), False),  # 1 s antes do início
        (around(timedelta()), True),  # início exato
        (around(-timedelta(hours=1), SECOND), True),  # 1 s antes da resolução
        (around(-timedelta(hours=1), timedelta()), False),  # resolução exata
        (around(-timedelta(hours=1)), True),  # aberto
    ],
)
def test_incident_open_at_the_signal_time_without_margin(window, expected) -> None:
    """CA11."""
    found = find_coincidences(failed(), degraded(window), NOW)
    assert bool(found) is expected


@pytest.mark.parametrize("reason", list(FailureReason))
def test_every_collection_failure_is_a_signal_at_the_last_attempt(reason) -> None:
    """CA12."""
    (found,) = find_coincidences(failed(reason=reason), degraded(around(-SECOND)), NOW)
    assert (found.signal, found.at, found.failure_reason) == (
        SignalKind.COLLECTION_FAILURE,
        SIGNAL,
        reason,
    )


OBSERVED = NOW - timedelta(minutes=30)


@pytest.mark.parametrize(
    ("state", "observed", "success", "expected"),
    [
        (CollectorStatus.OK, OBSERVED, NOW, OBSERVED),
        (CollectorStatus.OK, None, SIGNAL, NOW),  # `status_at`
        (CollectorStatus.WAITING, None, SIGNAL, SIGNAL),  # `last_success_at`
        (CollectorStatus.WAITING, None, None, None),
    ],
)
def test_blocked_window_signal_time(state, observed, success, expected) -> None:
    """CA12: um sinal por janela bloqueada, no horário da leitura."""
    kwargs = {"blocking": Blocking.BLOCKED}
    if observed is None:
        kwargs.update(value=None, availability=Availability.WAITING)
    else:
        kwargs["age"] = NOW - observed
    stored = replace(
        snapshot(Harness.CODEX_CLI, metric(**kwargs), state=state), last_success_at=success
    )
    found = find_coincidences(stored, degraded(incident(started=timedelta(hours=9))), NOW)
    assert [(item.signal, item.at, item.window) for item in found] == (
        [] if expected is None else [(SignalKind.BLOCKING, expected, "5h")]
    )


@pytest.mark.parametrize(
    "stored",
    [
        snapshot(Harness.CODEX_CLI, metric()),
        snapshot(Harness.CODEX_CLI, metric(blocking=Blocking.UNKNOWN)),
        snapshot(Harness.CODEX_CLI, metric(blocking=Blocking.BLOCKED, resets_in=timedelta())),
        snapshot(Harness.CODEX_CLI, state=CollectorStatus.ABSENT),
        None,
    ],
    ids=["livre", "desconhecido", "renovada", "ausente", "sem-snapshot"],
)
def test_no_other_signal(stored) -> None:
    """CA12."""
    record = degraded(incident(started=timedelta(hours=9)))
    assert find_coincidences(stored, record, NOW) == ()


@pytest.mark.parametrize(
    ("stored", "record"),
    [
        (failed(at=NOW + SECOND), degraded(incident(started=timedelta(hours=9)))),
        (failed(), degraded(incident(started=timedelta(hours=9)), age=timedelta(minutes=16))),
        (failed(), None),
        (failed(), degraded(incident(started=timedelta(hours=9)), provider=Provider.ANTHROPIC)),
        (failed(), degraded()),
        (
            snapshot(Harness.ANTIGRAVITY, state=CollectorStatus.FAILED),
            degraded(incident(started=timedelta(hours=9))),
        ),
    ],
    ids=["futuro", "saude-antiga", "sem-saude", "outro-provedor", "sem-incidente", "sem-fonte"],
)
def test_no_coincidence(stored, record) -> None:
    """CA13."""
    assert find_coincidences(stored, record, NOW) == ()

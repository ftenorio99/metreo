"""Regras de captura e resultado da coleta do Claude Code (SPEC-5, CA10 a CA13)."""

import json
import shutil
from datetime import UTC, datetime, timedelta

import pytest

from metreo.collectors import claude_code
from metreo.collectors.claude_code import CaptureState, WindowState, apply_capture, build_result
from metreo.core.merge import merge_snapshot
from metreo.core.snapshot import Availability, CollectorStatus, FailureReason
from metreo.interfaces.cli import claude

NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
EPOCH = int(NOW.timestamp())
CONFIG = "/config"
ABSENT = object()


def payload(used=40, resets_at=EPOCH + 3600, duration=100, session="s1", limits=ABSENT) -> bytes:
    if limits is ABSENT:
        window = {"used_percentage": used, "resets_at": resets_at}
        limits = {"five_hour": {k: v for k, v in window.items() if v is not ABSENT}}
    document = {
        "session_id": session,
        "cost": {"total_api_duration_ms": duration},
        "rate_limits": limits,
        "cwd": "/projeto",
    }
    return json.dumps({k: v for k, v in document.items() if v is not ABSENT}).encode()


def apply(state, data, seconds=0, started=None):
    moment = NOW + timedelta(seconds=seconds)
    return apply_capture(state, data, CONFIG, NOW + timedelta(seconds=started or seconds), moment)


def feed(*readings, state=None):
    """Aplica as leituras em sequência, uma por segundo."""
    for index, data in enumerate(readings):
        state = apply(state, data, seconds=index) or state
    return state


def captured(used=40) -> CaptureState:
    return feed(payload(used, duration=1), payload(used, duration=2))


def window(state, name="five_hour") -> WindowState:
    return state.windows[name]


# CA10


def test_empty_stdin_changes_nothing() -> None:
    assert apply(captured(), b"") is None


@pytest.mark.parametrize("data", [b"nada", b"[]", b"1", b"null", b"\xff", b"[" * 100000])
def test_not_json_records_invalid_response(data) -> None:
    state = apply(captured(), data)
    assert state.failure is FailureReason.INVALID_RESPONSE
    assert window(state).used_percentage == 40


def test_late_execution_changes_nothing() -> None:
    state = apply(captured(), payload(duration=3), seconds=100)
    assert apply(state, payload(90, duration=9), seconds=200, started=99) is None
    # A execução atrasada é descartada antes mesmo de se olhar o formato.
    assert apply(state, payload(limits=None), seconds=200, started=99) is None


@pytest.mark.parametrize("limits", [ABSENT, {}, {"spend_limit": None}])
def test_without_rate_limits_only_the_session_is_updated(limits) -> None:
    data = json.dumps(
        {"session_id": "s1", "cost": {"total_api_duration_ms": 50}}
        | ({} if limits is ABSENT else {"rate_limits": limits})
    ).encode()
    before = captured()
    state = apply(before, data, seconds=10)
    assert state.windows == before.windows
    assert state.sessions[-1].api_duration_ms == 50
    assert state.failure is None


@pytest.mark.parametrize(
    "document",
    [
        {},
        {"session_id": "s1"},
        {"cost": {"total_api_duration_ms": 1}},
        {"session_id": 1, "cost": {"total_api_duration_ms": 1}},
        {"session_id": "s1", "cost": {"total_api_duration_ms": "1"}},
    ],
)
def test_without_rate_limits_and_identity_nothing_changes(document) -> None:
    assert apply(captured(), json.dumps(document).encode()) is None


def paths(state) -> set[tuple]:
    return {(f.path, f.category.value, f.found) for f in state.drift_findings}


@pytest.mark.parametrize(
    ("data", "finding"),
    [
        (payload(limits=None), (("rate_limits",), "null_not_allowed", "null")),
        (payload(limits=[]), (("rate_limits",), "wrong_type", "list")),
        (payload(session=ABSENT), (("session_id",), "missing", None)),
        (payload(duration="x"), (("cost", "total_api_duration_ms"), "wrong_type", "string")),
        (
            payload(limits={"five_hour": {"percent": 1}}),
            (("rate_limits", "five_hour", "used_percentage"), "missing", None),
        ),
        (
            payload(resets_at=None),
            (("rate_limits", "five_hour", "resets_at"), "null_not_allowed", "null"),
        ),
        (
            payload(used=float("nan")),
            (("rate_limits", "five_hour", "used_percentage"), "wrong_type", "non_finite"),
        ),
    ],
)
def test_broken_format_records_schema_drift(data, finding) -> None:
    state = apply(captured(), data, seconds=10)
    assert state.failure is FailureReason.SCHEMA_DRIFT
    assert finding in paths(state)
    assert window(state).used_percentage == 40


def test_renamed_window_key_is_schema_drift() -> None:
    state = apply(captured(), payload(limits={"hourly": {"used_percentage": 1}}), seconds=10)
    assert state.failure is FailureReason.SCHEMA_DRIFT
    assert paths(state) == {(("rate_limits",), "unknown_fields", None)}


def test_spend_limit_and_other_fields_do_not_affect_windows() -> None:
    limits = {"five_hour": {"used_percentage": 10}, "spend_limit": None}
    document = json.loads(payload(limits=limits, duration=3))
    document["cost"]["total_cost_usd"] = 1.5
    state = apply(captured(), json.dumps(document).encode(), seconds=10)
    assert state.failure is None
    assert state.drift_findings == ()
    assert window(state).used_percentage == 10


def test_failure_is_cleared_only_by_a_new_reading() -> None:
    state = apply(captured(), b"nada", seconds=5)
    state = apply(state, payload(duration=2), seconds=6)
    assert state.failure is FailureReason.INVALID_RESPONSE
    state = apply(state, payload(duration=3), seconds=7)
    assert state.failure is None


def test_new_reading_replaces_warnings_even_if_all_windows_are_ignored() -> None:
    extra = {"five_hour": {"used_percentage": 1, "novo": 1}}
    state = apply(captured(), payload(limits=extra, duration=3), seconds=10)
    assert paths(state) == {(("rate_limits", "five_hour"), "unknown_fields", None)}
    state = apply(state, b"nada", seconds=11)
    state = apply(state, payload(resets_at=EPOCH - 1, duration=4), seconds=12)
    assert state.failure is None
    assert state.drift_findings == ()


# CA11


def test_first_sight_of_a_session_only_records_the_base() -> None:
    state = feed(payload())
    assert state.windows == {}
    assert len(state.sessions) == 1


def test_first_response_after_a_session_without_rate_limits_counts() -> None:
    state = feed(payload(limits=ABSENT, duration=0), payload(duration=10))
    assert window(state).used_percentage == 40


@pytest.mark.parametrize(
    ("second", "fresh"),
    [
        (payload(duration=101), True),
        (payload(duration=100), False),
        (payload(41, duration=100), True),
        (payload(resets_at=EPOCH + 3700, duration=100), True),
        (payload(resets_at=ABSENT, duration=100), False),
        (payload(limits={"seven_day": {"used_percentage": 3}}, duration=100), False),
        (payload(41, duration=99), False),
    ],
)
def test_new_reading_rules(second, fresh) -> None:
    state = feed(payload(), second)
    assert bool(state.windows) is fresh


def test_field_that_returns_unchanged_is_not_a_change() -> None:
    state = feed(payload(), payload(resets_at=ABSENT), payload())
    assert state.windows == {}


def test_lower_duration_replaces_the_base() -> None:
    state = feed(payload(duration=100), payload(70, duration=10))
    assert state.windows == {}
    assert state.sessions[-1].api_duration_ms == 10
    state = apply(state, payload(70, duration=11), seconds=10)
    assert window(state).used_percentage == 70


def test_equal_start_time_is_evaluated() -> None:
    state = apply(None, payload(duration=1))
    state = apply(state, payload(duration=2))
    assert window(state).used_percentage == 40


def test_repeated_reading_keeps_the_capture_time() -> None:
    state = captured()
    later = apply(state, payload(duration=2), seconds=500)
    assert window(later).captured_at == window(state).captured_at


@pytest.mark.parametrize(("renewed", "remembered"), [(False, False), (True, True)])
def test_session_memory_holds_32(renewed, remembered) -> None:
    readings = [payload(session=f"s{i}", duration=1) for i in range(32)]
    if renewed:
        readings.append(payload(session="s0", duration=1))
    readings.append(payload(session="s32", duration=1))
    state = feed(*readings)
    assert len(state.sessions) == claude_code.MAX_SESSIONS == 32
    state = apply(state, payload(session="s0", duration=2), seconds=100)
    assert bool(state.windows) is remembered


# CA12


def read_window(used=40, resets_at=EPOCH + 3600, name="five_hour", stored=None):
    values = {"used_percentage": used}
    if resets_at is not ABSENT:
        values["resets_at"] = resets_at
    state = feed(payload(limits={name: values}, duration=1))
    if stored is not None:
        state = CaptureState(CONFIG, {name: stored}, sessions=state.sessions)
    state = apply(state, payload(limits={name: values}, duration=2))
    return state.windows.get(name)


@pytest.mark.parametrize(("name", "duration"), [("five_hour", 18000), ("seven_day", 604800)])
def test_reset_too_far_or_non_positive_is_absent(name, duration) -> None:
    limit = EPOCH + duration + 86400
    assert read_window(resets_at=limit, name=name).resets_at == limit
    assert read_window(resets_at=limit + 1, name=name).resets_at is None
    assert read_window(resets_at=0, name=name).resets_at is None
    assert read_window(resets_at=-5, name=name).resets_at is None


def test_finished_cycle_is_ignored() -> None:
    assert read_window(resets_at=EPOCH) is None
    assert read_window(resets_at=1) is None
    assert read_window(resets_at=EPOCH + 1).resets_at == EPOCH + 1


@pytest.mark.parametrize(
    ("used", "stored"), [(-0.001, 0), (0, 0), (100, 100), (100.001, 100), (55.5, 55.5)]
)
def test_percentage_tolerance(used, stored) -> None:
    assert read_window(used) == WindowState(stored, EPOCH + 3600, NOW)


@pytest.mark.parametrize("used", [-0.0011, 100.0011, -1, 101, 10**400])
def test_invalid_percentage_keeps_the_last_valid_value(used) -> None:
    previous = WindowState(30.0, EPOCH + 100, NOW - timedelta(seconds=60))
    result = read_window(used, stored=previous)
    assert result == WindowState(30.0, EPOCH + 100, previous.captured_at, invalid=True)
    assert read_window(used) == WindowState(invalid=True)


def test_valid_value_clears_the_mark() -> None:
    assert read_window(stored=WindowState(invalid=True)).invalid is False


@pytest.mark.parametrize(
    ("stored_reset", "expected"), [(EPOCH + 50, EPOCH + 50), (EPOCH, None), (None, None)]
)
def test_missing_reset_keeps_a_future_one(stored_reset, expected) -> None:
    previous = WindowState(30.0, stored_reset, NOW)
    assert read_window(resets_at=ABSENT, stored=previous).resets_at == expected


def test_earlier_reset_is_accepted_and_absent_window_stays() -> None:
    previous = WindowState(30.0, EPOCH + 9000, NOW)
    assert read_window(resets_at=EPOCH + 60, stored=previous).resets_at == EPOCH + 60
    state = captured()
    other = {"seven_day": {"used_percentage": 5}}
    updated = apply(state, payload(limits=other, duration=3), seconds=10)
    assert window(updated) == window(state)
    assert window(updated, "seven_day").used_percentage == 5


# CA13


def check(result):
    snapshot = merge_snapshot(None, result, result.attempted_at)
    assert snapshot.status is result.status
    assert result.complete_listing is False
    assert bool(result.metrics) is (result.status is CollectorStatus.OK)
    return result


def test_metric_mapping() -> None:
    limits = {
        "five_hour": {"used_percentage": 23.1234567, "resets_at": EPOCH + 3600},
        "seven_day": {"used_percentage": 41, "resets_at": EPOCH + 7200.9},
    }
    state = feed(payload(limits=limits, duration=1), payload(limits=limits, duration=2))
    result = check(build_result(state, True, NOW + timedelta(seconds=30), 3))
    assert (result.generation, result.attempted_at) == (3, NOW + timedelta(seconds=30))
    five, seven = result.metrics
    assert (five.identity.window, five.identity.window_duration) == ("5h", 18000)
    assert (seven.identity.window, seven.identity.window_duration) == ("7d", 604800)
    assert (five.remaining_percent, seven.remaining_percent) == (76.876543, 59)
    assert five.observed_at == NOW + timedelta(seconds=1)
    assert seven.identity.resets_at == datetime.fromtimestamp(EPOCH + 7200, UTC)
    for metric in result.metrics:
        assert metric.identity.window_kind.value == "fixed"
        assert (metric.identity.limit_group, metric.identity.account) == ("default", None)
        assert metric.precision.value == "native"
        assert metric.completeness.value == "complete"
        assert metric.blocking.value == "unknown"
        assert metric.source.value == "claude_statusline"


def test_invalid_window_is_unavailable_and_merge_keeps_the_old_value() -> None:
    first = check(build_result(captured(), True, NOW, 0))
    snapshot = merge_snapshot(None, first, NOW)
    state = CaptureState(
        CONFIG,
        {
            "five_hour": WindowState(40.0, EPOCH + 3600, NOW, invalid=True),
            "seven_day": WindowState(10.0, None, NOW),
        },
    )
    result = check(build_result(state, True, NOW, 0))
    five = result.metrics[0]
    assert (five.availability, five.remaining_percent, five.observed_at) == (
        Availability.UNAVAILABLE,
        None,
        None,
    )
    merged = merge_snapshot(snapshot, result, NOW)
    assert merged.metrics[0].remaining_percent == 60


@pytest.mark.parametrize(
    ("state", "status", "reason"),
    [
        (None, CollectorStatus.WAITING, None),
        (CaptureState(CONFIG), CollectorStatus.WAITING, None),
        (
            CaptureState(CONFIG, {"five_hour": WindowState(invalid=True)}),
            CollectorStatus.FAILED,
            FailureReason.INVALID_RESPONSE,
        ),
        (
            CaptureState(CONFIG, failure=FailureReason.INVALID_RESPONSE),
            CollectorStatus.FAILED,
            FailureReason.INVALID_RESPONSE,
        ),
    ],
)
def test_result_status(state, status, reason) -> None:
    result = check(build_result(state, True, NOW, 0))
    assert (result.status, result.failure_reason, result.drift_findings) == (status, reason, ())


def test_findings_go_with_drift_failure_and_warnings() -> None:
    drift = apply(captured(), payload(limits=None), seconds=10)
    result = check(build_result(drift, True, NOW, 0))
    assert result.failure_reason is FailureReason.SCHEMA_DRIFT
    assert result.drift_findings == drift.drift_findings
    invalid = apply(drift, b"nada", seconds=11)
    assert check(build_result(invalid, True, NOW, 0)).drift_findings == ()

    extra = {"five_hour": {"used_percentage": 1, "novo": 1}}
    warned = apply(captured(), payload(limits=extra, duration=3), seconds=10)
    result = check(build_result(warned, True, NOW, 0))
    assert result.status is CollectorStatus.OK
    assert result.drift_findings == warned.drift_findings


def write_capture(sandbox, config=None) -> None:
    state = feed(payload(duration=1), payload(duration=2))
    state = CaptureState(config or str(sandbox.config), state.windows, sessions=state.sessions)
    sandbox.capture.write_bytes(claude_code.dump_state(state))


def collected(sandbox):
    return check(claude.captured_result(NOW))


def test_collect_states(sandbox, monkeypatch) -> None:
    monkeypatch.setenv("PATH", str(sandbox.root / "bin"))
    assert collected(sandbox).status is CollectorStatus.WAITING
    sandbox.install()
    assert collected(sandbox).status is CollectorStatus.WAITING
    write_capture(sandbox)
    assert collected(sandbox).status is CollectorStatus.OK
    write_capture(sandbox, config="/outro")
    assert collected(sandbox).status is CollectorStatus.WAITING

    for content in (b"{", b'{"version": 2}', b"[]"):
        sandbox.capture.write_bytes(content)
        assert collected(sandbox).failure_reason is FailureReason.INVALID_RESPONSE

    write_capture(sandbox)
    sandbox.capture.chmod(0)
    assert collected(sandbox).failure_reason is FailureReason.INTERNAL_ERROR
    sandbox.registry.write_text("{")
    assert collected(sandbox).failure_reason is FailureReason.INVALID_RESPONSE
    sandbox.registry.chmod(0)
    assert collected(sandbox).failure_reason is FailureReason.INTERNAL_ERROR

    sandbox.registry.unlink()
    assert collected(sandbox).status is CollectorStatus.WAITING
    shutil.rmtree(sandbox.config)
    assert collected(sandbox).status is CollectorStatus.ABSENT
    binary = sandbox.root / "bin" / "claude"
    binary.parent.mkdir()
    binary.write_text("")
    binary.chmod(0o755)
    assert collected(sandbox).status is CollectorStatus.WAITING

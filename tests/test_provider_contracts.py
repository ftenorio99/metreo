"""Contrato das respostas dos provedores sobre as fixtures versionadas (issue #72)."""

import copy
import re
from datetime import datetime

import pytest

import provider_samples
from metreo.collectors.provider_status import ProviderStatusFailure
from metreo.core.drift import DriftCategory
from metreo.core.snapshot import CollectorStatus, FailureReason

SENTINEL = "sentinela-7f3a9c"
BODY_COUNT = {name: 1 for name in provider_samples.ALL_SOURCES} | {
    "status_anthropic": 2,
    "status_openai": 2,
}

_INCIDENT = ("id", "name", "status", "impact", "created_at", "updated_at")
_STATUSPAGE = [
    (0, "components"),
    (0, "components.[].id"),
    (0, "components.[].status"),
    (1, "incidents"),
    *((1, f"incidents.[].{name}") for name in _INCIDENT),
]
_WINDOWS = ("rolling", "weekly", "monthly")
# Campos obrigatórios por fonte, com o índice do corpo que os traz.
FIELDS = {
    "claude_code": [
        (0, path)
        for path in (
            "session_id",
            "cost",
            "cost.total_api_duration_ms",
            "rate_limits.five_hour.used_percentage",
            "rate_limits.seven_day.used_percentage",
        )
    ],
    "codex_cli": [
        (0, path)
        for path in (
            "rateLimits",
            "rateLimits.primary.usedPercent",
            "rateLimitsByLimitId.*.primary.usedPercent",
        )
    ],
    "antigravity": [
        (0, path)
        for path in (
            "status",
            "command",
            "command.data",
            "command.data.groups",
            "command.data.groups.[].name",
            "command.data.groups.[].buckets",
            "command.data.groups.[].buckets.[].id",
            "command.data.groups.[].buckets.[].window",
            "command.data.groups.[].buckets.[].remaining_fraction",
        )
    ],
    "opencode_go": [
        (0, "usage"),
        *((0, f"usage.{name}.percent") for name in _WINDOWS),
    ],
    "status_anthropic": _STATUSPAGE,
    "status_openai": _STATUSPAGE,
    "status_opencode": [
        (0, path)
        for path in (
            "updatedAt",
            "stale",
            "components",
            "components.[].service",
            "components.[].status",
            "incidents",
            "incidents.[].id",
            "incidents.[].status",
            "incidents.[].startedAt",
        )
    ],
}
REMOVE_CASES = [(name, index, path) for name, fields in FIELDS.items() for index, path in fields]
# A ausência de `rate_limits` é válida no Claude Code: só o tipo errado conta.
TYPE_CASES = [*REMOVE_CASES, ("claude_code", 0, "rate_limits")]


def _received_at(fixture: dict) -> datetime:
    return datetime.fromisoformat(fixture["received_at"])


def _targets(value: object, segments: list[str]):
    """Pares de contêiner e chave em que o caminho existe.

    Só desce no contêiner do tipo que o segmento pede: numa captura, uma lista ou um mapa
    pode vir `null`, e aí o caminho não tem alvo.
    """
    head, *rest = segments
    if head == "[]":
        for child in value if isinstance(value, list) else ():
            yield from _targets(child, rest)
    elif not isinstance(value, dict):
        return
    elif head == "*":
        for child in value.values():
            yield from _targets(child, rest)
    elif head in value:
        if rest:
            yield from _targets(value[head], rest)
        else:
            yield value, head


def _require_target(fixture: dict, index: int, path: str) -> tuple[list, dict, str]:
    """Cópia dos corpos e o alvo do campo; sem alvo, falha ou pula conforme a origem."""
    bodies = copy.deepcopy(fixture["bodies"])
    for container, key in _targets(bodies[index], path.split(".")):
        return bodies, container, key
    if fixture["origin"] == "captured":
        pytest.skip(f"a captura não tem o campo {path}")
    pytest.fail(f"a fixture sintética não tem o campo {path}")


def _assert_drift(name: str, fixture: dict, bodies: list, path: str, category: DriftCategory):
    if name in provider_samples.STATUS_SOURCES:
        with pytest.raises(ProviderStatusFailure) as failure:
            provider_samples.convert(name, bodies, _received_at(fixture))
        assert failure.value.reason is FailureReason.SCHEMA_DRIFT
        assert SENTINEL not in repr(failure.value)
        return
    result = provider_samples.convert(name, bodies, _received_at(fixture))
    assert result.status is CollectorStatus.FAILED
    assert result.failure_reason is FailureReason.SCHEMA_DRIFT
    found = {(finding.path, finding.category) for finding in result.drift_findings}
    assert (tuple(path.split(".")), category) in found
    assert SENTINEL not in repr(result)


# --- Formato e conversão -----------------------------------------------------------------


@pytest.mark.parametrize("name", provider_samples.ALL_SOURCES)
def test_fixture_format(name):
    fixture = provider_samples.load_fixture(name)

    assert set(fixture) == {"origin", "received_at", "bodies"}
    assert fixture["origin"] in ("synthetic", "captured")
    assert _received_at(fixture).utcoffset() is not None
    assert isinstance(fixture["bodies"], list)
    assert len(fixture["bodies"]) == BODY_COUNT[name]
    assert all(isinstance(body, dict) for body in fixture["bodies"])


@pytest.mark.parametrize("name", provider_samples.ALL_SOURCES)
def test_fixture_converts(name):
    fixture = provider_samples.load_fixture(name)

    outcome = provider_samples.convert(name, fixture["bodies"], _received_at(fixture))

    if name in provider_samples.HARNESS_SOURCES:
        assert outcome.status is CollectorStatus.OK
        assert outcome.drift_findings == ()
        assert any(
            metric.remaining_percent is not None and 0 <= metric.remaining_percent <= 100
            for metric in outcome.metrics
        )


@pytest.mark.parametrize(("name", "index", "path"), REMOVE_CASES)
def test_missing_field_is_schema_drift(name, index, path):
    fixture = provider_samples.load_fixture(name)
    bodies, container, key = _require_target(fixture, index, path)
    del container[key]

    _assert_drift(name, fixture, bodies, path, DriftCategory.MISSING)


@pytest.mark.parametrize(("name", "index", "path"), TYPE_CASES)
def test_wrong_type_is_schema_drift(name, index, path):
    fixture = provider_samples.load_fixture(name)
    bodies, container, key = _require_target(fixture, index, path)
    # Um texto não serve onde se espera texto (ou `null`): ali vai uma lista.
    current = container[key]
    container[key] = [SENTINEL] if current is None or isinstance(current, str) else SENTINEL

    _assert_drift(name, fixture, bodies, path, DriftCategory.WRONG_TYPE)


@pytest.mark.parametrize(
    ("origin", "outcome"),
    [("synthetic", pytest.fail.Exception), ("captured", pytest.skip.Exception)],
)
@pytest.mark.parametrize(
    ("body", "path"),
    [
        ({"incidents": []}, "incidents.[].id"),
        ({"incidents": None}, "incidents.[].id"),
        ({"rateLimitsByLimitId": None}, "rateLimitsByLimitId.*.primary.usedPercent"),
        ({"rateLimitsByLimitId": {}}, "rateLimitsByLimitId.*.primary.usedPercent"),
        (
            {"rateLimitsByLimitId": {"codex": {"primary": None}}},
            "rateLimitsByLimitId.*.primary.usedPercent",
        ),
    ],
)
def test_field_without_target_depends_on_origin(origin, outcome, body, path):
    fixture = {"origin": origin, "bodies": [body]}

    with pytest.raises(outcome, match=re.escape(path)):
        _require_target(fixture, 0, path)


# --- Fixtures sanitizadas ----------------------------------------------------------------

_PRIVATE = ("pessoa@exemplo.com", "/home/pessoa/projeto")


def _text_edits(value: object):
    """Uma cópia por campo de texto (ou chave de mapa de limite) trocado por dado privado."""
    if isinstance(value, dict):
        for key, child in value.items():
            for edited in _text_edits(child):
                yield {**value, key: edited}
            if key == "codex":
                for private in _PRIVATE:
                    yield {private if k == key else k: v for k, v in value.items()}
    elif isinstance(value, list):
        for position, child in enumerate(value):
            for edited in _text_edits(child):
                yield [*value[:position], edited, *value[position + 1 :]]
    elif isinstance(value, str):
        yield from _PRIVATE


@pytest.mark.parametrize("name", provider_samples.ALL_SOURCES)
def test_fixture_is_sanitized(name):
    bodies = provider_samples.load_fixture(name)["bodies"]

    assert provider_samples.sanitize(name, bodies) == bodies

    extra = copy.deepcopy(bodies)
    extra[0]["conta"] = "qualquer"
    assert provider_samples.sanitize(name, extra) != extra

    for edited in _text_edits(bodies):
        assert provider_samples.sanitize(name, edited) != edited, edited


@pytest.mark.parametrize(
    ("name", "index"), [("status_anthropic", 1), ("status_openai", 1), ("status_opencode", 0)]
)
def test_incident_id_with_private_data_is_detected(name, index):
    fixture = provider_samples.load_fixture(name)
    bodies, incident, key = _require_target(fixture, index, "incidents.[].id")

    for private in (*_PRIVATE, "nome-de-alguem"):
        incident[key] = private
        assert provider_samples.sanitize(name, bodies) != bodies

"""Combinação do resultado de uma coleta com o snapshot anterior (SPEC-4).

Quem grava o snapshot deve chamar `merge_snapshot` com `previous` e `now` lidos depois
de obter a trava curta de escrita (ADR 0002 e ADR 0003).
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from .drift import DriftFinding
from .snapshot import (
    Availability,
    Blocking,
    CollectorSnapshot,
    CollectorStatus,
    FailureReason,
    Harness,
    QuotaMetric,
    WindowKind,
    check_series,
)
from .validation import (
    SnapshotContractError,
    require_instance,
    require_int,
    require_tuple,
    to_utc,
)

# Oscilação de `resets_at` que não conta como ciclo novo numa janela fixa.
RESET_TOLERANCE = timedelta(seconds=60)


@dataclass(frozen=True, kw_only=True)
class CollectionResult:
    harness: Harness
    status: CollectorStatus
    attempted_at: datetime
    generation: int
    metrics: tuple[QuotaMetric, ...] = ()
    complete_listing: bool = False
    failure_reason: FailureReason | None = None
    drift_findings: tuple[DriftFinding, ...] = ()

    def __post_init__(self) -> None:
        require_instance(self.harness, Harness, "harness")
        require_instance(self.status, CollectorStatus, "status")
        object.__setattr__(self, "attempted_at", to_utc(self.attempted_at, "attempted_at"))
        require_int(self.generation, "generation", minimum=0)
        require_instance(self.complete_listing, bool, "complete_listing")
        metrics = require_tuple(self.metrics, QuotaMetric, "metrics")
        findings = require_tuple(self.drift_findings, DriftFinding, "drift_findings")
        object.__setattr__(self, "metrics", metrics)
        object.__setattr__(self, "drift_findings", findings)
        check_series(metrics, self.harness)

        ok = self.status is CollectorStatus.OK
        if ok is not bool(metrics):
            raise SnapshotContractError("'metrics' é obrigatório em 'ok' e proibido nos demais")
        if any(m.availability is Availability.UNAVAILABLE and m.has_value for m in metrics):
            raise SnapshotContractError("'metrics' não aceita 'unavailable' com valor")
        if self.failure_reason is not None:
            require_instance(self.failure_reason, FailureReason, "failure_reason")
        if (self.failure_reason is not None) is not (self.status is CollectorStatus.FAILED):
            raise SnapshotContractError("'failure_reason' existe se, e só se, o estado é 'failed'")
        if ok:
            if any(finding.category.is_breaking for finding in findings):
                raise SnapshotContractError("'drift_findings' de quebra não cabe em 'ok'")
        elif findings and self.failure_reason is not FailureReason.SCHEMA_DRIFT:
            raise SnapshotContractError("'drift_findings' não cabe neste estado")


def merge_snapshot(
    previous: CollectorSnapshot | None, result: CollectionResult, now: datetime
) -> CollectorSnapshot:
    """Aplica o resultado sobre o snapshot anterior; um resultado ignorado devolve o anterior."""
    require_instance(result, CollectionResult, "result")
    now = to_utc(now, "now")
    disabled = result.status is CollectorStatus.DISABLED

    if previous is not None:
        require_instance(previous, CollectorSnapshot, "previous")
        if previous.harness is not result.harness:
            raise SnapshotContractError("'harness' do resultado difere do anterior")
        if not disabled:
            # Coleta iniciada antes de uma desativação nunca reativa o harness.
            if result.generation != previous.generation:
                return previous
            # Resultado fora de ordem. Um `status_at` no futuro indica relógio corrigido.
            if result.attempted_at < previous.status_at <= now:
                return previous

    if disabled:
        generation = (previous.generation if previous else 0) + 1
    else:
        generation = previous.generation if previous else result.generation

    old_metrics = previous.metrics if previous else ()
    last_success_at = previous.last_success_at if previous else None
    findings = previous.drift_findings if previous else ()

    if result.status is CollectorStatus.OK:
        metrics = _merge_metrics(old_metrics, result)
        observed = [m.observed_at for m in result.metrics if m.observed_at is not None]
        last_success_at = max(observed, default=last_success_at)
        findings = result.drift_findings
    elif result.status is CollectorStatus.WAITING:
        metrics = old_metrics
    else:
        metrics = tuple(_mark_unavailable(metric) for metric in old_metrics)
        if result.failure_reason is FailureReason.SCHEMA_DRIFT:
            findings = result.drift_findings

    if disabled:
        last_attempt_at = previous.last_attempt_at if previous else None
    else:
        last_attempt_at = result.attempted_at

    return CollectorSnapshot(
        harness=result.harness,
        generation=generation,
        status=result.status,
        status_at=result.attempted_at,
        metrics=metrics,
        last_attempt_at=last_attempt_at,
        last_success_at=last_success_at,
        failure_reason=result.failure_reason,
        drift_findings=findings,
    )


def discard_readings(previous: CollectorSnapshot, at: datetime) -> CollectorSnapshot:
    """Descarta a leitura de outra identidade (ADR 0009) e avança a `generation`.

    Um snapshot em falha continua em falha, com o mesmo motivo; os demais voltam a aguardar.
    """
    failed = previous.status is CollectorStatus.FAILED
    return CollectorSnapshot(
        harness=previous.harness,
        generation=previous.generation + 1,
        status=previous.status if failed else CollectorStatus.WAITING,
        status_at=at,
        last_attempt_at=previous.last_attempt_at,
        failure_reason=previous.failure_reason,
    )


def _mark_unavailable(metric: QuotaMetric) -> QuotaMetric:
    return replace(metric, availability=Availability.UNAVAILABLE)


def _merge_metrics(
    old_metrics: tuple[QuotaMetric, ...], result: CollectionResult
) -> tuple[QuotaMetric, ...]:
    old_by_series = {metric.identity.series_key: metric for metric in old_metrics}
    merged = [
        _merge_series(old_by_series.pop(new.identity.series_key, None), new)
        for new in result.metrics
    ]
    if not result.complete_listing:
        merged.extend(_mark_unavailable(metric) for metric in old_by_series.values())
    return tuple(merged)


def _merge_series(old: QuotaMetric | None, new: QuotaMetric) -> QuotaMetric:
    if old is None:
        return new
    if new.has_value:
        return _stabilize_reset(old, new)
    # Sem percentual novo, um bloqueio informado ainda vale; `unknown` não apaga o anterior.
    blocking = old.blocking if new.blocking is Blocking.UNKNOWN else new.blocking
    if old.has_value:
        return replace(old, availability=Availability.UNAVAILABLE, blocking=blocking)
    return replace(new, blocking=blocking)


def _stabilize_reset(old: QuotaMetric, new: QuotaMetric) -> QuotaMetric:
    stored = old.identity.resets_at
    received = new.identity.resets_at
    both_fixed = old.identity.window_kind is new.identity.window_kind is WindowKind.FIXED
    if not both_fixed or stored is None or stored <= new.observed_at:
        return new
    if received is not None and abs(received - stored) > RESET_TOLERANCE:
        return new
    return replace(new, identity=replace(new.identity, resets_at=stored))

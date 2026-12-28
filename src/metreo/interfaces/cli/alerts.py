"""Comando `metreo alerts` e avaliação dos alertas ao fim das coletas (issue #17, ADR 0006).

As coletas avaliam (`storage.alerts.refresh`) e entregam as notificações (issue #68, ADR 0008);
as consultas só leem. Nenhuma mensagem leva o texto de uma exceção nem o valor digitado.
"""

import json
import signal
import sys
from datetime import UTC, datetime
from functools import partial

from metreo.core.alerts import INCIDENT_KINDS, ActiveAlert, AlertEvent, AlertKind, AlertView
from metreo.intelligence.alerts import evaluate_incidents, evaluate_quota
from metreo.intelligence.presentation import (
    ALERT_ERROR_TEXTS,
    EVENTS_INCOMPLETE,
    INCIDENTS_UNAVAILABLE,
    NO_ACTIVE_ALERTS,
    NO_EVENTS,
    PACE_UNAVAILABLE,
    QUOTA_UNAVAILABLE,
    alert_pieces,
    event_pieces,
    ordered_alerts,
)
from metreo.interfaces.notifications import delivery
from metreo.storage import alert_settings, alerts, notification_settings
from metreo.storage.records import CorruptState
from metreo.storage.snapshots import ReadError

FORMAT_VERSION = 1
_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
_INTERNAL_ERROR = "metreo: erro interno do METREO"
_RECOVERY = 'veja "Recuperação de estado local" no README'
_INVALID_DEFICIT = "metreo: o limiar deve ser um número maior que 1 e no máximo 100 (ex.: 1.5)"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _say(message: str) -> None:
    print(message, file=sys.stderr)


class _Interrupt(BaseException):
    """`BaseException` para atravessar o motor, que só trata `OSError`."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


def _handle(signum: int, _frame: object) -> None:
    # Um segundo sinal não pode interromper a limpeza do `secret-tool`.
    for other in _SIGNALS:
        signal.signal(other, signal.SIG_IGN)
    raise _Interrupt(signum)


# --- avaliação ---------------------------------------------------------------------------


def after_collect(code: int) -> int:
    """Avalia depois de uma coleta que terminou com 0 ou 1; o código dela é mantido."""
    if code not in (0, 1):
        return code
    previous = {}
    try:
        for signum in _SIGNALS:
            previous[signum] = signal.signal(signum, _handle)
        _evaluate()
    except _Interrupt as interrupt:
        _say("alertas: avaliação interrompida")
        return 128 + interrupt.signum
    except Exception:
        _say("alertas: erro interno do METREO")
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    return code


def _evaluate() -> None:
    threshold, error = alert_settings.read()
    if error is not None:
        _say(f"alertas: limiar de ritmo ignorado ({error.value}); {_RECOVERY}")
    view = alerts.refresh(
        partial(evaluate_quota, deficit_threshold=threshold), evaluate_incidents, _utcnow
    )
    for domain, failure in (("franquias", view.quota_error), ("incidentes", view.incident_error)):
        if failure is not None:
            _say(f"alertas: {domain} não avaliados ({failure.value})")
    for notice in delivery.deliver(view.events, _utcnow):
        _say(notice)


# --- limiar de ritmo ---------------------------------------------------------------------


def pace(deficit: str | None, off: bool) -> int:
    try:
        return _pace(deficit, off)
    except KeyboardInterrupt:  # antes da avaliação, como na espera da trava
        return 130
    except Exception:
        _say(_INTERNAL_ERROR)
        return 1


def _pace(deficit: str | None, off: bool) -> int:
    if deficit is None and not off:
        threshold, error = alert_settings.read()
        if error is not None:
            _say(_settings_error(error))
            return 1
        _print_pace(threshold)
        return 0
    threshold = None
    if not off:
        try:
            threshold = float(deficit)
        except ValueError:
            pass
        if threshold is None or not alert_settings.valid(threshold):
            _say(_INVALID_DEFICIT)
            return 2
    try:
        alert_settings.save(threshold)
    except CorruptState:
        _say(_settings_error(ReadError.CORRUPT_STATE))
        return 1
    except OSError:
        _say(_settings_error(ReadError.UNREADABLE))
        return 1
    code = after_collect(0)
    if code == 0:
        _print_pace(threshold)
    return code


def _print_pace(threshold: float | None) -> None:
    if threshold is None:
        print("alerta de ritmo: desligado")
    else:
        value = str(threshold).removesuffix(".0").replace(".", ",")
        print(f"alerta de ritmo: ligado, com déficit a partir de {value} pp")


def _settings_error(error: ReadError) -> str:
    return (
        f"metreo: {PACE_UNAVAILABLE}: alerts/settings.json: {ALERT_ERROR_TEXTS[error.value]}; "
        f"{_RECOVERY}"
    )


# --- notificações ------------------------------------------------------------------------


def notify(on: bool, off: bool) -> int:
    """Mostra ou grava a preferência das notificações, sem avaliar nem coletar."""
    try:
        if on or off:
            settings = notification_settings.save(on, _utcnow)
        else:
            settings = notification_settings.load()
    except CorruptState:
        _say(_notify_error(ReadError.CORRUPT_STATE))
        return 1
    except OSError:
        _say(_notify_error(ReadError.UNREADABLE))
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception:
        _say(_INTERNAL_ERROR)
        return 1
    print(f"notificações: {'ligadas' if settings.enabled else 'desligadas'}")
    return 0


def _notify_error(error: ReadError) -> str:
    return (
        "metreo: preferência de notificações indisponível: "
        f"{ALERT_ERROR_TEXTS[error.value]}; {_RECOVERY}"
    )


# --- consulta ----------------------------------------------------------------------------


def show(fmt: str | None) -> int:
    """Alertas e eventos já gravados; sai com 1 se algo não pôde ser lido."""
    try:
        view = alerts.read(_utcnow)
        threshold, pace_error = alert_settings.read()
        if fmt == "json":
            print(_render_json(view, _utcnow(), threshold, pace_error))
        else:
            print(_render_text(view, pace_error))
        failed = [
            f"metreo: {domain}: {ALERT_ERROR_TEXTS[error]} ({error.value}); {_RECOVERY}"
            for domain, error in (
                (QUOTA_UNAVAILABLE, view.quota_error),
                (INCIDENTS_UNAVAILABLE, view.incident_error),
            )
            if error is not None
        ]
        if pace_error is not None:
            failed.append(_settings_error(pace_error))
        for line in failed:
            _say(line)
    except KeyboardInterrupt:
        return 130
    except Exception:
        _say(_INTERNAL_ERROR)
        return 1
    return 1 if failed else 0


def _render_text(view: AlertView, pace_error: ReadError | None) -> str:
    lines = ["Alertas ativos"]
    if view.quota_error is not None:
        lines.append(f"  {QUOTA_UNAVAILABLE}")
    if view.incident_error is not None:
        lines.append(f"  {INCIDENTS_UNAVAILABLE}")
    if pace_error is not None:
        lines.append(f"  {PACE_UNAVAILABLE}")
    lines.extend(f"  {' · '.join(alert_pieces(a))}" for a in ordered_alerts(view.active))
    if not view.active and not (view.quota_error or view.incident_error or pace_error):
        lines.append(f"  {NO_ACTIVE_ALERTS}")
    lines += ["", "Eventos das últimas 24 h"]
    lines.extend(f"  {' · '.join(event_pieces(e))}" for e in reversed(view.events))
    if not view.events:
        unread = view.quota_error or view.incident_error
        lines.append(f"  {EVENTS_INCOMPLETE if unread else NO_EVENTS}")
    return "\n".join(lines)


def _utc_text(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


def _item_document(item: ActiveAlert | AlertEvent) -> dict:
    # O bloqueio é da conta: a série que o identifica não diz grupo nem renovação.
    identity = item.identity
    series = None if item.kind is AlertKind.BLOCKED else identity
    incident = None
    if item.kind in INCIDENT_KINDS:
        data = item.incident
        incident = {
            "id": item.incident_id,
            "severity": item.severity,
            "title": None if data is None else data.title,
            "scope": None if data is None else data.scope,
            "started_at": None if data is None else _utc_text(data.started_at),
            "resolved_at": None if data is None else _utc_text(data.resolved_at),
            "link": None if data is None else data.link,
        }
    return {
        "kind": item.kind,
        "harness": item.harness,
        "account": None if identity is None else identity.account,
        "limit_group": None if series is None else series.limit_group,
        "window": item.window,
        "resets_at": None if series is None else _utc_text(series.resets_at),
        "provider": item.provider,
        "incident": incident,
    }


def _render_json(
    view: AlertView, now: datetime, threshold: float | None, pace_error: ReadError | None
) -> str:
    """Envelope versionado; mudança incompatível exige subir `FORMAT_VERSION`."""
    document = {
        "format_version": FORMAT_VERSION,
        "generated_at": _utc_text(now),
        "active": [
            _item_document(alert) | {"current": alert.current}
            for alert in ordered_alerts(view.active)
        ],
        "events": [
            {"id": event.id, "at": _utc_text(event.at)} | _item_document(event)
            for event in view.events
        ],
        "quota_error": view.quota_error,
        "incident_error": view.incident_error,
        "pace": {"deficit_threshold": threshold, "error": pace_error},
    }
    return json.dumps(document, ensure_ascii=False, indent=2)

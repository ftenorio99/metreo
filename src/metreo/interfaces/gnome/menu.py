"""Funções puras que transformam uma leitura do estado no modelo do painel (issue #67).

O menu tem sempre os mesmos itens, na mesma ordem: o que não se aplica fica oculto, para o
backend atualizar no lugar sem recriar o menu (ADR 0007).
"""

from dataclasses import dataclass
from enum import StrEnum

from metreo.core.alerts import AlertError
from metreo.core.bottleneck import has_renewed, most_restrictive
from metreo.core.presentation import (
    FAILURE_TEXTS,
    FIRST_READ_COMMANDS,
    HARNESS_NAMES,
    NEVER_COLLECTED,
    NEVER_COLLECTED_SYMBOL,
    READ_ERROR_SYMBOL,
    READ_ERROR_TEXTS,
    SHORT_NAMES,
    STATE_SYMBOLS,
    STATE_TEXTS,
    format_duration,
    format_local,
    format_percent,
    health_texts,
    metric_marks,
    window_label,
)
from metreo.core.provider_health import HARNESS_PROVIDER
from metreo.core.snapshot import Blocking, CollectorStatus, Harness, QuotaMetric
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.intelligence.presentation import (
    ALERT_SYMBOLS,
    NO_ACTIVE_ALERTS,
    alert_error_texts,
    alert_pieces,
    ordered_alerts,
)
from metreo.intelligence.spending import spending_sentence

from .state import Reading

ICON_WARNING = "dialog-warning-symbolic"
ICON_UNKNOWN = "dialog-question-symbolic"
ICON_NORMAL = "dialog-information-symbolic"
NO_READING = "METREO: sem leitura"
READ_FAILED = "METREO: erro de leitura"
NOT_READ = "ainda não lido"
ALERTS_NOT_READ = "alertas ainda não lidos"
ALERT_LIMIT = 5
WINDOW_LIMIT = 8
TEXT_LIMIT = 100
RETRY_TEXT = "Tentar ler os alertas de franquia de novo"
INTERNAL_ERROR = "! erro interno do METREO na última leitura"
TERMINAL_ERROR = "! não foi possível abrir um terminal; rode metreo tui ou metreo status"
_ERROR_SLOTS = 3  # franquia, incidente e limiar de ritmo
_HEALTH_SLOTS = 3  # estado, causa e falha da última consulta
_SEPARATOR = " · "


class Action(StrEnum):
    TUI = "tui"
    STATUS = "status"
    RETRY = "retry"
    QUIT = "quit"


@dataclass(frozen=True)
class Item:
    key: str
    text: str = ""
    visible: bool = True
    action: Action | None = None
    submenu: tuple[Item, ...] = ()


@dataclass(frozen=True)
class Model:
    label: str
    icon: str
    description: str
    items: tuple[Item, ...]


def clean(text: str) -> str:
    """Corta em 100 caracteres e tira o `_`, que a extensão do Ubuntu trata como atalho."""
    text = " ".join(text.replace("_", " ").splitlines())
    return text if len(text) <= TEXT_LIMIT else text[: TEXT_LIMIT - 1] + "…"


def _item(key: str, text: str | None, **options) -> Item:
    """Sem texto, o item fica oculto."""
    if text is None:
        return Item(key, visible=False, **options)
    return Item(key, clean(text), **options)


def _window(reading: Reading, harness: Harness) -> QuotaMetric | None:
    """A janela do harness; um desabilitado não tem uma, mesmo com métricas guardadas."""
    snapshot = reading.snapshots[harness].snapshot
    if snapshot is None or snapshot.status is CollectorStatus.DISABLED:
        return None
    return most_restrictive(snapshot.metrics, reading.at)


def _label_window(reading: Reading) -> QuotaMetric | None:
    """A mais restritiva de todos; no empate, a ordem de `Harness`."""
    metrics = []
    for harness in Harness:
        snapshot = reading.snapshots[harness].snapshot
        if snapshot is not None and snapshot.status is not CollectorStatus.DISABLED:
            metrics.extend(snapshot.metrics)
    return most_restrictive(metrics, reading.at)


def _percent(metric: QuotaMetric) -> str:
    return format_percent(metric.remaining_percent, metric.precision)


def _marks(reading: Reading, metric: QuotaMetric) -> list[str]:
    snapshot = reading.snapshots[metric.identity.harness].snapshot
    return metric_marks(snapshot, metric, reading.at)


def _label_text(reading: Reading, metric: QuotaMetric) -> str:
    name = SHORT_NAMES[metric.identity.harness][0]
    parts = [name, _percent(metric), metric.identity.window, *_marks(reading, metric)]
    return clean(" ".join(parts))


def _panel(reading: Reading | None) -> tuple[str, str, str]:
    """Rótulo, ícone e descrição acessível."""
    if reading is None:
        return NO_READING, ICON_UNKNOWN, NO_READING
    window = _label_window(reading)
    if window is None:
        unread = any(read.error is not None for read in reading.snapshots.values())
        label = READ_FAILED if unread else NO_READING
    else:
        label = _label_text(reading, window)
    active = bool(reading.alerts.active)
    if active or (window is not None and window.blocking is Blocking.BLOCKED):
        icon = ICON_WARNING
    else:
        icon = ICON_UNKNOWN if window is None else ICON_NORMAL
    if window is not None:
        state = "atenção" if icon == ICON_WARNING else "normal"
        description = f"METREO: {state}; {label}"
    else:
        description = f"METREO: atenção; {label}" if active else label
    return label, icon, description


def _renewal(reading: Reading, metric: QuotaMetric | None) -> str | None:
    if metric is None or metric.identity.resets_at is None:
        return None
    if has_renewed(metric, reading.at):
        return "renovação já passou"
    resets_at = metric.identity.resets_at
    left = format_duration(resets_at - reading.at)
    return f"renova em {format_local(resets_at)} (faltam {left})"


def _last_success(reading: Reading, harness: Harness) -> str | None:
    snapshot = reading.snapshots[harness].snapshot
    if snapshot is None or snapshot.last_success_at is None:
        return None
    moment = snapshot.last_success_at
    text = f"última leitura válida: {format_local(moment)}"
    if moment > reading.at:
        return text
    return f"{text} (há {format_duration(reading.at - moment)})"


def _submenu(harness: Harness, texts: dict[str, str | None]) -> tuple[Item, ...]:
    slots = ["state", "command", "renewal"]
    slots += [f"window{n}" for n in range(WINDOW_LIMIT)]
    slots += ["more"]
    slots += [f"health{n}" for n in range(_HEALTH_SLOTS)]
    slots += ["success"]
    return tuple(_item(f"{harness.value}.{slot}", texts.get(slot)) for slot in slots)


def _window_text(metric: QuotaMetric, reading: Reading) -> str:
    """`janela: frase`; sem espaço, o corte é no nome do grupo, nunca na frase."""
    sentence = spending_sentence(metric, DEFAULT_POLICIES[metric.identity.harness], reading.at)
    text = f"{window_label(metric)}: {sentence}"
    group = metric.identity.limit_group
    if len(text) <= TEXT_LIMIT or group == "default":
        return text
    window = f"{metric.identity.window}: {sentence}"
    # Sobram o espaço antes da janela e as reticências.
    room = TEXT_LIMIT - len(window) - 2
    return f"{group[:room]}… {window}" if room > 0 else window


def _window_texts(reading: Reading, harness: Harness) -> dict[str, str]:
    """As janelas com valor, na ordem da TUI, com `default` primeiro."""
    snapshot = reading.snapshots[harness].snapshot
    if snapshot is None or snapshot.status is CollectorStatus.DISABLED:
        return {}
    valued = [metric for metric in snapshot.metrics if metric.has_value]
    valued.sort(key=lambda metric: metric.identity.limit_group != "default")
    texts = {f"window{n}": _window_text(m, reading) for n, m in enumerate(valued[:WINDOW_LIMIT])}
    hidden = len(valued) - WINDOW_LIMIT
    if hidden > 0:
        noun = "janela" if hidden == 1 else "janelas"
        texts["more"] = f"e mais {hidden} {noun}; veja na TUI"
    return texts


def _harness_item(reading: Reading | None, harness: Harness) -> Item:
    name = HARNESS_NAMES[harness]
    if reading is None:
        text = f"{NEVER_COLLECTED_SYMBOL} {name}{_SEPARATOR}{NOT_READ}"
        return _item(harness.value, text, submenu=_submenu(harness, {"state": NOT_READ}))

    read = reading.snapshots[harness]
    snapshot = read.snapshot
    texts: dict[str, str | None] = {}
    if read.error is not None:
        symbol, state = READ_ERROR_SYMBOL, READ_ERROR_TEXTS[read.error]
        texts["state"] = state
    elif snapshot is None:
        symbol, state = NEVER_COLLECTED_SYMBOL, NEVER_COLLECTED
        texts["state"] = state
        texts["command"] = f"rode `{FIRST_READ_COMMANDS[harness]}`"
    else:
        symbol, state = STATE_SYMBOLS[snapshot.status], STATE_TEXTS[snapshot.status]
        reason = snapshot.failure_reason
        texts["state"] = state if reason is None else f"{state} ({FAILURE_TEXTS[reason]})"

    health = reading.health[HARNESS_PROVIDER[harness]]
    error = None if health.error is None else health.error.value
    provider = health_texts(HARNESS_PROVIDER[harness], health.health, error, reading.at)
    for number, text in enumerate(provider[:_HEALTH_SLOTS]):
        texts[f"health{number}"] = text

    texts.update(_window_texts(reading, harness))
    metric = _window(reading, harness)
    if metric is None:
        pieces = [state]
    else:
        texts["renewal"] = _renewal(reading, metric)
        pieces = [
            f"{_percent(metric)} {window_label(metric)}",
            *_marks(reading, metric),
        ]
    texts["success"] = _last_success(reading, harness)
    text = _SEPARATOR.join([f"{symbol} {name}", *pieces, provider[0]])
    return _item(harness.value, text, submenu=_submenu(harness, texts))


def _alert_items(reading: Reading | None) -> list[Item]:
    errors: list[str] = []
    active: list[str] = []
    none = ALERTS_NOT_READ if reading is None else None
    if reading is not None:
        found = reading.alerts
        pace = None if found.pace_error is None else found.pace_error.value
        errors = alert_error_texts(found.quota_error, found.incident_error, pace)
        active = [
            f"{ALERT_SYMBOLS[alert.kind]} {_SEPARATOR.join(alert_pieces(alert))}"
            for alert in ordered_alerts(found.active)
        ]
        if not errors and not active:
            none = NO_ACTIVE_ALERTS
    items = [
        _item(f"alerts.error{n}", f"! {errors[n]}" if n < len(errors) else None)
        for n in range(_ERROR_SLOTS)
    ]
    items += [
        _item(f"alerts.active{n}", active[n] if n < len(active) else None)
        for n in range(ALERT_LIMIT)
    ]
    hidden = len(active) - ALERT_LIMIT
    more = f"e mais {hidden}; veja na TUI ou em metreo alerts" if hidden > 0 else None
    items += [_item("alerts.more", more), _item("alerts.none", none)]
    return items


def build(
    reading: Reading | None, *, internal_error: bool = False, terminal_error: bool = False
) -> Model:
    """Sem `reading`, o modelo inicial, de antes de a primeira leitura terminar."""
    label, icon, description = _panel(reading)
    if reading is None:
        read_at = "estado ainda não lido"
    else:
        read_at = f"estado lido às {reading.at.astimezone():%H:%M}"
    key_missing = reading is not None and reading.alerts.quota_error is AlertError.KEY_UNAVAILABLE
    items = (
        _item("read_at", read_at),
        *(_harness_item(reading, harness) for harness in Harness),
        *_alert_items(reading),
        _item("retry", RETRY_TEXT if key_missing else None, action=Action.RETRY),
        _item("internal_error", INTERNAL_ERROR if internal_error else None),
        _item("terminal_error", TERMINAL_ERROR if terminal_error else None),
        _item("tui", "Abrir painel (TUI)", action=Action.TUI),
        _item("status", "Abrir status na CLI", action=Action.STATUS),
        _item("quit", "Sair", action=Action.QUIT),
    )
    return Model(label, icon, description, items)

"""Alertas na TUI: leitura fora da thread de interface e textos do bloco e da tela (#17).

A TUI só lê o que a última avaliação deixou; quem avalia são as coletas (ADR 0006). Ler pode
consultar o cofre, por isso a leitura roda numa thread `daemon`, recolhida pelo `tick`.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from textual.content import Content

from metreo.core.alerts import AlertKind, AlertView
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
from metreo.storage import alert_settings, alerts
from metreo.storage.snapshots import ReadError

BLOCK_LIMIT = 5
BLOCK_TITLE = "a Alertas"
READING = "lendo alertas…"
INTERNAL_ERROR = "! alertas: erro interno"
_SYMBOLS = {
    AlertKind.BLOCKED: "■",
    AlertKind.QUOTA_CRITICAL: "✖",
    AlertKind.INCIDENT_OPENED: "◆",
    AlertKind.INCIDENT_SEVERITY_CHANGED: "◇",
    AlertKind.INCIDENT_RESOLVED: "✓",
    AlertKind.WINDOW_RENEWED: "●",
    AlertKind.PACE_DEFICIT: "▼",
}
# A cor só reforça o símbolo e o texto do tipo.
_COLORS = {"■": "ansi_red", "✖": "ansi_red", "!": "ansi_red", "●": "ansi_green"}
_COLORS |= dict.fromkeys("◆◇▼", "ansi_yellow")


@dataclass(frozen=True)
class Reading:
    """Uma leitura dos alertas; `view` é `None` quando ela falhou de forma inesperada."""

    view: AlertView | None = None
    pace_error: ReadError | None = None


def load(clock: Callable[[], datetime]) -> Reading:
    view = alerts.read(clock)
    _, pace_error = alert_settings.read()
    return Reading(view, pace_error)


class AlertReader:
    """No máximo uma leitura em andamento; os pedidos feitos durante ela viram só mais uma."""

    def __init__(self, read: Callable[[], Reading]) -> None:
        self._read = read
        self._thread: threading.Thread | None = None
        self._result = Reading()
        self._pending = False

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def request(self) -> None:
        if self._thread is None:
            self._start()
        else:
            self._pending = True

    def reap(self) -> Reading | None:
        """O resultado da leitura terminada, se há um; inicia a que ficou pendente."""
        if self._thread is None or self._thread.is_alive():
            return None
        self._thread = None
        result = self._result
        if self._pending:
            self._pending = False
            self._start()
        return result

    def stop(self) -> None:
        """Ao sair, a leitura em andamento termina, mas nenhuma outra começa."""
        self._pending = False

    def _start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._result = self._read()
        except Exception:
            self._result = Reading()


def _line(text: str) -> Content:
    """Colore só o símbolo, o primeiro caractere: o texto fica na cor normal."""
    content = Content(text)
    color = _COLORS.get(text[0])
    return content if color is None else content.stylize(color, 0, 1)


def _item(kind: AlertKind, pieces: list[str]) -> Content:
    return _line(f"{_SYMBOLS[kind]} {' · '.join(pieces)}")


def _error_lines(reading: Reading) -> list[Content]:
    view = reading.view
    errors = (
        (QUOTA_UNAVAILABLE, view.quota_error),
        (INCIDENTS_UNAVAILABLE, view.incident_error),
        (PACE_UNAVAILABLE, reading.pace_error and reading.pace_error.value),
    )
    lines = []
    for domain, error in errors:
        if error is not None:
            lines.append(_line(f"! {domain}: {ALERT_ERROR_TEXTS[error]}"))
    return lines


def _active_lines(reading: Reading, limit: int | None) -> list[Content]:
    active = ordered_alerts(reading.view.active)
    shown = active[:limit]
    lines = _error_lines(reading)
    lines.extend(_item(alert.kind, alert_pieces(alert)) for alert in shown)
    if len(active) > len(shown):
        lines.append(Content(f"e mais {len(active) - len(shown)} · tecle a"))
    if not lines:
        lines.append(Content(NO_ACTIVE_ALERTS))
    return lines


def block_title(reading: Reading | None) -> str:
    """O título do bloco: a tecla que abre a tela e, havendo, quantos alertas estão ativos."""
    count = 0 if reading is None or reading.view is None else len(reading.view.active)
    if not count:
        return BLOCK_TITLE
    return f"{BLOCK_TITLE} · {count} {'ativo' if count == 1 else 'ativos'}"


def block_content(reading: Reading | None) -> Content:
    """O bloco do painel."""
    if reading is None:
        lines = [Content(READING)]
    elif reading.view is None:
        lines = [_line(INTERNAL_ERROR)]
    else:
        lines = _active_lines(reading, BLOCK_LIMIT)
    return Content("\n").join(lines)


def screen_content(reading: Reading | None) -> Content:
    """A tela completa: os ativos e os eventos das últimas 24 h."""
    if reading is None or reading.view is None:
        return block_content(reading)
    events = [_item(e.kind, event_pieces(e)) for e in reversed(reading.view.events)]
    lines = [Content.styled("Alertas ativos", "bold"), *_active_lines(reading, None)]
    lines += [Content(""), Content.styled("Eventos das últimas 24 h", "bold")]
    # Sem ler um domínio, a falta de eventos não quer dizer que não houve nenhum.
    unread = reading.view.quota_error or reading.view.incident_error
    lines += events or [Content(EVENTS_INCOMPLETE if unread else NO_EVENTS)]
    return Content("\n").join(lines)

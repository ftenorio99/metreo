"""Falsos das páginas de status (issue #14): amostras reduzidas das respostas reais.

Nenhum teste acessa a internet: as fontes apontam para um servidor em `127.0.0.1`.
"""

import copy
from dataclasses import replace
from datetime import UTC, datetime

from metreo.collectors.provider_status import SOURCES, Source
from metreo.core.provider_health import Provider
from opencode_fakes import FakeServer, Handler

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
NOW_MS = int(NOW.timestamp() * 1000)

CLAUDE_CODE, CLAUDE_API = SOURCES[Provider.ANTHROPIC].components
CODEX_CLI, CODEX_API = SOURCES[Provider.OPENAI].components


def summary(*ids: str) -> dict:
    return {
        "page": {"id": "pagina"},
        "components": [
            {"id": identifier, "name": "Login", "status": "operational", "position": 1}
            for identifier in (*ids, "outro-produto")
        ],
        "status": {"indicator": "none"},
    }


def statuspage_incident(identifier: str = "km1ylh66ddcx", **changes) -> dict:
    incident = {
        "id": identifier,
        "name": "Elevated errors",
        "status": "investigating",
        "impact": "minor",
        "created_at": "2026-12-22T10:00:00.000Z",
        "updated_at": "2026-12-22T11:00:00.000Z",
        "resolved_at": None,
        "incident_updates": [{"body": "corpo-que-nao-se-grava"}],
        "shortlink": "https://exemplo.invalid/curto",
    }
    return {**incident, **changes}


def opencode_status(**changes) -> dict:
    body = {
        "updatedAt": NOW_MS,
        "since": NOW_MS,
        "stale": False,
        "status": "operational",
        "components": [
            {"service": name, "status": "operational", "reason": "none", "models": []}
            for name in ("console", "inference", "go", "payg")
        ],
        "incidents": [],
        "notes": [],
        "history": [],
    }
    return {**body, **changes}


def opencode_incident(identifier: str = "go-1796134172502", **changes) -> dict:
    incident = {
        "id": identifier,
        "event": identifier,
        "service": "go",
        "startedAt": NOW_MS - 3_600_000,
        "resolvedAt": None,
        "status": "degraded",
        "reason": "latency",
        "models": [],
    }
    return {**incident, **changes}


def bodies() -> dict:
    """Uma resposta por caminho do servidor falso; o teste altera a cópia dele."""
    return copy.deepcopy(
        {
            "/anthropic/0": summary(CLAUDE_CODE, CLAUDE_API),
            "/anthropic/1": {"page": {}, "incidents": []},
            "/openai/0": summary(CODEX_CLI, CODEX_API),
            "/openai/1": {"page": {}, "incidents": []},
            "/opencode/0": opencode_status(),
        }
    )


class StatusServer(FakeServer):
    """Responde cada caminho com o corpo dele; `hanging` não responde até `release`."""

    def __init__(self) -> None:
        super().__init__(self._respond)
        self.bodies = bodies()
        self.statuses: dict[str, int] = {}
        self.hanging: set[str] = set()

    def _respond(self, handler: Handler) -> None:
        if handler.path in self.hanging:
            self.arrived.set()
            self.release.wait(30)
            return
        handler.send_json(self.bodies[handler.path], self.statuses.get(handler.path, 200))

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def source(self, provider: Provider) -> Source:
        real = SOURCES[provider]
        urls = tuple(f"{self.base}/{provider.value}/{n}" for n in range(len(real.urls)))
        return replace(real, urls=urls)

    @property
    def sources(self) -> dict[Provider, Source]:
        return {provider: self.source(provider) for provider in SOURCES}

    def paths(self) -> list[str]:
        return sorted(request["path"] for request in self.requests)

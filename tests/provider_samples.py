"""Amostras das respostas dos provedores: diagnóstico e captura sanitizada (issue #72).

`uv run python tests/provider_samples.py check [fonte]` consulta as fontes e mostra só o
resultado. `capture <fonte> [--write]` devolve a fixture sanitizada. O corpo bruto não é
gravado, impresso nem sai da função que consulta a fonte, e nada em
`$XDG_STATE_HOME/metreo/` é lido ou alterado.
"""

import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from metreo.collectors import (
    antigravity,
    claude_code,
    codex_app_server,
    codex_cli,
    http_json,
    opencode_go,
    provider_status,
)
from metreo.core.drift import DriftFinding
from metreo.core.provider_health import Provider
from metreo.core.snapshot import CollectorStatus, FailureReason
from metreo.interfaces.cli import antigravity as antigravity_cli

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MAX_STDIN_BYTES = 1_048_576

HARNESS_SOURCES = ("claude_code", "codex_cli", "antigravity", "opencode_go")
STATUS_SOURCES = {
    "status_anthropic": Provider.ANTHROPIC,
    "status_openai": Provider.OPENAI,
    "status_opencode": Provider.OPENCODE,
}
ALL_SOURCES = (*HARNESS_SOURCES, *STATUS_SOURCES)
CONSULTABLE_SOURCES = tuple(name for name in ALL_SOURCES if name != "claude_code")

OK = "ok"
NO_READING = "sem leitura"
ABSENT = "ausente"
FAILED = "falhou"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


# --- Conversão ---------------------------------------------------------------------------


def convert(name: str, bodies: list, received_at: datetime):
    """Passa os corpos pela conversão que o coletor da fonte já usa.

    Fontes de harness devolvem um `CollectionResult`; as de saúde, o par de estado e
    incidentes, ou levantam `ProviderStatusFailure`.
    """
    if name in STATUS_SOURCES:
        source = provider_status.SOURCES[STATUS_SOURCES[name]]
        return source.convert(tuple(bodies), source, received_at)
    (body,) = bodies
    if name == "claude_code":
        return _convert_statusline(body, received_at)
    converter = {"codex_cli": codex_cli, "antigravity": antigravity, "opencode_go": opencode_go}
    return converter[name].build_result(
        body, attempted_at=received_at, observed_at=received_at, generation=0
    )


def _convert_statusline(body: object, received_at: datetime):
    def apply(state, payload):
        raw = json.dumps(payload).encode("utf-8")
        return claude_code.apply_capture(state, raw, "amostra", received_at, received_at)

    first = apply(None, body)
    # A janela só é aceita a partir da segunda leitura da mesma sessão, com o tempo de
    # API maior que o da primeira.
    cost = body.get("cost") if isinstance(body, dict) else None
    duration = cost.get("total_api_duration_ms") if isinstance(cost, dict) else None
    if isinstance(duration, (int, float)) and not isinstance(duration, bool):
        body = {**body, "cost": {**cost, "total_api_duration_ms": duration + 1}}
    state = apply(first, body) or first
    return claude_code.build_result(state, True, received_at, 0)


# --- Sanitização -------------------------------------------------------------------------

_STATUS_WORD = re.compile(r"[a-z_]{1,32}")
_DURATION = re.compile(r"[1-9][0-9]{0,8}[mhd]")
_INCIDENTS_KEPT = 3


class _Aliases:
    """O mesmo original recebe o mesmo substituto, numerado pela ordem de aparição."""

    def __init__(self) -> None:
        self._known: dict[tuple[str, str], str] = {}

    def get(self, value: object, template: str) -> str | None:
        if value is None:
            return None
        key = (template, json.dumps(value, sort_keys=True))
        if key not in self._known:
            count = sum(1 for known, _ in self._known if known == template)
            self._known[key] = template.format(count + 1)
        return self._known[key]


def _keep(value: object) -> object:
    """Número, booleano ou `null`; texto onde não se espera texto nunca é mantido."""
    if value is None or isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return "texto"


def _date(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            datetime.fromisoformat(value)
            return value
        except ValueError:
            pass
    return "texto"


def _word(value: object) -> str | None:
    if value is None or (isinstance(value, str) and _STATUS_WORD.fullmatch(value)):
        return value
    return "desconhecido"


def _replace(substitute: object) -> Callable[[object], object]:
    return lambda value: None if value is None else substitute


def _obj(value: object, fields: dict[str, Callable[[object], object]]) -> object:
    """Só os campos declarados e presentes; o resto é descartado."""
    if not isinstance(value, dict):
        return None if value is None else "texto"
    return {key: rule(value[key]) for key, rule in fields.items() if key in value}


def _items(value: object, rule: Callable[[object], object]) -> object:
    if not isinstance(value, list):
        return None if value is None else "texto"
    return [rule(item) for item in value]


def sanitize(name: str, bodies: list) -> list:
    """Corpos só com os campos e valores permitidos para a fonte (spec da issue #72)."""
    aliases = _Aliases()
    if name in ("status_anthropic", "status_openai"):
        summary, listing = bodies
        components = provider_status.SOURCES[STATUS_SOURCES[name]].components
        return [
            _statuspage_summary(summary, components),
            _statuspage_incidents(listing, components, aliases),
        ]
    (body,) = bodies
    if name == "status_opencode":
        components = provider_status.SOURCES[STATUS_SOURCES[name]].components
        return [_opencode_status(body, components, aliases)]
    if name == "claude_code":
        return [_statusline(body)]
    if name == "codex_cli":
        return [_codex(body, aliases)]
    if name == "antigravity":
        return [_antigravity(body, aliases)]
    return [_opencode_usage(body)]


def _statusline(body: object) -> object:
    window = {"used_percentage": _keep, "resets_at": _keep}
    return _obj(
        body,
        {
            "session_id": _replace("sessao-sintetica"),
            "cost": lambda cost: _obj(cost, {"total_api_duration_ms": _replace(1000)}),
            "rate_limits": lambda limits: _obj(
                limits, {name: lambda v: _obj(v, window) for name in claude_code.WINDOWS}
            ),
        },
    )


def _codex(body: object, aliases: _Aliases) -> object:
    window = {"usedPercent": _keep, "windowDurationMins": _keep, "resetsAt": _keep}

    def group(value: object) -> object:
        return value if value == "codex" else aliases.get(value, "limite-{}")

    def limit(value: object) -> object:
        return _obj(
            value,
            {
                "limitId": group,
                "primary": lambda v: _obj(v, window),
                "secondary": lambda v: _obj(v, window),
            },
        )

    def by_id(value: object) -> object:
        if not isinstance(value, dict):
            return None if value is None else "texto"
        return {group(key): limit(item) for key, item in value.items()}

    return _obj(
        body,
        {
            "rateLimits": limit,
            "rateLimitsByLimitId": by_id,
            "ordinaryUsageAllowed": _keep,
            "accountId": _replace("conta-sintetica"),
        },
    )


def _antigravity(body: object, aliases: _Aliases) -> object:
    def bucket_id(value: object) -> str | None:
        text = value if isinstance(value, str) else ""
        prefix = next((p for p in ("gemini", "3p") if text.startswith(f"{p}-")), "id")
        return aliases.get(value, prefix + "-{}")

    def window(value: object) -> str | None:
        if value is None:
            return None
        known = isinstance(value, str) and (value == "weekly" or _DURATION.fullmatch(value))
        return value if known else "desconhecida"

    bucket = {
        "id": bucket_id,
        "window": window,
        "remaining_fraction": _keep,
        "reset_time": _date,
    }
    group = {
        "name": lambda v: aliases.get(v, "Grupo {}"),
        "buckets": lambda v: _items(v, lambda item: _obj(item, bucket)),
    }
    data = {"groups": lambda v: _items(v, lambda item: _obj(item, group))}
    return _obj(
        body,
        {
            "status": lambda v: v if v in (None, "SUCCESS") else "desconhecido",
            "command": lambda v: _obj(v, {"data": lambda d: _obj(d, data)}),
        },
    )


def _opencode_usage(body: object) -> object:
    window = {"percent": _keep, "resetsAt": _date}
    windows = {name: lambda v: _obj(v, window) for name in ("rolling", "weekly", "monthly")}
    return _obj(body, {"usage": lambda usage: _obj(usage, windows)})


def _only(value: object, key: str, allowed: tuple[str, ...]) -> object:
    """Os componentes do harness; os de outros produtos saem da lista."""
    if not isinstance(value, list):
        return None if value is None else "texto"
    return [
        _obj(item, {key: lambda v: v, "status": _word})
        for item in value
        if isinstance(item, dict) and item.get(key) in allowed
    ]


def _statuspage_summary(body: object, components: tuple[str, ...]) -> object:
    return _obj(body, {"components": lambda v: _only(v, "id", components)})


def _statuspage_incidents(body: object, components: tuple[str, ...], aliases: _Aliases) -> object:
    def component_id(value: object) -> object:
        return value if value is None or value in components else "outro-componente"

    incident = {
        "id": lambda v: aliases.get(v, "incidente-{}"),
        "name": lambda v: aliases.get(v, "Incidente {}"),
        "status": _word,
        "impact": _word,
        "created_at": _date,
        "updated_at": _date,
        "started_at": _date,
        "resolved_at": _date,
        "components": lambda v: _items(v, lambda item: _obj(item, {"id": component_id})),
    }
    return _obj(
        body,
        {"incidents": lambda v: _items(_first(v), lambda item: _obj(item, incident))},
    )


def _opencode_status(body: object, components: tuple[str, ...], aliases: _Aliases) -> object:
    def service(value: object) -> object:
        return value if value is None or value in components else "outro-servico"

    incident = {
        "id": lambda v: aliases.get(v, "incidente-{}"),
        "service": service,
        "status": _word,
        "startedAt": _keep,
        "resolvedAt": _keep,
    }
    return _obj(
        body,
        {
            "updatedAt": _keep,
            "stale": _keep,
            "components": lambda v: _only(v, "service", components),
            "incidents": lambda v: _items(_first(v), lambda item: _obj(item, incident)),
        },
    )


def _first(value: object) -> object:
    return value[:_INCIDENTS_KEPT] if isinstance(value, list) else value


# --- Consulta ----------------------------------------------------------------------------


class _Absent(Exception):
    """Executável fora do `PATH` ou nenhuma chave configurada."""


class _KeyFailure(Exception):
    reason = FailureReason.AUTH_ERROR


_FAILURES = (
    _KeyFailure,
    codex_app_server.CodexFailure,
    antigravity.AntigravityFailure,
    opencode_go.OpenCodeGoFailure,
    http_json.HttpJsonFailure,
    provider_status.ProviderStatusFailure,
)


@dataclass(frozen=True)
class Report:
    """O que sai de uma consulta: nunca o corpo bruto, só a amostra já sanitizada."""

    source: str
    state: str
    reason: FailureReason | None = None
    findings: tuple[DriftFinding, ...] = ()
    sample: dict | None = None


def _read_codex() -> tuple[list, datetime]:
    executable = codex_app_server.find_on_path(os.environ.get("PATH"))
    if executable is None:
        raise _Absent
    env = codex_app_server.child_env(os.environ, None)
    with tempfile.TemporaryDirectory(prefix="metreo-amostra-") as directory:
        try:
            read = codex_app_server.read_rate_limits(executable, cwd=Path(directory), env=env)
        except codex_app_server.CodexAbsent:
            raise _Absent from None
    return [read.result], read.received_at


def _read_antigravity() -> tuple[list, datetime]:
    executable = shutil.which("agy", path=os.environ.get("PATH", ""))
    if executable is None:
        raise _Absent
    env = antigravity_cli.child_env(os.environ)
    with tempfile.TemporaryDirectory(prefix="metreo-amostra-") as directory:
        body, received_at = antigravity.read_usage(
            os.path.abspath(executable), cwd=Path(directory), env=env
        )
    return [body], received_at


def _read_opencode_go() -> tuple[list, datetime]:
    resolution = opencode_go.resolve_key(os.environ)
    if resolution.problem is opencode_go.KeyProblem.MISSING:
        raise _Absent
    if resolution.key is None:
        raise _KeyFailure
    read = opencode_go.fetch_usage(resolution.key, opencode_go.ROUTES[0])
    return [read.body], read.received_at


def _read_status(name: str) -> tuple[list, datetime]:
    bodies = []
    for url in provider_status.SOURCES[STATUS_SOURCES[name]].urls:
        body, received_at = http_json.get_json(
            url,
            socket_timeout=provider_status.SOCKET_TIMEOUT,
            total_timeout=provider_status.TOTAL_TIMEOUT,
        )
        bodies.append(body)
    return bodies, received_at


def query(name: str) -> Report:
    """Consulta uma fonte uma vez, sem nova tentativa. Nunca levanta exceção."""
    readers = {
        "codex_cli": _read_codex,
        "antigravity": _read_antigravity,
        "opencode_go": _read_opencode_go,
    }
    try:
        bodies, received_at = readers[name]() if name in readers else _read_status(name)
        return _assess(name, bodies, received_at)
    except _Absent:
        return Report(name, ABSENT)
    except _FAILURES as error:
        return Report(name, FAILED, error.reason)
    except Exception:
        return Report(name, FAILED, FailureReason.INTERNAL_ERROR)


def _assess(name: str, bodies: list, received_at: datetime) -> Report:
    outcome = convert(name, bodies, received_at)
    findings: tuple[DriftFinding, ...] = ()
    if name in HARNESS_SOURCES:
        findings = outcome.drift_findings
        if outcome.status is CollectorStatus.WAITING:
            return Report(name, NO_READING, findings=findings)
        if outcome.status is not CollectorStatus.OK:
            return Report(name, FAILED, outcome.failure_reason, findings)
    return Report(name, OK, findings=findings, sample=_sample(name, bodies, received_at, outcome))


def _sample(name: str, bodies: list, received_at: datetime, outcome) -> dict | None:
    """A fixture sanitizada, ou `None` se ela não reproduz a leitura da resposta bruta."""
    try:
        clean = sanitize(name, bodies)
        again = convert(name, clean, received_at)
        if name in HARNESS_SOURCES:
            same = again.status is CollectorStatus.OK and len(again.metrics) == len(outcome.metrics)
        else:
            same = again[0] == outcome[0]
    except Exception:
        return None
    if not same:
        return None
    return {
        "origin": "captured",
        "received_at": received_at.astimezone(UTC).isoformat(),
        "bodies": clean,
    }


def report_lines(report: Report) -> list[str]:
    """A linha do resultado e uma por achado de drift (só as fontes de harness os têm)."""
    result = report.state if report.reason is None else f"{report.state} ({report.reason.value})"
    return [f"{report.source}: {result}", *finding_lines(report)]


def finding_lines(report: Report) -> list[str]:
    return [
        f"{report.source}: drift em {'.'.join(f.path) or '(raiz)'}: {f.category.value}, "
        f"esperado {'|'.join(f.expected) if f.expected else '-'}, "
        f"encontrado {f.found or '-'}, contagem {f.count}"
        for f in report.findings
    ]


# --- Linha de comando --------------------------------------------------------------------


def _say(message: str) -> None:
    print(message, file=sys.stderr)


def _check(source: str | None) -> int:
    code = 0
    for name in (source,) if source else CONSULTABLE_SOURCES:
        report = query(name)
        print("\n".join(report_lines(report)), flush=True)
        if report.state == FAILED or (report.state == ABSENT and source):
            code = 1
    return code


def _query_statusline() -> Report | str:
    """Lê o JSON da statusline da entrada padrão; devolve a mensagem se ele não serve."""
    name = "claude_code"
    try:
        data = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
        if not data:
            return f"{name}: entrada vazia"
        if len(data) > MAX_STDIN_BYTES:
            return f"{name}: entrada acima de 1 MiB"
        try:
            body = json.loads(data.decode("utf-8"))
        except ValueError, RecursionError:
            body = None
        if not isinstance(body, dict):
            return f"{name}: falhou ({FailureReason.INVALID_RESPONSE.value})"
        return _assess(name, [body], datetime.now(UTC))
    except Exception:
        return Report(name, FAILED, FailureReason.INTERNAL_ERROR)


def _capture(name: str, write: bool) -> int:
    if name == "claude_code":
        if sys.stdin.isatty():
            _say(
                "uso: este comando lê da entrada padrão o JSON da statusline; aponte o "
                "statusLine.command do Claude Code para ele por um momento (veja o README)"
            )
            return 2
        report = _query_statusline()
        if isinstance(report, str):
            _say(report)
            return 1
    else:
        report = query(name)
    if report.state != OK:
        _say("\n".join(report_lines(report)))
        return 1
    if report.sample is None:
        _say(f"{name}: a amostra sanitizada não reproduz a leitura; nada foi capturado")
        return 1
    for line in finding_lines(report):
        _say(line)
    text = json.dumps(report.sample, indent=2) + "\n"
    if not write:
        sys.stdout.write(text)
        return 0
    path = FIXTURES / f"{name}.json"
    _write_atomic(path, text)
    print(path.relative_to(FIXTURES.parent.parent))
    return 0


def _write_atomic(path: Path, text: str) -> None:
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o644)
            handle.write(text)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="provider_samples.py")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="consulta as fontes e mostra o resultado")
    check.add_argument("source", nargs="?", choices=CONSULTABLE_SOURCES)
    capture = commands.add_parser("capture", help="devolve a fixture sanitizada de uma fonte")
    capture.add_argument("source", choices=ALL_SOURCES)
    capture.add_argument("--write", action="store_true", help="grava em tests/fixtures/")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return stop.code
    try:
        if args.command == "check":
            return _check(args.source)
        return _capture(args.source, args.write)
    except KeyboardInterrupt:
        _say("interrompido")
        return 130
    except Exception:
        _say("erro interno do utilitário de amostras")
        return 1


if __name__ == "__main__":
    sys.exit(main())

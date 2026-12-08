"""Coletor do OpenCode Go pela API HTTPS com token bearer (SPEC-8).

A chave vem da variável `METREO_OPENCODE_GO_API_KEY` ou do cofre de segredos e só existe
na memória, no cabeçalho da requisição e no stdin do `secret-tool store`. Nenhuma mensagem,
motivo de falha ou achado de drift é montado com texto da fonte.

Rotas candidatas, sem implementação: `https://opencode.ai/zen/go/v1/usage` e
`https://opencode.ai/console/api/go/status`. As duas usam credenciais do próprio OpenCode
(`credential.json` e `auth.json`, MET-P02 §§3.2 e 3.3), que o METREO não lê (PRD, fora de
escopo). Uma rota nova entra em `ROUTES` com a conversão dela, num ponto só.
"""

import http.client
import json
import ssl
import time
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from urllib.error import HTTPError, URLError

from metreo import __version__
from metreo.core.drift import DriftFinding, Field, Obj, Scalar, check_shape
from metreo.core.merge import CollectionResult
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    SnapshotContractError,
    Source,
    WindowKind,
)

from . import secret_store

ENV_VAR = "METREO_OPENCODE_GO_API_KEY"
ATTRIBUTES = ("application", "metreo", "provider", "opencode-go")
LABEL = "METREO — OpenCode Go"
MAX_KEY_LENGTH = 4096
MAX_BODY_BYTES = 1_048_576
SOCKET_TIMEOUT = 10.0
TOTAL_TIMEOUT = 30.0
_CHUNK = 65_536


# --- Chave -------------------------------------------------------------------------------


def valid_key(value: object) -> bool:
    """De 1 a 4.096 caracteres ASCII visíveis: nada que injete um cabeçalho HTTP."""
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_KEY_LENGTH
        and all("\x21" <= char <= "\x7e" for char in value)
    )


class KeySource(StrEnum):
    VARIABLE = "variable"
    STORE = "store"


class KeyProblem(StrEnum):
    INVALID = "invalid"
    MISSING = "missing"
    STORE_UNAVAILABLE = "store_unavailable"


@dataclass(frozen=True)
class KeyResolution:
    """Resultado da resolução; o `repr` nunca mostra a chave."""

    key: str | None = field(repr=False)
    source: KeySource
    problem: KeyProblem | None


def resolve_key(
    environ: Mapping[str, str],
    *,
    lookup: Callable[..., str | None] = secret_store.lookup,
) -> KeyResolution:
    """Variável definida e não vazia decide sozinha; sem ela, o cofre."""
    value = environ.get(ENV_VAR, "")
    if value:
        if valid_key(value):
            return KeyResolution(value, KeySource.VARIABLE, None)
        return KeyResolution(None, KeySource.VARIABLE, KeyProblem.INVALID)
    try:
        found = lookup(ATTRIBUTES, environ=environ)
    except secret_store.SecretStoreUnavailable:
        return KeyResolution(None, KeySource.STORE, KeyProblem.STORE_UNAVAILABLE)
    except secret_store.SecretTooLarge:
        return KeyResolution(None, KeySource.STORE, KeyProblem.INVALID)
    if found is None:
        return KeyResolution(None, KeySource.STORE, KeyProblem.MISSING)
    if not valid_key(found):
        return KeyResolution(None, KeySource.STORE, KeyProblem.INVALID)
    return KeyResolution(found, KeySource.STORE, None)


# --- Formato esperado e conversão -------------------------------------------------------

_WINDOW = Obj(
    {
        "percent": Field(Scalar("number")),
        "resetsAt": Field(Scalar("string", nullable=True), required=False),
        # Não usado: trocado por `null` antes da verificação, então o tipo não importa.
        "status": Field(Scalar("string", nullable=True), required=False),
    },
    nullable=True,
)


@dataclass(frozen=True)
class _Window:
    name: str
    kind: WindowKind
    duration: int | None


_WINDOWS = {
    "rolling": _Window("5h", WindowKind.ROLLING, 18_000),
    "weekly": _Window("7d", WindowKind.FIXED, 604_800),
    "monthly": _Window("monthly", WindowKind.FIXED, None),
}
SHAPE = Obj({"usage": Field(Obj({name: Field(_WINDOW, required=False) for name in _WINDOWS}))})
_UNUSED_WINDOW = ("status",)
_OMIT = object()


def failure_result(
    reason: FailureReason, *, attempted_at: datetime, generation: int
) -> CollectionResult:
    """Resultado `failed`, sem séries."""
    return CollectionResult(
        harness=Harness.OPENCODE_GO,
        status=CollectorStatus.FAILED,
        attempted_at=attempted_at,
        generation=generation,
        failure_reason=reason,
    )


def build_result(
    body: object, *, attempted_at: datetime, observed_at: datetime, generation: int
) -> CollectionResult:
    """Aplica schema drift e mapeamento sobre o corpo da resposta 200."""

    def failed(reason: FailureReason, findings: tuple[DriftFinding, ...] = ()) -> CollectionResult:
        return CollectionResult(
            harness=Harness.OPENCODE_GO,
            status=CollectorStatus.FAILED,
            attempted_at=attempted_at,
            generation=generation,
            failure_reason=reason,
            drift_findings=findings,
        )

    findings = check_shape(_blank_unused(body), SHAPE)
    if any(finding.category.is_breaking for finding in findings):
        return failed(FailureReason.SCHEMA_DRIFT, findings)
    assert isinstance(body, Mapping)  # sem quebra, a raiz e `usage` são objetos

    usage = body["usage"]
    present = [(name, usage[name]) for name in _WINDOWS if usage.get(name) is not None]
    if not present:
        return CollectionResult(
            harness=Harness.OPENCODE_GO,
            status=CollectorStatus.WAITING,
            attempted_at=attempted_at,
            generation=generation,
        )

    metrics = tuple(
        metric
        for name, source in present
        if (metric := _metric(_WINDOWS[name], source, observed_at)) is not None
    )
    if not metrics or not any(metric.has_value for metric in metrics):
        return failed(FailureReason.INVALID_RESPONSE)
    return CollectionResult(
        harness=Harness.OPENCODE_GO,
        status=CollectorStatus.OK,
        attempted_at=attempted_at,
        generation=generation,
        metrics=metrics,
        complete_listing=False,
        drift_findings=findings,
    )


def _blank_unused(body: object) -> object:
    """Cópia rasa com o `status` de cada janela trocado por `null`."""
    if not isinstance(body, Mapping) or not isinstance(body.get("usage"), Mapping):
        return body
    usage = {
        name: (
            {key: None if key in _UNUSED_WINDOW else value for key, value in window.items()}
            if isinstance(window, Mapping)
            else window
        )
        for name, window in body["usage"].items()
    }
    return {**body, "usage": usage}


def _resets_at(value: str | None) -> object:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return _OMIT
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return _OMIT
    try:
        return parsed.astimezone(UTC)
    except OverflowError, ValueError:
        return _OMIT


def _metric(window: _Window, source: Mapping, observed_at: datetime) -> QuotaMetric | None:
    resets_at = _resets_at(source.get("resetsAt"))
    if resets_at is _OMIT:
        return None
    used = source["percent"]
    remaining = 100 - used if 0 <= used <= 100 else None
    try:
        identity = QuotaIdentity(
            harness=Harness.OPENCODE_GO,
            account=None,
            limit_group="default",
            window=window.name,
            window_kind=window.kind,
            window_duration=window.duration,
            resets_at=resets_at,
        )
    except SnapshotContractError:
        return None
    has_value = remaining is not None
    return QuotaMetric(
        identity=identity,
        remaining_percent=remaining,
        availability=Availability.AVAILABLE if has_value else Availability.UNAVAILABLE,
        precision=Precision.NATIVE,
        completeness=Completeness.COMPLETE,
        source=Source.OPENCODE_GO_API,
        blocking=Blocking.UNKNOWN,
        observed_at=observed_at if has_value else None,
    )


# --- Consulta HTTP -----------------------------------------------------------------------


@dataclass(frozen=True)
class Route:
    """Uma rota da API: URL, modo de autenticação e conversão da resposta."""

    name: str
    url: str
    auth: str
    convert: Callable[..., CollectionResult]


ROUTES: tuple[Route, ...] = (
    Route(
        name="inference-go-v1-usage",
        url="https://opencode.ai/inference/go/v1/usage",
        auth="bearer",
        convert=build_result,
    ),
)


@dataclass(frozen=True)
class UsageRead:
    body: dict
    received_at: datetime


class OpenCodeGoFailure(Exception):
    """Falha da consulta, com motivo fixo do METREO e nenhum texto da fonte."""

    def __init__(self, reason: FailureReason, rejected: bool = False) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.rejected = rejected


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Nunca segue um 3xx: devolver `None` faz o `urllib` levantar o `HTTPError` dele."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _utcnow() -> datetime:
    return datetime.now(UTC)


def fetch_usage(
    key: str,
    route: Route,
    *,
    socket_timeout: float = SOCKET_TIMEOUT,
    total_timeout: float = TOTAL_TIMEOUT,
    monotonic: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = _utcnow,
) -> UsageRead:
    """Faz o `GET` da rota e devolve o corpo como JSON e o instante da resposta."""
    if route.auth != "bearer":
        raise OpenCodeGoFailure(FailureReason.INTERNAL_ERROR)
    start = monotonic()
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    request = urllib.request.Request(
        route.url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": f"metreo/{__version__}"},
    )
    # Fora de `request.headers`: o `urllib` não o copia num redirecionamento.
    request.add_unredirected_header("Authorization", f"Bearer {key}")

    failure: FailureReason | None = None
    rejected = False
    try:
        response = opener.open(request, timeout=socket_timeout)
    except HTTPError as error:
        rejected = error.code in (401, 403)
        failure = FailureReason.AUTH_ERROR if rejected else FailureReason.HTTP_ERROR
        error.close()
    except TimeoutError:
        failure = FailureReason.TIMEOUT
    except URLError as error:
        timed_out = isinstance(error.reason, TimeoutError)
        failure = FailureReason.TIMEOUT if timed_out else FailureReason.NETWORK_ERROR
    except http.client.HTTPException, OSError, ValueError:
        failure = FailureReason.NETWORK_ERROR
    # Fora dos `except`: nenhuma exceção da biblioteca segue encadeada à falha.
    if failure is not None:
        raise OpenCodeGoFailure(failure, rejected)

    received_at = now()
    with response:
        if response.status != 200:
            raise OpenCodeGoFailure(FailureReason.HTTP_ERROR)
        data = _read_body(response, start, total_timeout, monotonic)
    return UsageRead(_parse(data), received_at)


def _read_body(
    response: http.client.HTTPResponse,
    start: float,
    total_timeout: float,
    monotonic: Callable[[], float],
) -> bytes:
    chunks: list[bytes] = []
    size = 0
    failure: FailureReason | None = None
    while failure is None:
        if monotonic() - start >= total_timeout:
            failure = FailureReason.TIMEOUT
            break
        try:
            chunk = response.read1(_CHUNK)
        except TimeoutError:
            failure = FailureReason.TIMEOUT
            break
        except http.client.HTTPException, OSError, ValueError:
            failure = FailureReason.NETWORK_ERROR
            break
        if not chunk:
            return b"".join(chunks)
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            failure = FailureReason.INVALID_RESPONSE
            break
        chunks.append(chunk)
    raise OpenCodeGoFailure(failure)


def _parse(data: bytes) -> dict:
    body: object = None
    try:
        body = json.loads(data.decode("utf-8"))
    except ValueError, RecursionError:
        pass
    if not isinstance(body, dict):
        raise OpenCodeGoFailure(FailureReason.INVALID_RESPONSE)
    return body

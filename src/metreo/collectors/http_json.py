"""`GET` de um documento JSON com os limites de rede do METREO.

Sem redirecionamento, com corpo limitado, prazo por operação e prazo total conferido entre
blocos. Nenhuma falha carrega texto da fonte nem exceção da biblioteca.
"""

import http.client
import json
import ssl
import time
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError

from metreo import __version__
from metreo.core.snapshot import FailureReason

MAX_BODY_BYTES = 1_048_576
_CHUNK = 65_536


class HttpJsonFailure(Exception):
    """Falha da consulta, com motivo fixo do METREO e o status HTTP de erro, se houve."""

    def __init__(self, reason: FailureReason, status: int | None = None) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Nunca segue um 3xx: devolver `None` faz o `urllib` levantar o `HTTPError` dele."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def utcnow() -> datetime:
    return datetime.now(UTC)


def get_json(
    url: str,
    *,
    socket_timeout: float,
    total_timeout: float,
    bearer: str | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = utcnow,
) -> tuple[dict, datetime]:
    """Devolve o objeto JSON da resposta 200 e o instante em que ela chegou."""
    start = monotonic()
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    request = urllib.request.Request(
        url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": f"metreo/{__version__}"},
    )
    if bearer is not None:
        # Fora de `request.headers`: o `urllib` não o copia num redirecionamento.
        request.add_unredirected_header("Authorization", f"Bearer {bearer}")

    failure: FailureReason | None = None
    status: int | None = None
    try:
        response = opener.open(request, timeout=socket_timeout)
    except HTTPError as error:
        failure, status = FailureReason.HTTP_ERROR, error.code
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
        raise HttpJsonFailure(failure, status)

    received_at = now()
    with response:
        if response.status != 200:
            raise HttpJsonFailure(FailureReason.HTTP_ERROR)
        data = _read_body(response, start, total_timeout, monotonic)
    return _parse(data), received_at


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
    raise HttpJsonFailure(failure)


def _parse(data: bytes) -> dict:
    body: object = None
    try:
        body = json.loads(data.decode("utf-8"))
    except ValueError, RecursionError:
        pass
    if not isinstance(body, dict):
        raise HttpJsonFailure(FailureReason.INVALID_RESPONSE)
    return body

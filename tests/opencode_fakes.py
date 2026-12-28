"""Falsos do OpenCode Go (SPEC-8): `secret-tool` em `tmp_path` e servidor HTTP local.

Nenhum teste usa o cofre real nem acessa `opencode.ai` (CA23).
"""

import http.server
import json
import socket
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from metreo.collectors.opencode_go import Route, build_result

SENTINEL = "sk-sentinela-9f8e7d6c5b4a3210"

SAMPLE = {
    "usage": {
        "rolling": {"status": "ok", "percent": 96, "resetsAt": "2026-12-04T20:00:01.000Z"},
        "weekly": {"status": "ok", "percent": 95, "resetsAt": "2026-12-07T00:00:00.000Z"},
        "monthly": {"status": "ok", "percent": 66, "resetsAt": "2026-12-17T18:13:31.000Z"},
    }
}

# O ambiente lido de `/proc/self/environ` é o do `exec`, antes de o Python mexer nele
# (ex.: a coerção de locale da PEP 538).
_SECRET_TOOL = """#!{python} -I
import json, os, sys, time
record = {{
    "argv": sys.argv[1:],
    "env": dict(
        item.split("=", 1)
        for item in open("/proc/self/environ", "rb").read().decode("utf-8", "replace").split("\\0")
        if "=" in item
    ),
    "pid": os.getpid(),
}}
with open({log!r}, "a") as log:
    log.write(json.dumps({{"start": record}}) + "\\n")
data = sys.stdin.buffer.read()
time.sleep({sleep!r})
with open({log!r}, "a") as log:
    log.write(json.dumps({{"stdin": data.decode("latin-1")}}) + "\\n")
sys.stderr.buffer.write({stderr!r})
sys.stderr.buffer.flush()
sys.stdout.buffer.write({stdout!r})
sys.stdout.buffer.flush()
sys.exit({code!r})
"""


class SecretTool:
    """`secret-tool` falso, gerado em `directory`, que grava argumentos, ambiente e stdin."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.path = directory / "secret-tool"
        self.log = directory / "secret-tool.log"

    def setup(
        self, *, stdout: bytes = b"", stderr: bytes = b"", code: int = 0, sleep: float = 0.0
    ) -> SecretTool:
        self.path.write_text(
            _SECRET_TOOL.format(
                python=sys.executable,
                log=str(self.log),
                stdout=stdout,
                stderr=stderr,
                code=code,
                sleep=sleep,
            ),
            encoding="utf-8",
        )
        self.path.chmod(0o755)
        return self

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)

    def entries(self, kind: str) -> list:
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [entry[kind] for entry in map(json.loads, lines) if kind in entry]

    def calls(self) -> list[dict]:
        return self.entries("start")

    def wait_started(self, count: int = 1, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            calls = self.calls()
            if len(calls) >= count:
                return calls[count - 1]
            time.sleep(0.01)
        raise AssertionError("o secret-tool falso não foi executado")


def process_gone(pid: int, timeout: float = 3.0) -> bool:
    """`/proc/<pid>/stat` ausente ou no estado `Z`, com espera curta."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except FileNotFoundError, ProcessLookupError:
            # O processo pode sumir antes da abertura (ENOENT) ou entre ela e a leitura (ESRCH).
            return True
        if stat.rsplit(")", 1)[1].split()[0] == "Z":
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


# --- Servidor HTTP -----------------------------------------------------------------------

type Responder = Callable[["Handler"], None]


class Handler(http.server.BaseHTTPRequestHandler):
    server: FakeServer

    def do_GET(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        self.server.requests.append(
            {
                "method": "GET",
                "path": self.path,
                "headers": {key.lower(): value for key, value in self.headers.items()},
                "body": self.rfile.read(length) if length else b"",
            }
        )
        self.server.responder(self)

    def log_message(self, format: str, *args: object) -> None:
        pass

    def send(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, body: object, status: int = 200) -> None:
        self.send(status, json.dumps(body).encode(), {"Content-Type": "application/json"})


class FakeServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, responder: Responder) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.responder = responder
        self.requests: list[dict] = []
        self.release = threading.Event()
        self.arrived = threading.Event()
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    def handle_error(self, request: object, client_address: object) -> None:
        # O cliente fecha sem ler o corpo de um erro; o traceback sujaria o stderr do teste.
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)

    def __enter__(self) -> FakeServer:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release.set()
        self.shutdown()
        self.server_close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/inference/go/v1/usage"

    @property
    def route(self) -> Route:
        return Route(name="teste", url=self.url, auth="bearer", convert=build_result)


def json_responder(body: object = SAMPLE, status: int = 200) -> Responder:
    return lambda handler: handler.send_json(body, status)


def hanging_responder(handler: Handler) -> None:
    """Recebe a requisição, avisa o teste e só responde quando ele liberar."""
    handler.server.arrived.set()
    handler.server.release.wait(30)


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def route_for(url: str) -> Route:
    return Route(name="teste", url=url, auth="bearer", convert=build_result)


PROXY_VARIABLES = (
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
)


def clear_proxies(monkeypatch) -> None:
    """Sem proxy do ambiente: os servidores falsos ficam em `127.0.0.1`."""
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)

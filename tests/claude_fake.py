"""`claude` falso para a consulta de uso (issue #86).

Um script Python com o cenário embutido: o ambiente filtrado não deixa passar variáveis de
controle. Ele registra num JSONL os argumentos, o ambiente, o diretório e o que recebe.
"""

import json
import sys
from pathlib import Path

RESET_5H = "2099-01-01T12:00:00+00:00"
RESET_7D = "2099-01-05T12:00:00.123456Z"

_SCRIPT = """#!{python} -I
import json, os, signal, sys, time
LOG = {log!r}

def record(kind, value):
    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"kind": kind, "value": value}}) + "\\n")

def send(message):
    sys.stdout.write(json.dumps(message) + "\\n")
    sys.stdout.flush()

def recv():
    line = sys.stdin.readline()
    if not line:
        return None
    message = json.loads(line)
    record("recv", message)
    return message

def answer(request, response):
    body = {{"subtype": "success", "request_id": request["request_id"], "response": response}}
    send({{"type": "control_response", "response": body}})

def wait_eof():
    while recv() is not None:
        pass

def handshake(usage):
    send({{"type": "system", "subtype": "ui_invalidate"}})
    answer(recv(), {{"commands": [], "account": {{"email": "SENTINELA-conta@example.com"}}}})
    answer(recv(), usage)

record("start", {{"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(),
                 "pid": os.getpid()}})
"""


def window(used: object = 25, resets: object = RESET_5H) -> dict:
    return {"utilization": used, "resets_at": resets}


def usage(five: object = None, seven: object = None, **extra) -> dict:
    limits = {"five_hour": five or window(), "seven_day": seven or window(10, RESET_7D)}
    return {"rate_limits_available": True, "rate_limits": limits, **extra}


def answering(response: dict) -> str:
    """Corpo que responde como o `claude` real e sai quando o stdin fecha."""
    return f"handshake({response!r})\nwait_eof()"


class FakeClaude:
    def __init__(self, directory: Path, body: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "claude"
        self.log = directory / "claude.log"
        self.write(body)

    def write(self, body: str) -> None:
        source = _SCRIPT.format(python=sys.executable, log=str(self.log))
        self.path.write_text(source + "\n" + body + "\n", encoding="utf-8")
        self.path.chmod(0o755)

    def records(self, kind: str) -> list:
        if not self.log.exists():
            return []
        entries = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        return [entry["value"] for entry in entries if entry["kind"] == kind]

    @property
    def runs(self) -> int:
        return len(self.records("start"))

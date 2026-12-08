"""App-server falso do Codex para os testes da SPEC-6.

O falso é um script Python gerado no diretório temporário, com o cenário embutido e o
interpretador do próprio teste no `#!`: o ambiente filtrado não deixa passar variáveis de
controle. Ele registra num arquivo JSONL o que recebe e o que o cenário pedir.
"""

import json
import os
import signal
import sys
import time
from pathlib import Path

SECRET = "sk9Q7secretTOKEN123"
ACCOUNT_ID = "user-AbC123SINTETICO"
RESET_5H = 1_765_200_000
RESET_7D = 1_765_700_000

INIT_RESULT = {"userAgent": "codex_cli_rs/0.0.0 (metreo; 0.1.0)", "platformFamily": "unix"}


def window(used: float = 25, minutes: int | None = 300, resets: int | None = RESET_5H) -> dict:
    return {"usedPercent": used, "windowDurationMins": minutes, "resetsAt": resets}


def limit(primary=None, secondary=None, limit_id: str | None = "codex", **extra) -> dict:
    return {
        "limitId": limit_id,
        "limitName": None,
        "primary": primary,
        "secondary": secondary,
        "credits": None,
        "planType": "plus",
        "rateLimitReachedType": None,
        **extra,
    }


def standard_limit(used_5h: float = 25, used_7d: float = 10) -> dict:
    return limit(window(used_5h, 300, RESET_5H), window(used_7d, 10080, RESET_7D))


def rate_result(**overrides) -> dict:
    base = standard_limit()
    result = {
        "rateLimits": base,
        "rateLimitsByLimitId": {"codex": base},
        "ordinaryUsageAllowed": True,
        "accountId": ACCOUNT_ID,
        "rateLimitResetCredits": None,
        "rateLimitUpsell": None,
    }
    result.update(overrides)
    return result


_PRELUDE = """
import json, os, signal, subprocess, sys, time
LOG = {log!r}

def record(kind, value):
    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"kind": kind, "value": value}}) + "\\n")

def raw(data):
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()

def send(message):
    raw(json.dumps(message).encode("utf-8") + b"\\n")

def recv():
    line = sys.stdin.buffer.readline()
    if not line:
        return None
    message = json.loads(line)
    record("recv", message)
    return message

def expect(request_id):
    while True:
        message = recv()
        if message is None:
            sys.exit(3)
        if message.get("id") == request_id and "method" in message:
            return message

def expect_method(name):
    while True:
        message = recv()
        if message is None:
            sys.exit(3)
        if message.get("method") == name:
            return message

def wait_eof():
    while recv() is not None:
        pass

def hang():
    while True:
        time.sleep(60)

def spawn_sleeper():
    child = subprocess.Popen(
        [sys.executable, "-I", "-c",
         "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(600)"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    record("child", child.pid)

def handshake(result, init={init!r}):
    expect(0)
    send({{"id": 0, "result": init}})
    expect_method("initialized")
    expect(1)
    send({{"id": 1, "result": result}})

record("pid", os.getpid())
"""


class Fake:
    def __init__(self, directory: Path, body: str, *, name: str = "codex") -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / name
        self.log = directory / f"{name}.log"
        source = f"#!{sys.executable} -I\n" + _PRELUDE.format(log=str(self.log), init=INIT_RESULT)
        self.path.write_text(source + "\n" + body + "\n", encoding="utf-8")
        self.path.chmod(0o755)

    def records(self, kind: str | None = None) -> list:
        if not self.log.exists():
            return []
        entries = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        return [e["value"] for e in entries if kind is None or e["kind"] == kind]

    def received(self) -> list[dict]:
        return self.records("recv")

    def pids(self) -> list[int]:
        return self.records("pid") + self.records("child")


def standard(result: dict | None = None) -> str:
    """Corpo que responde como o app-server real e sai quando o stdin fecha."""
    return f"handshake({result if result is not None else rate_result()!r})\nwait_eof()"


def alive(pid: int) -> bool:
    """Verdadeiro se `/proc/<pid>/stat` existe e o processo não está no estado `Z`."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError, ProcessLookupError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def wait_gone(pids: list[int], seconds: float = 3.0) -> bool:
    """Espera curta até nenhum dos processos estar vivo."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not any(alive(pid) for pid in pids):
            return True
        time.sleep(0.02)
    return not any(alive(pid) for pid in pids)


def kill_all(pids: list[int]) -> None:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

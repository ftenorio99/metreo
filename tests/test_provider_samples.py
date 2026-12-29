"""Sanitização, `check`, `capture` e o opt-in da suíte live (issue #72).

Só falsos: executáveis em `tmp_path` e servidores em `127.0.0.1`. Nenhum teste alcança os
provedores, o `codex`, o `agy` ou o cofre da máquina.
"""

import copy
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest

import provider_samples
from codex_fake import Fake, rate_result, standard
from metreo.collectors import codex_app_server, opencode_go, provider_status
from opencode_fakes import FakeServer, SecretTool, clear_proxies, closed_port, json_responder
from provider_fakes import StatusServer

ROOT = Path(__file__).resolve().parents[1]
SENTINEL = "sentinela-7f3a9c"
KEY = "sk-chave-4b8e1d20"
CONSULTABLE = provider_samples.CONSULTABLE_SOURCES


# Corpos já sanitizados, fixos aqui: os testes contam com esta forma exata, e a de
# `tests/fixtures/` muda quando uma captura real substitui a fixture sintética.
BODIES = {
    "claude_code": [
        {
            "session_id": "sessao-sintetica",
            "cost": {"total_api_duration_ms": 1000},
            "rate_limits": {
                "five_hour": {"used_percentage": 37, "resets_at": 1796133600},
                "seven_day": {"used_percentage": 12.5, "resets_at": 1796385600},
            },
        }
    ],
    "codex_cli": [
        {
            "rateLimits": {
                "limitId": "codex",
                "primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": 1796133600},
                "secondary": {
                    "usedPercent": 10,
                    "windowDurationMins": 10080,
                    "resetsAt": 1796385600,
                },
            },
            "rateLimitsByLimitId": {
                "codex": {
                    "limitId": "codex",
                    "primary": {
                        "usedPercent": 25,
                        "windowDurationMins": 300,
                        "resetsAt": 1796133600,
                    },
                    "secondary": {
                        "usedPercent": 10,
                        "windowDurationMins": 10080,
                        "resetsAt": 1796385600,
                    },
                }
            },
            "ordinaryUsageAllowed": True,
            "accountId": "conta-sintetica",
        }
    ],
    "antigravity": [
        {
            "status": "SUCCESS",
            "command": {
                "data": {
                    "groups": [
                        {
                            "name": "Grupo 1",
                            "buckets": [
                                {
                                    "id": "gemini-1",
                                    "window": "weekly",
                                    "remaining_fraction": 0.8,
                                    "reset_time": "2026-12-04T12:00:00.000Z",
                                },
                                {
                                    "id": "gemini-2",
                                    "window": "5h",
                                    "remaining_fraction": 0.45,
                                    "reset_time": "2026-12-01T14:00:00.000Z",
                                },
                            ],
                        },
                        {
                            "name": "Grupo 2",
                            "buckets": [
                                {
                                    "id": "3p-1",
                                    "window": "weekly",
                                    "remaining_fraction": 0.8,
                                    "reset_time": "2026-12-04T12:00:00.000Z",
                                },
                                {
                                    "id": "3p-2",
                                    "window": "5h",
                                    "remaining_fraction": 0.45,
                                    "reset_time": "2026-12-01T14:00:00.000Z",
                                },
                            ],
                        },
                    ]
                }
            },
        }
    ],
    "opencode_go": [
        {
            "usage": {
                "rolling": {"percent": 40, "resetsAt": "2026-12-01T14:00:00.000Z"},
                "weekly": {"percent": 25, "resetsAt": "2026-12-04T12:00:00.000Z"},
                "monthly": {"percent": 10, "resetsAt": "2026-12-21T12:00:00.000Z"},
            }
        }
    ],
    "status_anthropic": [
        {
            "components": [
                {"id": "yyzkbfz2thpt", "status": "operational"},
                {"id": "k8w3r06qmzrp", "status": "operational"},
            ]
        },
        {
            "incidents": [
                {
                    "id": "incidente-1",
                    "name": "Incidente 1",
                    "status": "resolved",
                    "impact": "minor",
                    "created_at": "2026-12-01T07:00:00.000Z",
                    "updated_at": "2026-12-01T08:00:00.000Z",
                    "started_at": "2026-12-01T07:00:00.000Z",
                    "resolved_at": "2026-12-01T08:00:00.000Z",
                    "components": [{"id": "yyzkbfz2thpt"}, {"id": "outro-componente"}],
                }
            ]
        },
    ],
    "status_openai": [
        {
            "components": [
                {"id": "01KMKFAMWKNQ84Z1766MV08ZDE", "status": "operational"},
                {"id": "01KMP3KP5MGE23B80K1EK4S8PV", "status": "operational"},
            ]
        },
        {
            "incidents": [
                {
                    "id": "incidente-1",
                    "name": "Incidente 1",
                    "status": "resolved",
                    "impact": "minor",
                    "created_at": "2026-12-01T07:00:00.000Z",
                    "updated_at": "2026-12-01T08:00:00.000Z",
                    "started_at": "2026-12-01T07:00:00.000Z",
                    "resolved_at": "2026-12-01T08:00:00.000Z",
                    "components": [
                        {"id": "01KMKFAMWKNQ84Z1766MV08ZDE"},
                        {"id": "outro-componente"},
                    ],
                }
            ]
        },
    ],
    "status_opencode": [
        {
            "updatedAt": 1796126400000,
            "stale": False,
            "components": [
                {"service": "go", "status": "operational"},
                {"service": "inference", "status": "operational"},
            ],
            "incidents": [
                {
                    "id": "incidente-1",
                    "service": "go",
                    "status": "degraded",
                    "startedAt": 1796108400000,
                    "resolvedAt": 1796112000000,
                }
            ],
        }
    ],
}


def _bodies(name: str) -> list:
    return copy.deepcopy(BODIES[name])


def _agy_body(**changes) -> dict:
    (body,) = _bodies("antigravity")
    return {**body, **changes}


def _usage(**changes) -> dict:
    (body,) = _bodies("opencode_go")
    return {**body, **changes}


@dataclass
class Fakes:
    root: Path
    bin: Path
    temporary: Path
    state: Path
    usage: FakeServer
    status: StatusServer
    vault: SecretTool

    def codex(self, result: object = None, body: str | None = None) -> Fake:
        probe = "record('cwd', os.getcwd())\nrecord('entries', os.listdir())\n"
        result = rate_result() if result is None else result
        return Fake(self.bin, probe + (body if body is not None else standard(result)))

    def agy(self, output: str | None = None, code: int = 0) -> Path:
        path = self.bin / "agy"
        output = json.dumps(_agy_body()) if output is None else output
        log = str(self.root / "agy.log")
        entries = str(self.root / "agy-entries.log")
        path.write_text(
            f"#!{sys.executable} -I\n"
            "import os, sys\n"
            f"open({log!r}, 'a').write(os.getcwd() + '\\n')\n"
            f"open({entries!r}, 'a').write(repr(os.listdir()) + '\\n')\n"
            f"sys.stdout.write({output!r})\n"
            f"sys.stderr.write({SENTINEL!r})\n"
            f"sys.exit({code})\n"
        )
        path.chmod(0o755)
        return path

    def agy_runs(self) -> list[str]:
        log = self.root / "agy.log"
        return log.read_text().splitlines() if log.exists() else []


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    temporary = tmp_path / "tmp"
    for directory in (bindir, temporary, tmp_path / "home"):
        directory.mkdir()
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("TMPDIR", str(temporary))
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    monkeypatch.delenv(opencode_go.ENV_VAR, raising=False)
    clear_proxies(monkeypatch)
    vault = SecretTool(bindir).setup(stdout=f"{KEY}\n".encode())
    with FakeServer(json_responder(_usage())) as usage, StatusServer() as status:
        status.bodies.update(
            {
                "/anthropic/0": _bodies("status_anthropic")[0],
                "/anthropic/1": _bodies("status_anthropic")[1],
                "/openai/0": _bodies("status_openai")[0],
                "/openai/1": _bodies("status_openai")[1],
                "/opencode/0": _bodies("status_opencode")[0],
            }
        )
        monkeypatch.setattr(opencode_go, "ROUTES", (usage.route,))
        for provider, source in status.sources.items():
            monkeypatch.setitem(provider_status.SOURCES, provider, source)
        yield Fakes(tmp_path, bindir, temporary, tmp_path / "xdg" / "metreo", usage, status, vault)


def _all_ok(fakes: Fakes) -> Fake:
    fakes.agy()
    return fakes.codex()


def _run(capsys, *argv: str) -> tuple[int, str, str]:
    capsys.readouterr()
    code = provider_samples.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


class _Stdin:
    def __init__(self, data: bytes, tty: bool = False) -> None:
        self.buffer = io.BytesIO(data)
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty


def _statusline() -> dict:
    (body,) = _bodies("claude_code")
    later = int(datetime.now().timestamp()) + 3600
    for window in body["rate_limits"].values():
        window["resets_at"] = later
    return {**body, "session_id": SENTINEL, "cwd": f"/home/{SENTINEL}"}


# --- Sanitização -------------------------------------------------------------------------


def _with_unknown_fields(value: object) -> object:
    if isinstance(value, dict):
        extra = {f"extra_{SENTINEL}": {"campo": SENTINEL}}
        return {key: _with_unknown_fields(child) for key, child in value.items()} | extra
    if isinstance(value, list):
        return [_with_unknown_fields(item) for item in value]
    return value


def _dirty(name: str) -> list:
    """A fixture com a sentinela em tudo que identifica alguém."""
    bodies = _bodies(name)
    first, last = bodies[0], bodies[-1]
    if name == "claude_code":
        first.update(session_id=SENTINEL, cwd=f"/home/{SENTINEL}", model=SENTINEL)
        first["cost"]["total_api_duration_ms"] = 987654
    elif name == "codex_cli":
        first["accountId"] = SENTINEL
        first["rateLimits"]["limitName"] = SENTINEL
        extra = copy.deepcopy(first["rateLimits"]) | {"limitId": SENTINEL}
        first["rateLimitsByLimitId"][SENTINEL] = extra
    elif name == "antigravity":
        for number, group in enumerate(first["command"]["data"]["groups"]):
            group["name"] = f"{SENTINEL} {number}"
            group["description"] = SENTINEL
            for bucket in group["buckets"]:
                bucket["id"] = f"{bucket['id'].split('-')[0]}-{SENTINEL}-{bucket['window']}"
    elif name.startswith("status_"):
        for number, incident in enumerate(last["incidents"]):
            incident.update(id=f"{SENTINEL}-{number}", description=SENTINEL)
            if "name" in incident:
                incident["name"] = f"{SENTINEL} {number}"
        if name == "status_opencode":
            first["components"].append({"service": SENTINEL, "status": "operational"})
        else:
            first["components"].append({"id": SENTINEL, "status": "operational"})
            last["incidents"][0]["components"][1]["id"] = SENTINEL
    return [_with_unknown_fields(body) for body in bodies]


@pytest.mark.parametrize("name", provider_samples.ALL_SOURCES)
def test_sanitize_keeps_only_allowed_fields_and_values(name):
    dirty = _dirty(name)
    assert SENTINEL in json.dumps(dirty)

    clean = provider_samples.sanitize(name, dirty)

    assert SENTINEL not in json.dumps(clean)
    expected = _bodies(name)
    if name == "codex_cli":
        limit = expected[0]["rateLimits"] | {"limitId": "limite-1"}
        expected[0]["rateLimitsByLimitId"]["limite-1"] = limit
        # No mapa, uma chave desconhecida é mais um limite: fica só o substituto, sem campos.
        expected[0]["rateLimitsByLimitId"]["limite-2"] = {}
    assert clean == expected
    assert provider_samples.sanitize(name, clean) == clean


@pytest.mark.parametrize("name", ["status_anthropic", "status_opencode"])
def test_sanitize_keeps_three_incidents(name):
    bodies = _bodies(name)
    (incident,) = bodies[-1]["incidents"]
    bodies[-1]["incidents"] = [incident | {"id": f"id-{number}"} for number in range(5)]

    clean = provider_samples.sanitize(name, bodies)

    ids = [item["id"] for item in clean[-1]["incidents"]]
    assert ids == ["incidente-1", "incidente-2", "incidente-3"]


# --- check -------------------------------------------------------------------------------


def test_check_queries_each_source_once(fakes, capsys):
    codex = _all_ok(fakes)

    code, out, err = _run(capsys, "check")

    assert (code, err) == (0, "")
    assert out.splitlines() == [f"{name}: ok" for name in CONSULTABLE]
    assert len(codex.records("pid")) == 1
    assert len(fakes.agy_runs()) == 1
    assert len(fakes.usage.requests) == 1
    assert fakes.status.paths() == sorted(fakes.status.bodies)


def test_check_reports_drift_and_keeps_going(fakes, capsys):
    broken = rate_result(novidade=SENTINEL)
    broken["rateLimits"]["primary"]["usedPercent"] = SENTINEL
    fakes.codex(broken)
    fakes.agy(json.dumps(_agy_body(novo=SENTINEL)))
    fakes.status.bodies["/opencode/0"]["stale"] = SENTINEL
    fakes.status.bodies["/anthropic/0"]["novo"] = SENTINEL

    code, out, _ = _run(capsys, "check")

    lines = out.splitlines()
    assert code == 1
    assert "codex_cli: falhou (schema_drift)" in lines
    assert (
        "codex_cli: drift em rateLimits.primary.usedPercent: wrong_type, "
        "esperado number, encontrado string, contagem 1" in lines
    )
    assert "antigravity: ok" in lines
    unknown = "unknown_fields, esperado -, encontrado -, contagem 1"
    assert f"antigravity: drift em (raiz): {unknown}" in lines
    assert "status_opencode: falhou (schema_drift)" in lines
    assert "status_anthropic: ok" in lines
    assert not [line for line in lines if line.startswith("status_") and "drift em" in line]
    assert SENTINEL not in out


def test_unknown_fields_alone_is_not_a_failure(fakes, capsys):
    fakes.codex(rate_result(novidade=1))

    code, out, _ = _run(capsys, "check", "codex_cli")

    assert code == 0
    assert out.splitlines()[0] == "codex_cli: ok"
    assert "unknown_fields" in out


def test_response_without_windows_is_no_reading(fakes, capsys):
    fakes.codex({"rateLimits": {}})

    code, out, _ = _run(capsys, "check", "codex_cli")

    assert (code, out) == (0, "codex_cli: sem leitura\n")


def test_absent_fails_only_when_the_source_is_named(fakes, capsys):
    fakes.vault.setup()  # código 0 sem saída: nenhuma chave

    code, out, _ = _run(capsys, "check")

    assert code == 0
    for name in ("codex_cli", "antigravity", "opencode_go"):
        assert f"{name}: ausente" in out.splitlines()
        assert _run(capsys, "check", name)[:2] == (1, f"{name}: ausente\n")


@pytest.mark.parametrize(
    "vault", [{"stdout": b"chave com espaco\n"}, {"stderr": b"sem cofre", "code": 1}]
)
def test_invalid_key_or_unavailable_vault_is_auth_error(fakes, capsys, vault):
    fakes.vault.setup(**vault)

    code, out, _ = _run(capsys, "check", "opencode_go")

    assert (code, out) == (1, "opencode_go: falhou (auth_error)\n")
    assert fakes.usage.requests == []


@pytest.mark.parametrize(
    "argv",
    [
        ("check", "claude_code"),
        ("check", "outra"),
        ("capture", "outra"),
    ],
)
def test_unknown_source_queries_nothing(fakes, capsys, argv):
    codex = _all_ok(fakes)

    code, out, _ = _run(capsys, *argv)

    assert (code, out) == (2, "")
    assert codex.records("pid") == [] and fakes.agy_runs() == []
    assert fakes.vault.calls() == []
    assert fakes.usage.requests == [] and fakes.status.requests == []


# --- capture -----------------------------------------------------------------------------


@pytest.fixture
def destination(tmp_path, monkeypatch) -> Path:
    directory = tmp_path / "repo" / "tests" / "fixtures"
    directory.mkdir(parents=True)
    monkeypatch.setattr(provider_samples, "FIXTURES", directory)
    return directory


def _files(root: Path) -> dict:
    return {
        path.relative_to(root): (path.read_bytes() if path.is_file() else None)
        for path in root.rglob("*")
    }


@pytest.mark.parametrize("name", provider_samples.ALL_SOURCES)
def test_capture_prints_only_the_sanitized_fixture(fakes, destination, monkeypatch, capsys, name):
    _all_ok(fakes)
    monkeypatch.setattr(sys, "stdin", _Stdin(json.dumps(_statusline()).encode()))

    code, out, err = _run(capsys, "capture", name)

    assert (code, err) == (0, "")
    fixture = json.loads(out)
    assert set(fixture) == {"origin", "received_at", "bodies"}
    assert fixture["origin"] == "captured"
    assert datetime.fromisoformat(fixture["received_at"]).utcoffset() is not None
    assert provider_samples.sanitize(name, fixture["bodies"]) == fixture["bodies"]
    assert SENTINEL not in out and KEY not in out
    assert list(destination.iterdir()) == []


def test_capture_write_replaces_the_fixture(fakes, destination, capsys):
    fakes.codex()
    path = destination / "codex_cli.json"
    path.write_text("antiga")
    path.chmod(0o600)
    before = path.stat().st_ino

    code, out, err = _run(capsys, "capture", "codex_cli", "--write")

    assert (code, out, err) == (0, "tests/fixtures/codex_cli.json\n", "")
    assert json.loads(path.read_text())["origin"] == "captured"
    assert path.read_text().endswith("}\n")
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert path.stat().st_ino != before  # troca atômica, não regravação no lugar
    assert list(destination.iterdir()) == [path]


def test_capture_keeps_unknown_fields_out(fakes, destination, capsys):
    fakes.codex(rate_result(novidade=SENTINEL))

    code, out, err = _run(capsys, "capture", "codex_cli")

    assert code == 0
    assert "novidade" not in out and SENTINEL not in out + err
    assert err.startswith("codex_cli: drift em (raiz): unknown_fields, ")


def test_capture_claude_code_from_a_terminal_explains_usage(destination, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", _Stdin(b"", tty=True))

    code, out, err = _run(capsys, "capture", "claude_code")

    assert (code, out) == (2, "")
    assert "entrada padrão" in err
    assert "statusLine.command" in err and "<" not in err  # sem corpo bruto em arquivo


def _colliding_limits() -> dict:
    """A sanitização daria nome válido a um limite que o coletor omite: uma série a mais."""
    result = rate_result()
    result["rateLimitsByLimitId"]["grupo inválido!"] = result["rateLimits"]
    return result


@pytest.mark.parametrize(
    ("source", "setup", "stdin", "reason"),
    [
        ("codex_cli", lambda f: None, b"", "codex_cli: ausente"),
        ("codex_cli", lambda f: f.codex({"rateLimits": {}}), b"", "codex_cli: sem leitura"),
        ("codex_cli", lambda f: f.codex({"rateLimits": 1}), b"", "schema_drift"),
        ("codex_cli", lambda f: f.codex(_colliding_limits()), b"", "não reproduz a leitura"),
        ("claude_code", lambda f: None, b"", "entrada vazia"),
        ("claude_code", lambda f: None, b"nao-e-json " + SENTINEL.encode(), "invalid_response"),
        ("claude_code", lambda f: None, b"{" + b" " * 1_048_576 + b"}", "acima de 1 MiB"),
        (
            "claude_code",
            lambda f: None,
            b'{"session_id": "s", "cost": {}, "rate_limits": 1}',
            "schema_drift",
        ),
    ],
)
def test_capture_without_a_usable_reading(
    fakes, destination, monkeypatch, capsys, source, setup, stdin, reason
):
    setup(fakes)
    monkeypatch.setattr(sys, "stdin", _Stdin(stdin))
    (destination / f"{source}.json").write_text("intacta")

    code, out, err = _run(capsys, "capture", source, "--write")

    assert (code, out) == (1, "")
    assert reason in err
    assert SENTINEL not in err
    assert _files(destination) == {Path(f"{source}.json"): b"intacta"}


# --- Privacidade e estado ----------------------------------------------------------------


def _fail_drift(fakes: Fakes, monkeypatch) -> None:
    fakes.codex({"rateLimits": SENTINEL})
    fakes.agy(json.dumps({"status": [SENTINEL]}))
    fakes.usage.responder = json_responder({"usage": SENTINEL})
    for path in fakes.status.bodies:
        fakes.status.bodies[path] = {"components": SENTINEL, "incidents": SENTINEL}


def _fail_json(fakes: Fakes, monkeypatch) -> None:
    broken = f"{{{SENTINEL}"
    fakes.codex(body=f"expect(0)\nraw({(broken + chr(10)).encode()!r})\nsys.exit(0)")
    fakes.agy(broken)
    fakes.usage.responder = lambda handler: handler.send(200, broken.encode())
    fakes.status.responder = lambda handler: handler.send(200, broken.encode())


def _fail_http(status: int):
    def setup(fakes: Fakes, monkeypatch) -> None:
        body = SENTINEL.encode()
        fakes.usage.responder = lambda handler: handler.send(status, body)
        fakes.status.responder = lambda handler: handler.send(status, body)

    return setup


def _fail_process(fakes: Fakes, monkeypatch) -> None:
    fakes.codex(body=f"sys.stderr.write({SENTINEL!r})\nsys.exit(7)")
    fakes.agy(SENTINEL, code=7)
    dead = f"http://127.0.0.1:{closed_port()}/"
    monkeypatch.setattr(opencode_go, "ROUTES", (opencode_go.Route("t", dead, "bearer", None),))


def _fail_unexpected(fakes: Fakes, monkeypatch) -> None:
    fakes.codex()
    fakes.agy()

    def explode(*args, **kwargs):
        raise RuntimeError(f"{SENTINEL} {KEY}")

    monkeypatch.setattr(codex_app_server, "read_rate_limits", explode)
    monkeypatch.setattr(provider_samples.antigravity, "read_usage", explode)
    monkeypatch.setattr(provider_samples.http_json, "get_json", explode)


_HARNESSES = ("codex_cli", "antigravity", "opencode_go")
_HTTP = ("opencode_go", "status_anthropic", "status_openai", "status_opencode")
FAILURES = {
    "drift": (_fail_drift, CONSULTABLE, "schema_drift"),
    "json": (_fail_json, CONSULTABLE, None),
    "http_401": (_fail_http(401), _HTTP, None),
    "http_429": (_fail_http(429), _HTTP, "http_error"),
    "http_500": (_fail_http(500), _HTTP, "http_error"),
    "processo": (_fail_process, _HARNESSES, None),
    "inesperada": (_fail_unexpected, CONSULTABLE, "internal_error"),
}


@pytest.fixture
def argvs(monkeypatch) -> list:
    """O `argv` de todo subprocesso aberto."""
    seen: list = []
    popen = subprocess.Popen

    class Recording(popen):
        def __init__(self, args, *extra, **kwargs):
            seen.append(list(args))
            super().__init__(args, *extra, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    return seen


def _assert_private(text: str, argvs: list) -> None:
    for private in (KEY, SENTINEL, "Traceback"):
        assert private not in text
    assert KEY not in json.dumps(argvs)


@pytest.mark.parametrize("command", ["check", "capture"])
@pytest.mark.parametrize("failure", FAILURES)
def test_failures_leak_nothing(fakes, destination, monkeypatch, capsys, argvs, failure, command):
    setup, names, reason = FAILURES[failure]
    setup(fakes, monkeypatch)

    for name in names:
        code, out, err = _run(capsys, command, name)

        assert code == 1, name
        line = out if command == "check" else err
        assert line.startswith(f"{name}: falhou ({reason or ''}"), line
        if command == "capture":
            assert out == ""
        _assert_private(out + err, argvs)
    assert list(destination.iterdir()) == []


@pytest.mark.parametrize("command", ["check", "capture"])
def test_success_leaks_nothing(fakes, destination, capsys, argvs, command):
    fakes.codex(rate_result(novidade=SENTINEL, accountId=SENTINEL))
    fakes.agy(json.dumps(_agy_body(novo=SENTINEL)))
    fakes.usage.responder = json_responder(_usage(novo=SENTINEL))

    for name in CONSULTABLE:
        code, out, err = _run(capsys, command, name)

        assert code == 0, name
        _assert_private(out + err, argvs)
    assert argvs  # os três harnesses abriram processos


@pytest.mark.parametrize("existing", [False, True])
def test_state_and_temporary_directory_are_left_alone(
    fakes, destination, monkeypatch, capsys, existing
):
    codex = _all_ok(fakes)
    if existing:
        (fakes.state / "codex_cli").mkdir(parents=True)
        (fakes.state / "codex_cli" / "snapshot.json").write_text("intacto")
    before = _files(fakes.root / "xdg") if existing else None

    assert _run(capsys, "check")[0] == 0
    for name in CONSULTABLE:
        assert _run(capsys, "capture", name)[0] == 0
    fakes.usage.responder = json_responder({}, 429)
    assert _run(capsys, "check", "opencode_go")[0] == 1

    if existing:
        assert _files(fakes.root / "xdg") == before
    else:
        assert not (fakes.root / "xdg").exists()
    directories = [*codex.records("cwd"), *fakes.agy_runs()]
    assert len(directories) == 4
    for directory in directories:
        assert Path(directory).parent == fakes.temporary
        assert not Path(directory).exists()
    assert codex.records("entries") == [[], []]
    assert (fakes.root / "agy-entries.log").read_text().splitlines() == ["[]", "[]"]
    assert list(fakes.temporary.iterdir()) == []


# --- Suíte live --------------------------------------------------------------------------


def _live(tmp_path: Path, *args: str, **variables: str) -> subprocess.CompletedProcess:
    """A suíte live num `pytest` à parte, com `PATH`, `HOME` e D-Bus só dos falsos."""
    environ = {
        key: value
        for key, value in os.environ.items()
        if key not in ("METREO_LIVE_TESTS", "XDG_RUNTIME_DIR", opencode_go.ENV_VAR)
    }
    environ |= {
        "PATH": str(tmp_path / "bin"),
        "HOME": str(tmp_path),
        "XDG_STATE_HOME": str(tmp_path / "xdg"),
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path}/no-bus",
        **variables,
    }
    command = [sys.executable, "-m", "pytest", "tests/test_live_providers.py", "-rs"]
    return subprocess.run(
        [*command, "-p", "no:cacheprovider", *args],
        cwd=ROOT,
        env=environ,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_live_suite_is_skipped_without_opt_in(tmp_path, value):
    codex = Fake(tmp_path / "bin", standard())
    vault = SecretTool(tmp_path / "bin").setup()
    with FakeServer(json_responder()) as proxy:
        address = f"http://127.0.0.1:{proxy.server_address[1]}"
        variables = {"HTTPS_PROXY": address, "https_proxy": address}
        if value is not None:
            variables["METREO_LIVE_TESTS"] = value

        run = _live(tmp_path, **variables)

        assert proxy.requests == []
    assert run.returncode == 0, run.stdout
    assert f"{len(CONSULTABLE)} skipped" in run.stdout
    assert "METREO_LIVE_TESTS=1" in run.stdout
    assert codex.records("pid") == [] and vault.calls() == []


def test_live_suite_passes_with_a_good_response(tmp_path):
    codex = Fake(tmp_path / "bin", standard())

    run = _live(tmp_path, "-k", "codex_cli", METREO_LIVE_TESTS="1")

    assert run.returncode == 0, run.stdout
    assert "1 passed" in run.stdout
    assert len(codex.records("pid")) == 1


def test_live_suite_passes_without_windows(tmp_path):
    Fake(tmp_path / "bin", standard({"rateLimits": {}}))

    run = _live(tmp_path, "-k", "codex_cli", METREO_LIVE_TESTS="1")

    assert run.returncode == 0, run.stdout
    assert "1 passed" in run.stdout


def test_live_suite_fails_on_drift_without_the_body(tmp_path):
    broken = rate_result()
    broken["rateLimits"]["primary"]["usedPercent"] = SENTINEL
    Fake(tmp_path / "bin", standard(broken))

    run = _live(tmp_path, "-k", "codex_cli", METREO_LIVE_TESTS="1")

    assert run.returncode == 1
    assert "codex_cli: falhou (schema_drift)" in run.stdout
    assert "Traceback" not in run.stdout + run.stderr
    assert SENTINEL not in run.stdout + run.stderr


def test_live_suite_uses_the_real_vault_and_skips_absent_sources(tmp_path):
    # Com o cofre falso do `conftest.py`, o `secret-tool` do `PATH` não seria chamado.
    vault = SecretTool(tmp_path / "bin")
    (tmp_path / "bin").mkdir()
    vault.setup()

    run = _live(tmp_path, "-k", "codex_cli or opencode_go", METREO_LIVE_TESTS="1")

    assert run.returncode == 0, run.stdout
    assert "2 skipped" in run.stdout
    assert "opencode_go: ausente" in run.stdout
    assert [call["argv"][0] for call in vault.calls()] == ["lookup"]


# --- Makefile ----------------------------------------------------------------------------


def test_makefile_targets():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    rules = {}
    for block in text.split("\n\n"):
        lines = [line for line in block.strip().splitlines() if not line.startswith("#")]
        if lines and ":" in lines[0]:
            rules[lines[0].split(":", 1)[0]] = lines
    assert rules["smoke"] == ["smoke:", "\tuv run python tests/provider_samples.py check"]
    assert rules["test-live"] == [
        "test-live:",
        "\tMETREO_LIVE_TESTS=1 uv run pytest tests/test_live_providers.py -rs",
    ]
    assert rules["lint"][0] == "lint:"
    assert rules["test"][0] == "test:"

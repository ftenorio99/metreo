"""Cliente JSON-RPC do `codex app-server --stdio` (SPEC-6, CA9 a CA12, CA14 e CA15)."""

import inspect
import json
import os
import time
from datetime import UTC, datetime

import pytest

from codex_fake import SECRET, Fake, kill_all, rate_result, standard, wait_gone
from metreo.collectors import codex_app_server as cas
from metreo.collectors.codex_app_server import (
    CODEX_ARGS,
    MAX_LINE,
    MAX_REPLIES,
    MAX_TOTAL,
    CodexAbsent,
    CodexFailure,
)
from metreo.core.snapshot import FailureReason

RESULT = rate_result()
EXPECTED_MESSAGES = [
    {
        "method": "initialize",
        "id": 0,
        "params": {
            "clientInfo": {"name": "metreo", "title": "METREO", "version": "0.1.0"},
            "capabilities": {"optOutNotificationMethods": ["remoteControl/status/changed"]},
        },
    },
    {"method": "initialized"},
    {"method": "account/rateLimits/read", "id": 1, "params": {"excludeResetCreditDetails": True}},
]


@pytest.fixture
def fakes(tmp_path):
    created: list[Fake] = []

    def make(body: str, name: str = "codex") -> Fake:
        fake = Fake(tmp_path / f"bin{len(created)}", body, name=name)
        created.append(fake)
        return fake

    yield make
    for fake in created:
        kill_all(fake.pids())


def read(fake_or_path, tmp_path, *, timeout=5.0, env=None, **kwargs):
    path = str(fake_or_path.path) if isinstance(fake_or_path, Fake) else str(fake_or_path)
    # Ambiente sintético: o falso nunca recebe o HOME real nem um PATH com o `codex` real.
    env = {"HOME": str(tmp_path), "PATH": str(tmp_path / "sem-codex")} if env is None else env
    return cas.read_rate_limits(path, cwd=tmp_path, env=env, timeout=timeout, **kwargs)


def failure(fake, tmp_path, **kwargs) -> CodexFailure:
    with pytest.raises(CodexFailure) as caught:
        read(fake, tmp_path, **kwargs)
    return caught.value


def pad_line(size: int) -> bytes:
    """Notificação de exatamente `size` bytes, sem o `\\n`."""
    head, tail = b'{"method":"pad","params":"', b'"}'
    return head + b"x" * (size - len(head) - len(tail)) + tail


def py_bytes(data: bytes) -> str:
    return repr(data)


# CA9 -------------------------------------------------------------------------------------


def test_ca9_exact_message_sequence(fakes, tmp_path):
    fake = fakes(standard())
    received = read(fake, tmp_path)
    assert received.result == RESULT
    assert fake.received() == EXPECTED_MESSAGES
    assert "supportsLunaReserve" not in json.dumps(fake.received())


def test_ca9_received_at_comes_from_the_wall_clock(fakes, tmp_path):
    moment = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert read(fakes(standard()), tmp_path, now=lambda: moment).received_at == moment


def test_ca9_ignored_lines(fakes, tmp_path):
    noise = [
        b'{"method":"configWarning","params":{"summary":"x"}}',
        b"isto nao e json",
        b"[1]",
        b"1",
        b"\xff\xfe\xfd",
        b'{"x":' + b"1" * 5000 + b"}",
        b"[" * 100_000 + b"]" * 100_000,
    ]
    body = (
        "expect(0)\n"
        f"raw({py_bytes(b''.join(line + b'\n' for line in noise))})\n"
        f"send({{'id': 0, 'result': {{}}}})\n"
        "expect_method('initialized')\nexpect(1)\n"
        f"raw({py_bytes(b''.join(line + b'\n' for line in noise))})\n"
        f"send({{'id': 1, 'result': {RESULT!r}}})\nwait_eof()"
    )
    assert read(fakes(body), tmp_path).result == RESULT


def test_ca9_server_requests_get_an_error_and_are_never_the_response(fakes, tmp_path):
    body = (
        "send({'method': 'item/tool/call', 'id': 0, 'params': {}})\n"
        "send({'method': 'item/tool/call', 'id': 1, 'params': {}})\n"
        "send({'method': 'item/tool/call', 'id': 'texto'})\n"
        "send({'method': 'item/tool/call', 'id': True})\n"
        f"handshake({RESULT!r})\nwait_eof()"
    )
    fake = fakes(body)
    assert read(fake, tmp_path).result == RESULT
    error = {"code": -32601, "message": "metreo: método não suportado"}
    replies = [m for m in fake.received() if "error" in m]
    assert replies == [
        {"id": 0, "error": error},
        {"id": 1, "error": error},
        {"id": "texto", "error": error},
    ]
    assert (
        cas.unsupported_reply("texto")
        == (
            '{"id":"texto","error":{"code":-32601,"message":"metreo: método não suportado"}}\n'
        ).encode()
    )


def test_ca9_true_and_float_ids_are_not_response_1(fakes, tmp_path):
    body = (
        "expect(0)\nsend({'id': 0, 'result': {}})\nexpect_method('initialized')\nexpect(1)\n"
        "send({'id': True, 'result': {'falso': 1}})\n"
        "send({'id': 1.0, 'result': {'falso': 2}})\n"
        "send({'id': 1, 'method': 'x', 'result': {'falso': 3}})\n"
        f"send({{'id': 1, 'result': {RESULT!r}}})\nwait_eof()"
    )
    assert read(fakes(body), tmp_path).result == RESULT


# CA10 ------------------------------------------------------------------------------------


def test_ca10_executable_removed_before_execution_is_absent(tmp_path):
    with pytest.raises(CodexAbsent):
        read(tmp_path / "sumiu" / "codex", tmp_path)


def test_ca10_missing_absolute_interpreter(fakes, tmp_path):
    fake = fakes("")
    fake.path.write_text("#!/nao/existe/node\n")
    error = failure(fake, tmp_path)
    assert (error.reason, error.interpreter_missing) == (FailureReason.PROCESS_ERROR, True)


def test_ca10_missing_env_interpreter_exits_127(fakes, tmp_path):
    fake = fakes("")
    fake.path.write_text("#!/usr/bin/env interpretador-inexistente\n")
    error = failure(fake, tmp_path, env={"PATH": "/usr/bin:/bin"})
    assert (error.reason, error.interpreter_missing) == (FailureReason.PROCESS_ERROR, True)


def test_ca10_not_executable(fakes, tmp_path):
    fake = fakes(standard())
    fake.path.chmod(0o644)
    error = failure(fake, tmp_path)
    assert (error.reason, error.interpreter_missing) == (FailureReason.PROCESS_ERROR, False)


@pytest.mark.parametrize(
    "body",
    ["sys.exit(5)", "expect(0)\nsys.exit(0)", "os.close(1)\nhang()"],
    ids=["outro-codigo", "sai-depois-de-ler", "stdout-fechado"],
)
def test_ca10_process_ends_before_responding(fakes, tmp_path, body):
    error = failure(fakes(body), tmp_path)
    assert (error.reason, error.interpreter_missing) == (FailureReason.PROCESS_ERROR, False)


def respond(first: str, second: str | None = None) -> str:
    """Corpo com respostas 0 e 1 dadas como expressões Python."""
    body = f"expect(0)\nsend({first})\n"
    if second is not None:
        body += f"expect_method('initialized')\nexpect(1)\nsend({second})\n"
    return body + "wait_eof()"


ERROR = f"{{'code': -32600, 'message': {SECRET!r}, 'data': {SECRET!r}}}"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (respond(f"{{'id': 0, 'error': {ERROR}}}"), FailureReason.PROCESS_ERROR),
        (respond(f"{{'id': 0, 'error': {ERROR}, 'result': {{}}}}"), FailureReason.PROCESS_ERROR),
        (
            respond("{'id': 0, 'result': {}}", f"{{'id': 1, 'error': {ERROR}}}"),
            FailureReason.PROCESS_ERROR,
        ),
        (
            respond(
                "{'id': 0, 'result': {}}", f"{{'id': 1, 'error': {ERROR}, 'result': {RESULT!r}}}"
            ),
            FailureReason.PROCESS_ERROR,
        ),
        (respond("{'id': 0}"), FailureReason.INVALID_RESPONSE),
        (respond("{'id': 0, 'result': None}"), FailureReason.INVALID_RESPONSE),
        (respond("{'id': 0, 'result': {}}", "{'id': 1}"), FailureReason.INVALID_RESPONSE),
        (
            respond("{'id': 0, 'result': {}}", "{'id': 1, 'result': [1]}"),
            FailureReason.INVALID_RESPONSE,
        ),
    ],
    ids=[
        "erro-0",
        "erro-0-com-result",
        "erro-1",
        "erro-1-com-result",
        "0-sem-result",
        "0-result-null",
        "1-sem-result",
        "1-result-lista",
    ],
)
def test_ca10_responses(fakes, tmp_path, body, reason):
    error = failure(fakes(body), tmp_path)
    assert error.reason is reason
    assert SECRET not in repr(error) and SECRET not in str(error)


# CA11 ------------------------------------------------------------------------------------


def handshake_with(before_response_1: str, response_1: bytes | None = None) -> str:
    response = response_1 or json.dumps({"id": 1, "result": RESULT}).encode() + b"\n"
    return (
        "expect(0)\nsend({'id': 0, 'result': {}})\nexpect_method('initialized')\nexpect(1)\n"
        f"{before_response_1}\nraw({py_bytes(response)})\nwait_eof()"
    )


@pytest.mark.parametrize(("size", "ok"), [(MAX_LINE, True), (MAX_LINE + 1, False)])
def test_ca11_line_limit(fakes, tmp_path, size, ok):
    fake = fakes(handshake_with(f"raw({py_bytes(pad_line(size) + b'\n')})"))
    if ok:
        assert read(fake, tmp_path).result == RESULT
    else:
        assert failure(fake, tmp_path).reason is FailureReason.INVALID_RESPONSE


@pytest.mark.parametrize(("size", "ok"), [(MAX_LINE, True), (MAX_LINE + 1, False)])
def test_ca11_final_line_without_newline(fakes, tmp_path, size, ok):
    head = json.dumps({"id": 1, "result": RESULT, "pad": ""}).encode()
    padded = head[:-2] + b"x" * (size - len(head)) + head[-2:]
    assert len(padded) == size
    body = (
        "expect(0)\nsend({'id': 0, 'result': {}})\nexpect_method('initialized')\nexpect(1)\n"
        f"raw({py_bytes(padded)})\nos.close(1)\nwait_eof()"
    )
    fake = fakes(body)
    if ok:
        assert read(fake, tmp_path).result == RESULT
    else:
        assert failure(fake, tmp_path).reason is FailureReason.INVALID_RESPONSE


@pytest.mark.parametrize(("extra", "ok"), [(0, True), (1, False)])
def test_ca11_total_limit_counts_up_to_response_1(fakes, tmp_path, extra, ok):
    response_0 = len(json.dumps({"id": 0, "result": {}})) + 1
    response_1 = json.dumps({"id": 1, "result": RESULT}).encode() + b"\n"
    padding = MAX_TOTAL - response_0 - len(response_1) + extra
    sizes = [padding // 5] * 4 + [padding - 4 * (padding // 5)]
    head, tail = b'{"method":"pad","params":"', b'"}\n'
    overhead = len(head) + len(tail)
    pads = "".join(
        f"raw({py_bytes(head)} + b'x' * {size - overhead} + {py_bytes(tail)})\n" for size in sizes
    )
    fake = fakes(handshake_with(pads, response_1))
    # Confere o tamanho que o falso vai emitir antes de rodar.
    assert sum(sizes) + response_0 + len(response_1) == MAX_TOTAL + extra
    if ok:
        assert read(fake, tmp_path, timeout=20).result == RESULT
    else:
        assert failure(fake, tmp_path, timeout=20).reason is FailureReason.INVALID_RESPONSE


def test_ca11_bytes_after_response_1_do_not_count(fakes, tmp_path):
    junk = (pad_line(MAX_LINE - 10) + b"\n") * 5
    response_1 = json.dumps({"id": 1, "result": RESULT}).encode() + b"\n"
    body = (
        "expect(0)\nsend({'id': 0, 'result': {}})\nexpect_method('initialized')\nexpect(1)\n"
        f"raw({py_bytes(response_1)} + {py_bytes(junk[:100])} * {len(junk) // 100})\nwait_eof()"
    )
    assert read(fakes(body), tmp_path, timeout=20).result == RESULT


@pytest.mark.parametrize(("extra_request", "ok"), [(False, True), (True, False)])
def test_ca11_replies_to_server_requests_limit(fakes, tmp_path, extra_request, ok):
    overhead = len(cas.unsupported_reply(""))
    big_id = "i" * (MAX_REPLIES - overhead)
    assert len(cas.unsupported_reply(big_id)) == MAX_REPLIES
    body = f"send({{'method': 'x', 'id': 'i' * {len(big_id)}}})\n"
    if extra_request:
        body += "send({'method': 'x', 'id': 0})\n"
    body += f"handshake({RESULT!r})\nwait_eof()"
    fake = fakes(body)
    if ok:
        assert read(fake, tmp_path, timeout=20).result == RESULT
    else:
        assert failure(fake, tmp_path, timeout=20).reason is FailureReason.INVALID_RESPONSE


# CA12 ------------------------------------------------------------------------------------


def test_ca12_default_timeout_is_45_seconds():
    signature = inspect.signature(cas.read_rate_limits)
    assert signature.parameters["timeout"].default == 45.0
    assert cas.TIMEOUT == 45.0


def test_ca12_injected_clock_waits_at_44_999_and_times_out_at_45(fakes, tmp_path):
    calls = []
    waiting_values = 5

    def clock() -> float:
        calls.append(None)
        if len(calls) == 1:
            return 0.0
        return 44.999 if len(calls) <= 1 + waiting_values else 45.0

    error = failure(fakes("hang()"), tmp_path, timeout=45.0, monotonic=clock)
    assert error.reason is FailureReason.TIMEOUT
    assert len(calls) >= 2 + waiting_values


@pytest.mark.parametrize("body", ["hang()", "while True:\n    recv()"], ids=["mudo", "le-e-trava"])
def test_ca12_short_timeout_with_real_clock(fakes, tmp_path, body):
    started = time.monotonic()
    error = failure(fakes(body), tmp_path, timeout=1.0)
    assert error.reason is FailureReason.TIMEOUT
    assert time.monotonic() - started < 1.0 + 3


def test_ca12_server_that_never_reads_stdin_cannot_block_the_writes(fakes, tmp_path):
    body = "for _ in range(1):\n    send({'method': 'x', 'id': 'a' * 524288})\nhang()"
    started = time.monotonic()
    error = failure(fakes(body), tmp_path, timeout=1.0)
    assert error.reason is FailureReason.TIMEOUT
    assert time.monotonic() - started < 1.0 + 3


IGNORE_TERM = "signal.signal(signal.SIGTERM, signal.SIG_IGN)\nspawn_sleeper()\n"


def test_ca12_group_is_gone_after_timeout(fakes, tmp_path):
    fake = fakes(IGNORE_TERM + "hang()")
    assert failure(fake, tmp_path, timeout=1.0).reason is FailureReason.TIMEOUT
    assert len(fake.pids()) == 2
    assert wait_gone(fake.pids())


def test_ca12_group_is_gone_after_a_normal_response(fakes, tmp_path):
    fake = fakes(IGNORE_TERM + f"handshake({RESULT!r})\nhang()")
    assert read(fake, tmp_path).result == RESULT
    assert len(fake.pids()) == 2
    assert wait_gone(fake.pids())


def test_ca12_server_that_exits_right_after_the_response(fakes, tmp_path):
    fake = fakes(f"handshake({RESULT!r})\nsys.exit(0)")
    assert read(fake, tmp_path).result == RESULT
    assert wait_gone(fake.pids())


# CA14 ------------------------------------------------------------------------------------

RECORD_ENV = (
    "record('env', dict(os.environ))\nrecord('argv', sys.argv)\nrecord('cwd', os.getcwd())\n"
)


def test_ca14_only_allowed_variables_and_fixed_arguments(fakes, tmp_path):
    environ = {name: f"valor-{name}" for name in cas.ALLOWED_ENV}
    environ |= {
        "PATH": "/usr/bin:/bin",
        "OPENAI_API_KEY": SECRET,
        "CODEX_API_KEY": SECRET,
        "CODEX_ACCESS_TOKEN": SECRET,
        "NODE_EXTRA_CA_CERTS": "/tmp/ca.pem",
        "VARIAVEL_COM_SEGREDO": SECRET,
    }
    fake = fakes(RECORD_ENV + standard())
    workdir = tmp_path / "trabalho"
    workdir.mkdir()
    cas.read_rate_limits(
        str(fake.path), cwd=workdir, env=cas.child_env(environ, str(fake.path.parent)), timeout=5
    )
    (env,) = fake.records("env")
    assert set(env) <= cas.ALLOWED_ENV
    assert env["CODEX_CA_CERTIFICATE"] == "valor-CODEX_CA_CERTIFICATE"
    assert env["CODEX_SQLITE_HOME"] == "valor-CODEX_SQLITE_HOME"
    assert env["https_proxy"] == "valor-https_proxy"
    assert env["DBUS_SESSION_BUS_ADDRESS"] == "valor-DBUS_SESSION_BUS_ADDRESS"
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "NODE_EXTRA_CA_CERTS"):
        assert name not in env
    assert SECRET not in json.dumps(env)
    assert env["PATH"] == f"{fake.path.parent}:/usr/bin:/bin"
    assert fake.records("argv") == [[str(fake.path), *CODEX_ARGS]]
    assert fake.records("cwd") == [str(workdir)]


def test_ca14_codex_args_disable_telemetry():
    assert CODEX_ARGS == (
        "app-server",
        "--stdio",
        "-c",
        "analytics.enabled=false",
        "-c",
        'otel.exporter="none"',
        "-c",
        'otel.trace_exporter="none"',
        "-c",
        'otel.metrics_exporter="none"',
    )
    assert "--analytics-default-enabled" not in CODEX_ARGS


@pytest.mark.parametrize(
    ("path", "expected"), [(None, "/dir"), ("", "/dir"), ("/a:/b", "/dir:/a:/b")]
)
def test_ca14_explicit_dir_goes_in_front_of_path(path, expected):
    environ = {} if path is None else {"PATH": path}
    assert cas.child_env(environ, "/dir")["PATH"] == expected
    assert cas.child_env(environ, None).get("PATH") == path


# CA15 ------------------------------------------------------------------------------------


def test_ca15_relative_codex_becomes_absolute(fakes, tmp_path):
    fake = fakes(standard())
    relative = os.path.relpath(fake.path, tmp_path)
    assert cas.validate_explicit(relative, str(tmp_path)) == os.path.join(str(tmp_path), relative)


def test_ca15_links_are_not_resolved(fakes, tmp_path):
    fake = fakes(standard())
    link = tmp_path / "atalho"
    link.symlink_to(fake.path)
    assert cas.validate_explicit(str(link), "/") == str(link)


@pytest.mark.parametrize("kind", ["inexistente", "diretorio", "sem-permissao", "dois-pontos"])
def test_ca15_invalid_explicit_paths(fakes, tmp_path, kind):
    expected = "not_executable"
    if kind == "inexistente":
        path = tmp_path / "nao-ha"
    elif kind == "diretorio":
        path = tmp_path
    elif kind == "sem-permissao":
        path = fakes(standard()).path
        path.chmod(0o644)
    else:
        directory = tmp_path / "a:b"
        directory.mkdir()
        path = Fake(directory, standard()).path
        expected = "colon_in_dir"
    with pytest.raises(cas.InvalidCodexPath) as caught:
        cas.validate_explicit(str(path), str(tmp_path))
    assert caught.value.kind == expected


def test_ca15_find_on_path(fakes, tmp_path, monkeypatch):
    fake = fakes(standard())
    assert cas.find_on_path(f"/nao/ha:{fake.path.parent}") == str(fake.path)
    assert cas.find_on_path("/nao/ha") is None
    monkeypatch.chdir(fake.path.parent.parent)
    relative = fake.path.parent.name
    assert cas.find_on_path(relative) == str(fake.path)


# Reserva do `fnm` (#89) -------------------------------------------------------------------


def fnm_codex(base) -> Fake:
    """Instalação como a do `fnm`: o alias `default` é um link para a versão do Node."""
    installation = base / "node-versions" / "v24" / "installation"
    fake = Fake(installation / "bin", standard())
    (base / "aliases").mkdir()
    (base / "aliases" / "default").symlink_to(installation)
    return fake


def through_alias(base) -> str:
    return str(base / "aliases" / "default" / "bin" / "codex")


@pytest.mark.parametrize(
    ("relative", "variables"),
    [
        ("meu-fnm", {"FNM_DIR": "meu-fnm"}),
        ("home/.fnm", {}),
        ("home/.local/share/fnm", {}),
        ("dados/fnm", {"XDG_DATA_HOME": "dados"}),
    ],
)
def test_fnm_default_alias_is_found_without_resolving_links(tmp_path, relative, variables):
    base = tmp_path / relative
    base.mkdir(parents=True)
    fnm_codex(base)
    environ = {name: str(tmp_path / value) for name, value in variables.items()}
    environ["HOME"] = str(tmp_path / "home")
    assert cas.find_in_fnm(environ) == through_alias(base)


def test_fnm_data_dir_wins_over_legacy_dir_and_fnm_dir_wins_over_both(tmp_path):
    home = tmp_path / "home"
    modern, legacy, custom = home / ".local/share/fnm", home / ".fnm", tmp_path / "meu"
    for base in (modern, legacy, custom):
        base.mkdir(parents=True)
        fnm_codex(base)
    assert cas.find_in_fnm({"HOME": str(home)}) == through_alias(modern)
    environ = {"HOME": str(home), "FNM_DIR": str(custom)}
    assert cas.find_in_fnm(environ) == through_alias(custom)


@pytest.mark.parametrize("kind", ["sem-fnm", "sem-alias", "link-quebrado", "sem-permissao"])
def test_fnm_without_an_executable_codex_in_the_default_alias(tmp_path, kind):
    base = tmp_path / ".fnm"
    if kind == "sem-alias":
        Fake(base / "node-versions" / "v24" / "installation" / "bin", standard())
    elif kind == "link-quebrado":
        (base / "aliases").mkdir(parents=True)
        (base / "aliases" / "default").symlink_to(tmp_path / "removida")
    elif kind == "sem-permissao":
        base.mkdir()
        fnm_codex(base).path.chmod(0o644)
    assert cas.find_in_fnm({"HOME": str(tmp_path)}) is None

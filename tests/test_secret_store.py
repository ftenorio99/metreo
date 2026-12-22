"""Cofre de segredos pelo `secret-tool` (SPEC-8, CA5 e CA6)."""

import sys
import time

import pytest

from metreo.collectors import secret_store
from opencode_fakes import SENTINEL, SecretTool, process_gone

ATTRS = ("application", "metreo", "provider", "opencode-go")
ALLOWED = {"PATH", "HOME", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "LANG", "LC_ALL"}


@pytest.fixture
def tool(tmp_path) -> SecretTool:
    directory = tmp_path / "bin"
    directory.mkdir()
    return SecretTool(directory)


def environ(tool: SecretTool, **extra: str) -> dict[str, str]:
    return {"PATH": str(tool.directory), "HOME": "/nao-existe", **extra}


def test_constants():
    assert secret_store.LOOKUP_TIMEOUT == 5.0
    assert secret_store.WRITE_TIMEOUT == 30.0
    assert secret_store.MAX_SECRET_BYTES == 65_536


def test_ca5_lookup_strips_one_trailing_newline(tool):
    tool.setup(stdout=b"abc\n")
    assert secret_store.lookup(ATTRS, environ=environ(tool)) == "abc"
    tool.setup(stdout=b"abc\n\n")
    assert secret_store.lookup(ATTRS, environ=environ(tool)) == "abc\n"
    tool.setup(stdout=b"abc")
    assert secret_store.lookup(ATTRS, environ=environ(tool)) == "abc"


def probe_answering(monkeypatch, answer: bool | type[Exception]) -> list:
    """Sonda substituída: responde `answer` ou o levanta, e registra as chamadas."""
    calls: list = []

    def probe(attributes, environ):
        calls.append(tuple(attributes))
        if isinstance(answer, bool):
            return answer
        raise answer("falso")

    monkeypatch.setattr(secret_store, "_probe_absence", probe)
    return calls


@pytest.mark.parametrize(("stdout", "code"), [(b"", 0), (b"\n", 0), (b"", 1)])
def test_ca5_lookup_missing(tool, monkeypatch, stdout, code):
    probes = probe_answering(monkeypatch, True)
    tool.setup(stdout=stdout, code=code)
    assert secret_store.lookup(ATTRS, environ=environ(tool)) is None
    assert len(probes) == (1 if code else 0)


@pytest.mark.parametrize(
    ("output", "answer"),
    [
        ({"code": 1, "stderr": SENTINEL.encode()}, True),
        ({"code": 1, "stdout": SENTINEL.encode()}, True),
        ({"code": 2}, True),
        ({"code": 1}, False),
        ({"code": 1}, secret_store.SecretStoreError),
        ({"code": 1}, secret_store.SecretStoreUnavailable),
        ({"stdout": b"abc", "stderr": b"a" * 65_537}, True),
    ],
    ids=["stderr", "stdout", "codigo-2", "presente", "sonda-falha", "sonda-prazo", "stderr-grande"],
)
def test_lookup_store_unavailable(tool, monkeypatch, output, answer):
    probe_answering(monkeypatch, answer)
    tool.setup(**output)
    with pytest.raises(secret_store.SecretStoreError) as error:
        secret_store.lookup(ATTRS, environ=environ(tool))
    assert SENTINEL not in str(error.value)


def test_lookup_uses_a_valid_value_despite_stderr(tool):
    tool.setup(stdout=b"abc", stderr=b"aviso")
    assert secret_store.lookup(ATTRS, environ=environ(tool)) == "abc"


def test_probe_receives_neither_the_key_nor_other_variables(tool, tmp_path, monkeypatch):
    directory = tmp_path / "probe"
    directory.mkdir()
    probe = SecretTool(directory).setup(stdout=b"absent\n")
    monkeypatch.setattr(sys, "executable", str(probe.path))
    env = environ(
        tool,
        DBUS_SESSION_BUS_ADDRESS="unix:path=/nao-existe",
        XDG_RUNTIME_DIR="/nao-existe",
        LANG="C.UTF-8",
        LC_ALL="C.UTF-8",
        METREO_OPENCODE_GO_API_KEY=SENTINEL,
        OUTRO_SEGREDO=SENTINEL,
    )
    assert secret_store.is_absent(ATTRS, environ=env) is True
    (call,) = probe.calls()
    assert call["argv"] == ["-P", "-m", "metreo.secret_store", "probe", *ATTRS]
    assert set(call["env"]) == ALLOWED
    assert SENTINEL not in "".join([*call["argv"], *call["env"].values()])


def test_ca5_lookup_without_secret_tool_on_path(tool):
    with pytest.raises(secret_store.SecretStoreUnavailable):
        secret_store.lookup(ATTRS, environ=environ(tool))
    with pytest.raises(secret_store.SecretStoreUnavailable):
        secret_store.lookup(ATTRS, environ={"HOME": "/nao-existe"})


def test_ca5_lookup_timeout_kills_the_process(tool):
    tool.setup(stdout=b"abc", sleep=10)
    started = time.monotonic()
    with pytest.raises(secret_store.SecretStoreUnavailable):
        secret_store.lookup(ATTRS, environ=environ(tool))
    assert time.monotonic() - started < 7

    assert process_gone(tool.calls()[0]["pid"])


def test_ca5_lookup_above_limit(tool):
    tool.setup(stdout=b"a" * 65_537)
    with pytest.raises(secret_store.SecretTooLarge):
        secret_store.lookup(ATTRS, environ=environ(tool))
    tool.setup(stdout=b"a" * 65_536)
    assert secret_store.lookup(ATTRS, environ=environ(tool)) == "a" * 65_536


def test_ca5_lookup_far_above_the_pipe_buffer_is_too_large_not_unavailable(tool):
    # 1 MB não cabe no pipe: o falso fica bloqueado escrevendo até ser morto.
    tool.setup(stdout=b"a" * 1_000_000)
    started = time.monotonic()
    with pytest.raises(secret_store.SecretTooLarge):
        secret_store.lookup(ATTRS, environ=environ(tool))
    assert time.monotonic() - started < 2
    assert process_gone(tool.calls()[0]["pid"])


def test_ca6_arguments_environment_and_stdin(tool):
    env = environ(
        tool,
        DBUS_SESSION_BUS_ADDRESS="unix:path=/tmp/bus",
        XDG_RUNTIME_DIR="/run/user/1",
        LANG="pt_BR.UTF-8",
        LC_ALL="C.UTF-8",
        METREO_OPENCODE_GO_API_KEY=SENTINEL,
        OPENCODE_API_KEY=SENTINEL,
        OUTRO_SEGREDO=SENTINEL,
    )
    tool.setup(stdout=b"x")
    secret_store.lookup(ATTRS, environ=env)
    secret_store.store(ATTRS, "METREO — OpenCode Go", SENTINEL, environ=env)
    secret_store.clear(ATTRS, environ=env)

    lookup, store, clear = tool.calls()
    assert lookup["argv"] == ["lookup", "application", "metreo", "provider", "opencode-go"]
    assert store["argv"] == [
        "store",
        "--label=METREO — OpenCode Go",
        "application",
        "metreo",
        "provider",
        "opencode-go",
    ]
    assert clear["argv"] == ["clear", "application", "metreo", "provider", "opencode-go"]
    for call in (lookup, store, clear):
        assert set(call["env"]) == ALLOWED
        assert SENTINEL not in " ".join(call["argv"])
        assert SENTINEL not in "".join(call["env"].values())
    assert tool.entries("stdin") == ["", SENTINEL, ""]


def test_store_and_clear_output_above_limit_is_a_store_error(tool):
    # 1 MB no stdout de um `store` ou `clear` vira falha do cofre, sem traceback na CLI.
    tool.setup(stdout=b"a" * 1_000_000)
    with pytest.raises(secret_store.SecretStoreError):
        secret_store.store(ATTRS, "rótulo", "abc", environ=environ(tool))
    with pytest.raises(secret_store.SecretStoreError):
        secret_store.clear(ATTRS, environ=environ(tool))
    assert all(process_gone(call["pid"]) for call in tool.calls())


def test_child_env_keeps_only_present_names():
    assert secret_store.child_env({"PATH": "/x", "OUTRA": "y"}) == {"PATH": "/x"}


def test_store_and_clear_failures(tool):
    with pytest.raises(secret_store.SecretStoreUnavailable):
        secret_store.store(ATTRS, "rótulo", "abc", environ=environ(tool))
    tool.setup(code=1)
    with pytest.raises(secret_store.SecretStoreError):
        secret_store.store(ATTRS, "rótulo", "abc", environ=environ(tool))
    with pytest.raises(secret_store.SecretStoreError):
        secret_store.clear(ATTRS, environ=environ(tool))
    tool.setup(sleep=10)
    with pytest.raises(secret_store.SecretStoreUnavailable):
        secret_store.clear(ATTRS, environ=environ(tool), timeout=0.5)


def test_strict_lookup_distinguishes_absence_failure_and_value(tool, monkeypatch):
    monkeypatch.setattr(secret_store, "_probe_absence", lambda *args: True)
    tool.setup(code=1)
    assert secret_store.lookup_strict(ATTRS, environ=environ(tool)) is None
    tool.setup(stdout=b"a" * 64, code=0)
    assert secret_store.lookup_strict(ATTRS, environ=environ(tool)) == "a" * 64
    tool.setup(code=2)
    with pytest.raises(secret_store.SecretStoreError):
        secret_store.lookup_strict(ATTRS, environ=environ(tool))


def test_strict_lookup_never_assumes_locked_item_is_absent(tool, monkeypatch):
    tool.setup(code=1)
    monkeypatch.setattr(secret_store, "_probe_absence", lambda *args: False)
    with pytest.raises(secret_store.SecretStoreError):
        secret_store.lookup_strict(ATTRS, environ=environ(tool))
    tool.setup(stdout=b"", code=0)
    with pytest.raises(secret_store.SecretStoreError):
        secret_store.lookup_strict(ATTRS, environ=environ(tool))


def test_strict_lookup_sanitizes_stderr_and_never_treats_error_as_absent(tmp_path):
    import sys

    directory = tmp_path / "bin"
    directory.mkdir()
    executable = directory / "secret-tool"
    executable.write_text(
        f"#!{sys.executable}\nimport sys\nsys.stderr.write('synthetic-secret')\nsys.exit(1)\n"
    )
    executable.chmod(0o700)
    with pytest.raises(secret_store.SecretStoreError) as error:
        secret_store.lookup_strict(ATTRS, environ={"PATH": str(directory)})
    assert "synthetic-secret" not in str(error.value)


def test_probe_failure_does_not_infer_absence(monkeypatch):
    import subprocess

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("probe", 5)

    monkeypatch.setattr(secret_store.subprocess, "run", timeout)
    with pytest.raises(secret_store.SecretStoreUnavailable):
        secret_store._probe_absence(ATTRS, {})


@pytest.mark.parametrize(
    ("state", "expected", "output"),
    [
        ("empty", 0, "absent\n"),
        ("locked", 0, "present\n"),
        ("unlocked", 0, "present\n"),
        ("error", 2, ""),
    ],
)
def test_probe_worker_identifies_locked_and_unlocked_items(
    monkeypatch, capsys, state, expected, output
):
    import ctypes
    from types import SimpleNamespace

    class Function:
        def __init__(self, callback):
            self.callback = callback
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.callback(*args)

    def noop(*args):
        return None

    glib = SimpleNamespace(
        g_hash_table_new=Function(lambda *args: 1),
        g_hash_table_insert=Function(noop),
        g_hash_table_unref=Function(noop),
        g_strfreev=Function(noop),
        g_error_free=Function(noop),
        g_str_hash=ctypes.CFUNCTYPE(ctypes.c_uint, ctypes.c_void_p)(lambda ptr: 0),
        g_str_equal=ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(
            lambda left, right: 1
        ),
    )
    obj = SimpleNamespace(g_object_unref=Function(noop))
    item_array = (ctypes.c_char_p * 2)(b"/item", None)
    char_array = ctypes.POINTER(ctypes.c_char_p)

    def search(service, schema, attrs, cancel, unlocked, locked, error):
        if state == "error":
            return 0
        if state in ("unlocked", "locked"):
            target = unlocked if state == "unlocked" else locked
            ctypes.cast(target, ctypes.POINTER(char_array))[0] = ctypes.cast(item_array, char_array)
        return 1

    lib = SimpleNamespace(
        secret_service_get_sync=Function(lambda *args: 2),
        secret_service_search_for_dbus_paths_sync=Function(search),
    )
    libs = {"libglib-2.0.so.0": glib, "libgobject-2.0.so.0": obj, "libsecret-1.so.0": lib}
    monkeypatch.setattr(ctypes, "CDLL", lambda name: libs[name])
    assert secret_store._probe_worker(ATTRS) == expected
    assert capsys.readouterr().out == output

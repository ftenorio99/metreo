"""Comando `metreo codex collect` (SPEC-6, CA8 e CA13 a CA22)."""

import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from codex_fake import (
    ACCOUNT_ID,
    SECRET,
    Fake,
    kill_all,
    limit,
    rate_result,
    standard,
    wait_gone,
)
from metreo.collectors import codex_app_server
from metreo.interfaces.cli import codex
from metreo.interfaces.cli.main import main

T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
NO_WINDOWS = rate_result(rateLimits=limit(None, None), rateLimitsByLimitId=None)
ERROR_BODY = (
    "expect(0)\n"
    f"send({{'id': 0, 'error': {{'code': -32600, 'message': {SECRET!r}, 'data': {SECRET!r}}}}})\n"
    "wait_eof()"
)


@pytest.fixture(autouse=True)
def keep_signals():
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    yield
    for signum, handler in saved.items():
        signal.signal(signum, handler)
    signal.set_wakeup_fd(-1)


class CodexEnv:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, capsys, vault: Path) -> None:
        self.root = root
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        self.home = root / "home"
        self.home.mkdir()
        self.xdg = root / "xdg"
        self.bin = root / "pathbin"
        self.bin.mkdir()
        self.path_env = f"{self.bin}:/usr/bin:/bin"
        # Sem nenhum `codex`, nem um instalado no sistema: nenhum teste executa o real.
        self.empty_path = str(root / "path-vazio")
        Path(self.empty_path).mkdir()
        # A avaliação dos alertas consulta o cofre falso também com estes `PATH` (#17).
        for directory in (self.bin, Path(self.empty_path)):
            (directory / "secret-tool").symlink_to(vault / "secret-tool")
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("XDG_STATE_HOME", str(self.xdg))
        monkeypatch.setenv("PATH", self.path_env)
        monkeypatch.chdir(root)
        self.created: list[Fake] = []

    @property
    def directory(self) -> Path:
        return self.xdg / "metreo" / "codex_cli"

    @property
    def snapshot_path(self) -> Path:
        return self.directory / "snapshot.json"

    def fake(self, body: str, *, on_path: bool = True) -> Fake:
        directory = self.bin if on_path else self.root / f"outro{len(self.created)}"
        fake = Fake(directory, body)
        self.created.append(fake)
        return fake

    def run(self, *args: str) -> tuple[int, str, str]:
        self.capsys.readouterr()
        code = main(["codex", "collect", *args])
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def snapshot(self) -> dict:
        return json.loads(self.snapshot_path.read_text(encoding="utf-8"))

    def subprocess_env(self) -> dict[str, str]:
        return {"HOME": str(self.home), "XDG_STATE_HOME": str(self.xdg), "PATH": self.path_env}

    def spawn(self, *args: str) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-m", "metreo", "codex", "collect", *args],
            env=self.subprocess_env(),
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def cleanup(self) -> None:
        for fake in self.created:
            kill_all(fake.pids())


@pytest.fixture
def env(tmp_path, monkeypatch, capsys, fake_vault):
    sandbox = CodexEnv(tmp_path, monkeypatch, capsys, fake_vault)
    yield sandbox
    sandbox.cleanup()


def hold_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    return descriptor


def wait_for(predicate, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def all_state_bytes(directory: Path) -> bytes:
    return b"".join(p.read_bytes() for p in sorted(directory.rglob("*")) if p.is_file())


# CA8 e CA21 ------------------------------------------------------------------------------


def test_ca8_account_id_never_reaches_files_or_outputs(env):
    env.fake(standard())
    code, out, err = env.run("--force")
    assert code == 0
    accounts = {m["account"] for m in env.snapshot()["metrics"]}
    assert len(accounts) == 1 and accounts.pop().startswith("acct-")
    assert ACCOUNT_ID.encode() not in all_state_bytes(env.directory)
    assert ACCOUNT_ID not in out + err


def test_ca21_secrets_stay_out_of_state_and_outputs(env):
    env.monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    leaky = rate_result(accountId=SECRET, campoNovo=SECRET, **{SECRET: 1})
    env.fake(f"sys.stderr.write({SECRET!r} * 10)\nsys.stderr.flush()\n" + standard(leaky))
    outputs = []
    code, out, err = env.run("--force")
    assert code == 0
    outputs.append(out + err)
    env.fake(ERROR_BODY)
    code, out, err = env.run("--force")
    assert code == 1
    outputs.append(out + err)
    assert SECRET.encode() not in all_state_bytes(env.directory)
    assert all(SECRET not in text for text in outputs)


# CA13 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("signum", "code"),
    [(signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)],
)
def test_ca13_signals_end_the_group_and_exit_without_writing(env, signum, code):
    env.fake(standard())
    assert env.run("--force")[0] == 0
    before = env.snapshot_path.read_bytes()
    fake = env.fake("spawn_sleeper()\nhang()")
    process = env.spawn("--force")
    try:
        assert wait_for(lambda: len(fake.records("child")) == 1)
        process.send_signal(signum)
        out, err = process.communicate(timeout=10)
    finally:
        process.kill()
    assert process.returncode == code
    assert out == b""
    assert err.decode() == "codex: coleta interrompida\n"
    assert wait_gone(fake.pids())
    assert env.snapshot_path.read_bytes() == before


def test_ca13_signal_at_the_end_of_popen_ends_the_group(env):
    fake = env.fake("hang()")
    started = []
    real_popen = subprocess.Popen

    def popen_then_signal(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        started.append(process.pid)
        os.kill(os.getpid(), signal.SIGTERM)
        return process

    env.monkeypatch.setattr(subprocess, "Popen", popen_then_signal)
    code, out, err = env.run("--force", "--codex", str(fake.path))
    assert code == 143
    assert err == "codex: coleta interrompida\n"
    assert len(started) == 1
    assert wait_gone(started + fake.pids())
    assert not env.snapshot_path.exists()


def test_ca13_signal_during_shutdown_after_a_failure_still_exits_128_plus_n(env):
    # O falso ignora `SIGTERM`: depois do timeout de 1 s, o METREO espera até 2 s antes do
    # `SIGKILL`, e o sinal chega nessa espera, quando a consulta já terminou em falha.
    env.monkeypatch.setattr(codex_app_server, "TIMEOUT", 1.0)
    fake = env.fake("signal.signal(signal.SIGTERM, signal.SIG_IGN)\nhang()")
    timer = threading.Timer(1.6, os.kill, (os.getpid(), signal.SIGTERM))
    timer.start()
    try:
        code, out, err = env.run("--force")
    finally:
        timer.cancel()
    assert (code, out, err) == (143, "", "codex: coleta interrompida\n")
    assert not env.snapshot_path.exists()
    assert wait_gone(fake.pids())


def test_ca13_sigint_while_waiting_for_snapshot_lock(env):
    env.fake(standard())
    descriptor = hold_lock(env.directory / "snapshot.lock")
    try:
        process = env.spawn("--force")
        time.sleep(1.0)
        process.send_signal(signal.SIGINT)
        out, err = process.communicate(timeout=10)
    finally:
        os.close(descriptor)
    assert process.returncode == 130
    assert err.decode() == "codex: coleta interrompida\n"
    assert b"Traceback" not in err


def test_ca13_unexpected_error_outside_the_query(env):
    env.fake(standard())

    def broken(*_args):
        raise RuntimeError(SECRET)

    env.monkeypatch.setattr(codex, "load_snapshot", broken)
    code, out, err = env.run("--force")
    assert (code, out, err) == (1, "", "codex: erro interno do METREO\n")


# CA14 e CA19 (descritores) -----------------------------------------------------------------


def test_ca14_cwd_is_codex_cli_and_ca19_no_lock_is_inherited(env):
    fds = (
        "record('cwd', os.getcwd())\n"
        "record('fds', [os.readlink(f'/proc/self/fd/{fd}') for fd in os.listdir('/proc/self/fd')"
        " if os.path.exists(f'/proc/self/fd/{fd}')])\n"
    )
    fake = env.fake(fds + standard())
    assert env.run("--force")[0] == 0
    assert fake.records("cwd") == [str(env.directory)]
    (descriptors,) = fake.records("fds")
    assert not [d for d in descriptors if d.endswith(("collect.lock", "snapshot.lock"))]


# CA15 ------------------------------------------------------------------------------------


def test_ca15_codex_is_found_only_on_path(env):
    fake = env.fake(standard())
    for name in ("fnm", "nvm", "volta"):
        Fake(env.bin, "record('ran', 1)", name=name)
    assert env.run("--force")[0] == 0
    assert len(fake.records("pid")) == 1
    for name in ("fnm", "nvm", "volta"):
        assert not (env.bin / f"{name}.log").exists()

    env.monkeypatch.setenv("PATH", env.empty_path)
    code, _, err = env.run("--force")
    assert code == 1
    assert err == "codex: executável não encontrado no PATH; indique-o com --codex\n"
    assert env.snapshot()["status"] == "absent"


def fnm_install(env, body: str) -> Fake:
    """`codex` no alias `default` do `fnm` em `~/.fnm`, como um link para a versão do Node."""
    base = env.home / ".fnm"
    installation = base / "node-versions" / "v24" / "installation"
    fake = Fake(installation / "bin", body)
    env.created.append(fake)
    (base / "aliases").mkdir()
    (base / "aliases" / "default").symlink_to(installation)
    return fake


def test_codex_from_fnm_is_used_when_path_has_none(env):
    fake = fnm_install(env, "record('argv', sys.argv)\n" + standard())
    env.monkeypatch.setenv("PATH", env.empty_path)
    code, out, err = env.run("--force")
    assert (code, out, err) == (0, "", "")
    assert env.snapshot()["status"] == "ok"
    ((executed, *_),) = fake.records("argv")
    assert executed == str(env.home / ".fnm/aliases/default/bin/codex")


def test_codex_from_fnm_finds_the_node_next_to_it(env):
    fake = fnm_install(env, standard())
    # O `node` falso é o Python: o `codex` só roda se o `env` o achar no `PATH` do filho.
    (fake.path.parent / "node").symlink_to(sys.executable)
    script = fake.path.read_text(encoding="utf-8").split("\n", 1)[1]
    fake.path.write_text("#!/usr/bin/env node\n" + script, encoding="utf-8")
    env.monkeypatch.setenv("PATH", env.empty_path)
    code, _, err = env.run("--force")
    assert (code, err) == (0, "")
    assert env.snapshot()["status"] == "ok"


def test_path_and_explicit_codex_have_priority_over_fnm(env):
    in_fnm = fnm_install(env, standard())
    on_path = env.fake(standard())
    assert env.run("--force")[0] == 0
    assert (len(on_path.records("pid")), in_fnm.records("pid")) == (1, [])

    explicit = env.fake(standard(), on_path=False)
    assert env.run("--force", "--codex", str(explicit.path))[0] == 0
    assert (len(explicit.records("pid")), len(on_path.records("pid"))) == (1, 1)
    assert in_fnm.records("pid") == []


def test_ca15_relative_codex_is_made_absolute(env):
    fake = env.fake(standard(), on_path=False)
    env.monkeypatch.setenv("PATH", env.empty_path)
    code, _, _ = env.run("--force", "--codex", os.path.relpath(fake.path, env.root))
    assert code == 0
    assert env.snapshot()["status"] == "ok"


@pytest.mark.parametrize("kind", ["inexistente", "diretorio", "sem-permissao", "dois-pontos"])
def test_ca15_invalid_codex_is_a_usage_error(env, kind):
    message = "codex: o caminho de --codex não é um executável\n"
    if kind == "inexistente":
        path = env.root / "nao-ha"
    elif kind == "diretorio":
        path = env.root
    elif kind == "sem-permissao":
        fake = env.fake(standard(), on_path=False)
        fake.path.chmod(0o644)
        path = fake.path
    else:
        directory = env.root / "a:b"
        fake = Fake(directory, standard())
        env.created.append(fake)
        path = fake.path
        message = "codex: o diretório de --codex não pode conter ':'\n"
    code, out, err = env.run("--codex", str(path))
    assert (code, out, err) == (2, "", message)
    assert not env.directory.exists()  # nem o diretório, nem `collect.lock`, nem o snapshot
    assert all(not fake.pids() for fake in env.created)


# CA16 ------------------------------------------------------------------------------------


def test_ca16_ok_waiting_and_skipped(env):
    env.fake(standard())
    assert env.run("--force") == (0, "", "")
    assert env.run() == (0, "", "")  # pulada pelo intervalo mínimo
    env.fake(standard(NO_WINDOWS))
    assert env.run("--force") == (0, "", "codex: a resposta não trouxe nenhuma janela de limite\n")


def test_ca16_another_collection_in_progress(env):
    fake = env.fake(standard())
    descriptor = hold_lock(env.directory / "collect.lock")
    try:
        assert env.run("--force") == (0, "", "codex: outra coleta já está em andamento\n")
    finally:
        os.close(descriptor)
    assert fake.pids() == []
    assert not env.snapshot_path.exists()


def test_ca16_absent_with_codex_that_vanished(env):
    fake = env.fake(standard(), on_path=False)
    real = codex_app_server.validate_explicit

    def validate_then_remove(path, cwd):
        valid = real(path, cwd)
        os.unlink(valid)
        return valid

    env.monkeypatch.setattr(codex_app_server, "validate_explicit", validate_then_remove)
    code, out, err = env.run("--force", "--codex", str(fake.path))
    assert (code, out, err) == (1, "", "codex: o caminho de --codex deixou de existir\n")
    assert env.snapshot()["status"] == "absent"


def test_ca16_failed_with_missing_interpreter(env):
    fake = env.fake("", on_path=False)
    fake.path.write_text("#!/nao/existe/node\n")
    code, out, err = env.run("--force", "--codex", str(fake.path))
    assert (code, out) == (1, "")
    assert err == (
        "codex: falha na coleta (process_error): o interpretador do codex (ex.: node) não foi "
        "encontrado\n"
    )
    assert env.snapshot()["failure_reason"] == "process_error"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (ERROR_BODY, "process_error"),
        ("handshake({'rateLimits': None})\nwait_eof()", "schema_drift"),
        ("hang()", "timeout"),
    ],
)
def test_ca16_other_failures(env, body, reason):
    env.monkeypatch.setattr(codex_app_server, "TIMEOUT", 1.0)
    env.fake(body)
    code, out, err = env.run("--force")
    assert (code, out, err) == (1, "", f"codex: falha na coleta ({reason})\n")
    assert env.snapshot()["status"] == "failed"
    assert env.snapshot()["failure_reason"] == reason


def test_ca16_internal_error_during_conversion(env):
    env.fake(standard())

    def broken(*_args, **_kwargs):
        raise RuntimeError(SECRET)

    env.monkeypatch.setattr(codex.codex_cli, "build_result", broken)
    code, out, err = env.run("--force")
    assert (code, out, err) == (1, "", "codex: falha na coleta (internal_error)\n")
    assert env.snapshot()["failure_reason"] == "internal_error"


def test_ca16_state_directory_unusable(env):
    env.xdg.write_text("não é diretório")
    env.fake(standard())
    code, out, err = env.run("--force")
    assert (code, out) == (1, "")
    # Com o estado inacessível, a avaliação dos alertas também avisa (#17, CA2).
    assert err == (
        "codex: não foi possível acessar o estado do METREO\n"
        "alertas: limiar de ritmo ignorado (unreadable); "
        'veja "Recuperação de estado local" no README\n'
        "alertas: franquias não avaliados (unreadable)\n"
        "alertas: incidentes não avaliados (unreadable)\n"
        # E a preferência das notificações também não pode ser lida (#68, CA10).
        "alertas: notificações não enviadas, preferência indisponível (unreadable); "
        'veja "Recuperação de estado local" no README\n'
    )


def test_ca16_unknown_option():
    assert main(["codex", "collect", "--desconhecida"]) == 2


# CA17 ------------------------------------------------------------------------------------


def test_ca17_last_valid_reading_survives_each_failure(env):
    env.monkeypatch.setattr(codex_app_server, "TIMEOUT", 1.0)
    env.fake(standard())
    assert env.run("--force")[0] == 0
    first = env.snapshot()
    values = {(m["window"], m["remaining_percent"], m["observed_at"]) for m in first["metrics"]}

    failures = [
        ("hang()", "timeout"),
        (ERROR_BODY, "process_error"),
        ("handshake({'rateLimits': None})\nwait_eof()", "schema_drift"),
    ]
    last_attempt = first["last_attempt_at"]
    for body, reason in failures:
        env.fake(body)
        assert env.run("--force")[0] == 1
        current = env.snapshot()
        assert current["status"] == "failed" and current["failure_reason"] == reason
        assert current["last_success_at"] == first["last_success_at"]
        assert current["last_attempt_at"] > last_attempt
        last_attempt = current["last_attempt_at"]
        assert {
            (m["window"], m["remaining_percent"], m["observed_at"]) for m in current["metrics"]
        } == values
        assert {m["availability"] for m in current["metrics"]} == {"unavailable"}

    env.monkeypatch.setenv("PATH", env.empty_path)
    assert env.run("--force")[0] == 1
    absent = env.snapshot()
    assert absent["status"] == "absent" and absent["failure_reason"] is None
    assert {m["remaining_percent"] for m in absent["metrics"]} == {75.0, 90.0}

    env.monkeypatch.setenv("PATH", env.path_env)
    only_5h = rate_result(
        rateLimitsByLimitId={"codex": limit(rate_result()["rateLimits"]["primary"], None)}
    )
    env.fake(standard(only_5h))
    assert env.run("--force")[0] == 0
    final = env.snapshot()
    assert final["status"] == "ok" and final["failure_reason"] is None
    by_window = {m["window"]: m["availability"] for m in final["metrics"]}
    assert by_window == {"5h": "available", "7d": "unavailable"}


# CA18 ------------------------------------------------------------------------------------


def collect_at(fake: Fake, moment: datetime, *, force: bool = False) -> bool:
    """Roda a coleta no instante dado; devolve se o app-server foi iniciado."""
    before = len(fake.records("pid"))
    codex.collect(None, force, now=lambda: moment)
    return len(fake.records("pid")) > before


def skip_at(env: CodexEnv, moment: datetime, codex_path: str | None = None) -> tuple[int, str, str]:
    """Chamada sem `--force` no instante dado; devolve código, stdout e stderr."""
    env.capsys.readouterr()
    code = codex.collect(codex_path, False, now=lambda: moment)
    captured = env.capsys.readouterr()
    return code, captured.out, captured.err


def skipped_after_failure(reason: str) -> tuple[int, str, str]:
    message = f"codex: coleta pulada: a última tentativa falhou ({reason})"
    return 1, "", f"{message}; use --force para tentar de novo\n"


SKIPPED_AFTER_ABSENT = (
    1,
    "",
    "codex: coleta pulada: o harness não foi encontrado na última tentativa; "
    "use --force para tentar de novo\n",
)


@pytest.mark.parametrize(
    ("body", "skip_until", "interval"),
    [
        (standard(), 29, 30),
        (standard(NO_WINDOWS), 29, 30),
        (ERROR_BODY, 119, 120),
    ],
    ids=["ok", "waiting", "failed"],
)
def test_ca18_minimum_interval(env, body, skip_until, interval):
    fake = env.fake(body)
    assert collect_at(fake, T0, force=True)
    stored = env.snapshot_path.read_bytes()
    reason = env.snapshot()["failure_reason"]
    expected = (0, "", "") if reason is None else skipped_after_failure(reason)
    started = len(fake.records("pid"))
    assert skip_at(env, T0) == expected  # diferença 0
    assert skip_at(env, T0 + timedelta(seconds=skip_until)) == expected
    # `--codex` válido não fura o intervalo.
    assert skip_at(env, T0, str(fake.path)) == expected
    assert len(fake.records("pid")) == started
    assert env.snapshot_path.read_bytes() == stored
    assert collect_at(fake, T0 + timedelta(seconds=interval))


def test_ca18_interval_after_absent(env):
    fake = env.fake(standard(), on_path=False)
    env.monkeypatch.setenv("PATH", env.empty_path)
    codex.collect(None, True, now=lambda: T0)
    assert env.snapshot()["status"] == "absent"
    stored = env.snapshot_path.read_bytes()
    env.monkeypatch.setenv("PATH", str(fake.path.parent))
    assert skip_at(env, T0) == SKIPPED_AFTER_ABSENT
    assert skip_at(env, T0 + timedelta(seconds=29), str(fake.path)) == SKIPPED_AFTER_ABSENT
    assert fake.pids() == []
    assert env.snapshot_path.read_bytes() == stored
    assert collect_at(fake, T0 + timedelta(seconds=30))


def test_ca18_force_after_absent_collects_with_explicit_path(env):
    fake = env.fake(standard(), on_path=False)
    env.monkeypatch.setenv("PATH", env.empty_path)
    codex.collect(None, True, now=lambda: T0)
    assert codex.collect(str(fake.path), True, now=lambda: T0) == 0
    assert env.snapshot()["status"] == "ok"


def test_ca18_future_last_attempt_and_force(env):
    fake = env.fake(standard())
    assert collect_at(fake, T0, force=True)
    assert collect_at(fake, T0 - timedelta(seconds=10))  # `last_attempt_at` no futuro
    assert collect_at(fake, T0 - timedelta(seconds=5), force=True)


# CA19 ------------------------------------------------------------------------------------


def test_ca19_busy_collect_lock_exits_fast(env):
    fake = env.fake(standard())
    descriptor = hold_lock(env.directory / "collect.lock")
    try:
        started = time.monotonic()
        code, _, _ = env.run("--force")
        assert time.monotonic() - started < 1
    finally:
        os.close(descriptor)
    assert code == 0 and fake.pids() == [] and not env.snapshot_path.exists()


def test_ca12_after_a_server_that_never_reads_the_next_collection_gets_the_lock(env):
    env.monkeypatch.setattr(codex_app_server, "TIMEOUT", 1.0)
    env.fake("send({'method': 'x', 'id': 'a' * 524288})\nhang()")
    started = time.monotonic()
    assert env.run("--force") == (1, "", "codex: falha na coleta (timeout)\n")
    assert time.monotonic() - started < 1.0 + 3
    descriptor = os.open(env.directory / "collect.lock", os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)  # livre: não levanta
    finally:
        os.close(descriptor)
    fake = env.fake(standard())
    assert env.run("--force") == (0, "", "")
    assert len(fake.records("pid")) == 2


def test_ca19_snapshot_lock_busy_in_step_2(env):
    assert codex.LOCK_SECONDS == 5.0
    env.monkeypatch.setattr(codex, "LOCK_SECONDS", 0.3)
    fake = env.fake(standard())
    descriptor = hold_lock(env.directory / "snapshot.lock")
    try:
        code, _, err = env.run("--force")
    finally:
        os.close(descriptor)
    assert (code, err) == (1, "codex: não foi possível acessar o estado do METREO\n")
    assert fake.pids() == []


HOLDER = (
    "import fcntl, os, sys, time\n"
    "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
    "fcntl.flock(fd, fcntl.LOCK_EX)\n"
    "open(sys.argv[2], 'w').close()\n"
    "time.sleep(float(sys.argv[3]))\n"
)


def test_ca19_lock_released_during_query_and_busy_in_step_6(env):
    env.monkeypatch.setattr(codex, "LOCK_SECONDS", 0.3)
    marker = env.root / "holder-ready"
    body = (
        "holder = subprocess.Popen([sys.executable, '-I', '-c', "
        f"{HOLDER!r}, os.path.join(os.getcwd(), 'snapshot.lock'), {str(marker)!r}, '3'], "
        "start_new_session=True)\n"
        "record('holder', holder.pid)\n"
        f"while not os.path.exists({str(marker)!r}):\n    time.sleep(0.01)\n" + standard()
    )
    fake = env.fake(body)
    try:
        code, _, err = env.run("--force")
        assert marker.exists()  # outro processo obteve `snapshot.lock` durante a consulta
        assert (code, err) == (1, "codex: não foi possível acessar o estado do METREO\n")
        assert not env.snapshot_path.exists()
    finally:
        kill_all(fake.records("holder"))


def test_ca19_two_simultaneous_collections_start_one_app_server(env):
    fake = env.fake("time.sleep(1.0)\n" + standard())
    first, second = env.spawn("--force"), env.spawn("--force")
    results = [p.communicate(timeout=20) for p in (first, second)]
    assert (first.returncode, second.returncode) == (0, 0)
    assert len(fake.records("pid")) == 1
    messages = sorted(err.decode() for _, err in results)
    assert messages == ["", "codex: outra coleta já está em andamento\n"]


# CA20 ------------------------------------------------------------------------------------

CORRUPT = (
    "codex: codex_cli/snapshot.json está corrompido ou é de outra versão e foi preservado; "
    'veja "Recuperação de estado local" no README\n'
)


@pytest.mark.parametrize(
    "content",
    ["corrompido", "versao-desconhecida", "outro-harness"],
)
def test_ca20_unreadable_snapshot_is_preserved(env, content):
    fake = env.fake(standard())
    assert env.run("--force")[0] == 0
    data = env.snapshot()
    if content == "corrompido":
        replacement = b"{corrompido"
    elif content == "versao-desconhecida":
        replacement = json.dumps(data | {"schema_version": 99}).encode()
    else:
        replacement = json.dumps(data | {"harness": "claude_code", "metrics": []}).encode()
    env.snapshot_path.write_bytes(replacement)
    queries = fake.pids()
    assert env.run("--force") == (1, "", CORRUPT)
    assert fake.pids() == queries
    assert env.snapshot_path.read_bytes() == replacement


def test_ca20_snapshot_corrupted_during_the_query_is_preserved(env):
    fake = env.fake("open('snapshot.json', 'w').write('{quebrado')\n" + standard())
    assert env.run("--force") == (1, "", CORRUPT)
    assert fake.pids() != []
    assert env.snapshot_path.read_bytes() == b"{quebrado"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignora a permissão de leitura")
def test_ca20_unreadable_file_exits_1_without_writing(env):
    env.fake(standard())
    assert env.run("--force")[0] == 0
    before = env.snapshot_path.read_bytes()
    env.snapshot_path.chmod(0o000)
    try:
        code, _, err = env.run("--force")
    finally:
        env.snapshot_path.chmod(0o600)
    assert (code, err) == (1, "codex: não foi possível acessar o estado do METREO\n")
    assert env.snapshot_path.read_bytes() == before


def test_ca20_permissions_with_open_umask_and_leftovers_removed(env):
    env.fake(standard())
    previous = os.umask(0)
    try:
        env.directory.mkdir(parents=True)
        os.chmod(env.directory, 0o777)
        leftover = env.directory / ".metreo-tmp-execucao-morta"
        leftover.write_text("sobra")
        assert env.run("--force")[0] == 0
    finally:
        os.umask(previous)
    assert env.directory.stat().st_mode & 0o777 == 0o700
    assert env.snapshot_path.stat().st_mode & 0o777 == 0o600
    assert not leftover.exists()


# CA22 ------------------------------------------------------------------------------------


def test_ca22_claude_state_is_untouched(env):
    claude = env.xdg / "metreo" / "claude_code"
    claude.mkdir(parents=True)
    for name in ("capture.json", "install.json", "capture.lock"):
        (claude / name).write_text(f"conteúdo de {name}")
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in claude.iterdir()}

    env.fake(standard())
    assert env.run("--force")[0] == 0
    env.fake(ERROR_BODY)
    assert env.run("--force")[0] == 1
    env.monkeypatch.setenv("PATH", env.empty_path)
    assert env.run("--force")[0] == 1

    after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in claude.iterdir()}
    assert after == before

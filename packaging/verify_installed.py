"""Verificações do pacote instalado, rodadas dentro do contêiner (ADR 0010).

Rodado pelo `/usr/bin/python3` com um usuário comum, só com a biblioteca padrão. O
`verify-deb.sh` instala, atualiza e remove o pacote como root e chama um passo por vez.
`HOME` e `XDG_STATE_HOME` vêm de quem chama.
"""

import fcntl
import hashlib
import json
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
from pathlib import Path

METREO = "/usr/bin/metreo"
PYTHON = "/usr/lib/metreo/bin/python"
CHECKOUT_PYTHON = "/home/antigo/metreo/.venv/bin/python"
PREVIOUS = "cat; echo erro-do-anterior >&2; exit 3"
CARDS = ("1 Claude Code", "2 Codex CLI", "3 Antigravity", "4 OpenCode Go")
_ANSI = re.compile(rb"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-Z\\-_])")


def check(condition: object, message: str) -> None:
    if not condition:
        sys.exit(f"FALHOU: {message}")


def run(arguments: list[str], **options) -> subprocess.CompletedProcess:
    options.setdefault("capture_output", True)
    options.setdefault("timeout", 60)
    return subprocess.run(arguments, check=False, **options)


def metreo(*arguments: str, **options) -> subprocess.CompletedProcess:
    return run([METREO, *arguments], **options)


def expect_success(result: subprocess.CompletedProcess) -> bytes:
    check(
        result.returncode == 0 and b"Traceback" not in result.stderr,
        f"{result.args} saiu com {result.returncode}: {result.stderr.decode(errors='replace')}",
    )
    return result.stdout


def settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def statusline_command() -> str:
    return json.loads(settings_path().read_text())["statusLine"]["command"]


def install_capture(previous: str | None) -> str:
    settings_path().parent.mkdir(parents=True, exist_ok=True)
    settings = {} if previous is None else {"statusLine": {"type": "command", "command": previous}}
    settings_path().write_text(json.dumps(settings))
    expect_success(metreo("claude", "install"))
    return statusline_command()


# --- CA5 a CA9 --------------------------------------------------------------


def ca5_comando_e_versao(version: str) -> None:
    found = run(["/bin/sh", "-c", "command -v metreo"])
    check(found.stdout.decode().strip() == METREO, f"command -v metreo: {found.stdout!r}")
    expected = f"metreo {version}\n".encode()
    check(expect_success(metreo("--version")) == expected, "versão inesperada")
    with tempfile.TemporaryDirectory() as fake:
        Path(fake, "metreo.py").write_text("raise SystemExit('metreo falso')\n")
        shadowed = run(["metreo", "--version"], cwd=fake, env=os.environ | {"PYTHONPATH": fake})
        check(expect_success(shadowed) == expected, "o metreo.py falso mudou a resposta")


def ca6_consultas_sem_rede_e_sem_estado() -> None:
    check(not Path(os.environ["XDG_STATE_HOME"], "metreo").exists(), "já havia estado")
    expect_success(metreo("status"))
    expect_success(metreo("status", "--statusline"))
    document = json.loads(expect_success(metreo("status", "--json")))
    check(document["format_version"] == 1, "format_version diferente de 1")
    expect_success(metreo("alerts"))


def ca7_tui_num_pseudo_terminal() -> None:
    pid, terminal = pty.fork()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 60, 160, 0, 0))
        os.execve(METREO, ["metreo", "tui"], os.environ | {"TERM": "xterm-256color"})
    screen = b""
    sent = False
    status = None
    deadline = time.monotonic() + 60
    while status is None and time.monotonic() < deadline:
        if select.select([terminal], [], [], 0.2)[0]:
            try:
                screen += os.read(terminal, 65536)
            except OSError:
                time.sleep(0.1)
        text = _ANSI.sub(b"", screen).decode(errors="replace")
        if not sent and all(card in text for card in CARDS):
            os.write(terminal, b"q")
            sent = True
        finished, code = os.waitpid(pid, os.WNOHANG)
        if finished:
            status = os.waitstatus_to_exitcode(code)
    if status is None:
        os.kill(pid, signal.SIGKILL)
    os.close(terminal)
    check(sent, f"a TUI não desenhou os quatro harnesses: {screen[-2000:]!r}")
    check(status == 0, f"a TUI não saiu com 0 depois de `q`: {status}")


def ca8_indicador_sem_gi() -> None:
    check(run(["/usr/bin/python3", "-I", "-c", "import gi"]).returncode != 0, "há um `gi`")
    result = metreo("indicator")
    error = result.stderr.decode(errors="replace")
    check(result.returncode == 1, f"indicator saiu com {result.returncode}: {error}")
    check("o módulo `gi` (PyGObject) não está instalado" in error, f"mensagem: {error}")
    check("sudo apt install python3-gi gir1.2-ayatanaappindicator3-0.1" in error, error)
    check("Traceback" not in error, error)


def ca8_python_do_indicador() -> None:
    """Com um `gi` falso, posto pelo `verify-deb.sh`, que anota o `argv` do indicador."""
    record = Path.home() / "indicator-argv.json"
    record.unlink(missing_ok=True)
    check(metreo("indicator").returncode == 1, "o `gi` falso devia encerrar o indicador")
    arguments = json.loads(record.read_text())
    check(arguments[0].startswith("/usr/lib/metreo/"), f"entrada: {arguments}")
    check(arguments[1:] == ["--python", PYTHON], f"argumentos do indicador: {arguments}")


def ca9_instalacao_da_captura() -> None:
    installed = install_capture(PREVIOUS)
    check(f"'{PYTHON}' -I -m metreo claude statusline" in installed, f"comando: {installed}")
    check(PREVIOUS in installed, "o comando anterior se perdeu")

    # A mesma captura instalada antes pelo `.venv` de um checkout.
    settings = json.loads(settings_path().read_text())
    settings["statusLine"]["command"] = installed.replace(PYTHON, CHECKOUT_PYTHON)
    settings_path().write_text(json.dumps(settings))
    expect_success(metreo("claude", "install"))
    check(statusline_command() == installed, "a reinstalação mudou mais que o Python")


# --- CA10 e CA11 ------------------------------------------------------------


def seed(kind: str) -> None:
    """Instala a captura e deixa estado em disco. `kind`: `com-anterior` ou `sozinho`."""
    command = install_capture(PREVIOUS if kind == "com-anterior" else None)
    run(["/bin/sh", "-c", command], input=b'{"session_id": "verificacao"}')
    state = Path(os.environ["XDG_STATE_HOME"], "metreo")
    (state / "marca").write_bytes(b"estado do usuario\n")


def fingerprint() -> None:
    """Imprime o resumo do estado do METREO e do `settings.json`."""
    state = Path(os.environ["XDG_STATE_HOME"], "metreo")
    files = sorted(path for path in state.rglob("*") if path.is_file())
    check(files, "não há estado para comparar")
    for path in [*files, settings_path()]:
        print(hashlib.sha256(path.read_bytes()).hexdigest(), path)


def ca10_versao_instalada(version: str) -> None:
    check(expect_success(metreo("--version")) == f"metreo {version}\n".encode(), "versão")
    check(os.access(PYTHON, os.X_OK), f"{PYTHON} sumiu")
    check(f"'{PYTHON}'" in statusline_command(), "o settings.json não aponta para o pacote")


def ca11_statusline_depois_da_remocao(kind: str) -> None:
    payload = b'{"session_id": "verificacao", "enchimento": "' + b"x" * 262144 + b'"}\n'
    installed = run(["/bin/sh", "-c", statusline_command()], input=payload)
    got = (installed.returncode, installed.stdout, installed.stderr)
    if kind == "com-anterior":
        alone = run(["/bin/sh", "-c", PREVIOUS], input=payload)
        expected = (alone.returncode, alone.stdout, alone.stderr)
        check(alone.stdout == payload, "o comando anterior sozinho não devolveu a entrada")
    else:
        expected = (0, b"", b"")
    check(got == expected, f"statusline depois da remoção: {got[0]}, {got[2][:500]!r}")


STEPS = {
    function.__name__: function
    for function in (
        ca5_comando_e_versao,
        ca6_consultas_sem_rede_e_sem_estado,
        ca7_tui_num_pseudo_terminal,
        ca8_indicador_sem_gi,
        ca8_python_do_indicador,
        ca9_instalacao_da_captura,
        seed,
        fingerprint,
        ca10_versao_instalada,
        ca11_statusline_depois_da_remocao,
    )
}


if __name__ == "__main__":
    STEPS[sys.argv[1]](*sys.argv[2:])

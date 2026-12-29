"""Comandos `metreo claude` e leitura do estado em disco (SPEC-5, issue #86)."""

import json
import os
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from metreo.collectors import claude_code, claude_settings, claude_usage
from metreo.collectors.claude_settings import Refusal
from metreo.collectors.claude_usage import ClaudeAbsent, ClaudeFailure, ClaudeInterrupted
from metreo.core.merge import CollectionResult, merge_snapshot
from metreo.core.snapshot import FailureReason, Harness
from metreo.interfaces.cli.signals import Interrupt, Signals
from metreo.storage import files
from metreo.storage.records import CorruptState as CorruptSnapshot
from metreo.storage.snapshots import load_snapshot_strict, save_snapshot

LOCK_SECONDS = 5.0
CAPTURE_LOCK_SECONDS = 0.2
_PROBE_SECONDS = 10
_REGISTRY_VERSION = 1
INTERVAL = timedelta(seconds=90)
INTERVAL_AFTER_FAILURE = timedelta(seconds=300)

_STATE_ERROR = "claude: não foi possível acessar o estado do METREO"
_INTERNAL_ERROR = "claude: erro interno do METREO"
_CORRUPT_SNAPSHOT = (
    "claude: claude_code/snapshot.json está corrompido ou é de outra versão e foi preservado; "
    'veja "Recuperação de estado local" no README'
)
_CORRUPT_REGISTRY = "claude: o install.json do METREO está corrompido ou é de outra versão"
_NOT_FOUND = "claude: executável do Claude Code não encontrado"


class CorruptRegistry(ValueError):
    """`install.json` ilegível como registro, ou de versão desconhecida."""


def config_dir() -> str:
    """`$CLAUDE_CONFIG_DIR`, ou `~/.claude`, absoluto e resolvido."""
    value = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.realpath(value)


def _claude_dir(state: Path) -> Path:
    return state / "claude_code"


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _read_registry(state: Path) -> str | None:
    """Diretório de configuração registrado, ou `None` sem registro."""
    data = _read(_claude_dir(state) / "install.json")
    if data is None:
        return None
    try:
        document = json.loads(data.decode("utf-8"))
        version, registered = document["version"], document["config_dir"]
    except ValueError, KeyError, TypeError, RecursionError:
        raise CorruptRegistry from None
    if type(version) is not int or version != _REGISTRY_VERSION or not isinstance(registered, str):
        raise CorruptRegistry
    return registered


def _write_registry(state: Path, config: str) -> None:
    document = {"version": _REGISTRY_VERSION, "config_dir": config}
    files.write_atomic(_claude_dir(state) / "install.json", json.dumps(document).encode("ascii"))


def _forget(state: Path, name: str) -> None:
    (_claude_dir(state) / name).unlink(missing_ok=True)


def _forget_readings(state: Path) -> None:
    """Apaga a captura e o snapshot derivado dela."""
    _forget(state, "capture.json")
    _forget(state, "snapshot.json")


def _is_complete_command(command: str) -> bool:
    # O texto vai só por stdin: argumentos são visíveis na lista de processos.
    try:
        result = subprocess.run(
            ["/bin/sh", "-n"],
            input=command.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_PROBE_SECONDS,
            check=False,
        )
    except OSError, UnicodeError, subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def _probe(arguments: Sequence[str]) -> None:
    try:
        result = subprocess.run(
            arguments,
            input=b"",
            capture_output=True,
            timeout=_PROBE_SECONDS,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        result = None
    if result is None or result.returncode != 0:
        raise Refusal(f"a verificação de {Path(arguments[0]).name} falhou")


def _check_path(path: str) -> None:
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        raise Refusal("há um caminho que não é UTF-8") from None
    if any(unicodedata.category(char) == "Cc" for char in path):
        raise Refusal("há um caminho com caractere de controle")


class _SettingsFile:
    """`settings.json` do perfil; um link simbólico é seguido até o destino real."""

    def __init__(self, config: str) -> None:
        self.path = Path(os.path.realpath(os.path.join(config, "settings.json")))
        self.data = _read(self.path)
        self.settings = None if self.data is None else claude_settings.load_settings(self.data)

    def installed(self) -> claude_settings.InstalledCommand | None:
        return claude_settings.installed_command(self.settings, _is_complete_command)

    def check_unchanged(self) -> None:
        if _read(self.path) != self.data:
            raise Refusal("o settings.json mudou durante a operação; tente de novo")

    def write(self, settings: dict, before_replace=None) -> None:
        mode = 0o600 if self.data is None else stat.S_IMODE(self.path.stat().st_mode)

        def check() -> None:
            self.check_unchanged()
            if before_replace is not None:
                before_replace()

        files.write_atomic(
            self.path,
            claude_settings.dump_settings(settings),
            mode=mode,
            before_replace=check,
        )

    def remove_leftovers(self) -> None:
        if self.path.parent.is_dir():
            files.remove_leftovers(self.path.parent)


@contextmanager
def _locks(config: str | None, states: Sequence[Path], required: Path | None) -> Iterator[None]:
    """Perfil, depois instalação e captura de cada estado, em ordem de caminho.

    Um estado que não é o de destino, não existe e não pode ser criado (arquivo copiado de
    outra máquina) é ignorado: não há nele o que proteger nem apagar.
    """
    deadline = time.monotonic() + LOCK_SECONDS
    ordered = []
    resolved_states = {Path(os.path.realpath(state)) for state in states}
    resolved_required = None if required is None else Path(os.path.realpath(required))
    for state in sorted(resolved_states, key=str):
        try:
            files.ensure_private_dir(state)
            files.ensure_private_dir(_claude_dir(state))
        except OSError:
            if state == resolved_required or _claude_dir(state).exists():
                raise
            continue
        ordered.append(_claude_dir(state))
    paths = [] if config is None else [Path(config)]
    paths += [directory / "install.lock" for directory in ordered]
    paths += [directory / "capture.lock" for directory in ordered]

    held = []
    try:
        for path in paths:
            lock = files.locked(path, deadline)
            lock.__enter__()
            held.append(lock)
        yield
    finally:
        for lock in reversed(held):
            lock.__exit__(None, None, None)


def _released(profile: str) -> bool:
    """Um perfil registrado está livre se não tem mais comando do METREO."""
    try:
        settings = _SettingsFile(profile).settings
    except OSError, Refusal:
        return False
    return claude_settings.MARKER not in (claude_settings.current_command(settings) or "")


def _load_capture(state: Path) -> claude_code.CaptureState | None:
    """A captura gravada; corrompida, é como se não houvesse."""
    data = _read(_claude_dir(state) / "capture.json")
    try:
        return None if data is None else claude_code.parse_state(data)
    except claude_code.CorruptState:
        return None


def _captured_elsewhere(state: Path, config: str) -> bool:
    if _read(_claude_dir(state) / "capture.json") is None:
        return False
    capture = _load_capture(state)
    return capture is None or capture.config_dir != config


def _registry_needs_write(target: Path, config: str) -> tuple[bool, bool]:
    """Devolve (gravar o registro, apagar a captura do perfil anterior)."""
    try:
        registered = _read_registry(target)
    except CorruptRegistry:
        raise Refusal(
            "o install.json do METREO está corrompido ou é de uma versão desconhecida; "
            "apague-o só depois de confirmar que nenhum outro perfil usa o METREO"
        ) from None
    if registered is None:
        # Sem registro, a consulta de uso pode ter gravado a leitura de outro perfil.
        return True, _captured_elsewhere(target, config)
    if registered == config:
        return False, False
    if not _released(registered):
        raise Refusal(
            "a captura já está instalada em outro perfil do Claude Code; "
            "rode `metreo claude uninstall` nele primeiro"
        )
    return True, True


def _install() -> list[str]:
    config = config_dir()
    target = files.state_dir()
    python = sys.executable
    if not os.path.isdir(config):
        raise Refusal("o diretório de configuração do Claude Code não existe")
    for path in (python, config, str(target)):
        _check_path(path)
    _probe([python, "-I", "-m", "metreo", "--version"])
    _probe(["/usr/bin/tee", "-p", "/dev/null"])
    _probe(["/usr/bin/timeout", "-s", "KILL", "1", "/bin/true"])

    before = _SettingsFile(config).installed()
    old = None if before is None else Path(before.state_dir)
    with _locks(config, [target] if old is None else [target, old], target):
        settings = _SettingsFile(config)
        installed = settings.installed()
        if (None if installed is None else Path(installed.state_dir)) != old:
            raise Refusal("o settings.json mudou durante a operação; tente de novo")
        register, discard_capture = _registry_needs_write(target, config)
        planned = claude_settings.plan_install(
            settings.settings, python, config, str(target), _is_complete_command
        )

        def record() -> None:
            if discard_capture:
                _forget_readings(target)
            if register:
                _write_registry(target, config)

        settings.remove_leftovers()
        if planned is None:
            record()
        else:
            settings.write(planned, before_replace=record)

        if old is not None and os.path.realpath(old) != os.path.realpath(target):
            try:
                if _read_registry(old) == config:
                    _forget_readings(old)
                    _forget(old, "install.json")
            except OSError, CorruptRegistry:
                pass

    warnings = []
    if (settings.settings or {}).get("disableAllHooks"):
        warnings.append("disableAllHooks está ativo: a statusline não vai rodar")
    return warnings


def _uninstall() -> tuple[list[str], bool]:
    """Devolve os avisos e se removeu o comando ou apagou o registro deste perfil."""
    config = config_dir()
    current_state = files.state_dir()
    exists = os.path.isdir(config)
    before = _SettingsFile(config).installed() if exists else None
    state = current_state if before is None else Path(before.state_dir)

    warnings = []
    required = state if before is None else None
    with _locks(config if exists else None, [state], required):
        removed = None
        changed = False
        if exists:
            settings = _SettingsFile(config)
            removed = settings.installed()
            if (current_state if removed is None else Path(removed.state_dir)) != state:
                raise Refusal("o settings.json mudou durante a operação; tente de novo")
            planned = claude_settings.plan_uninstall(settings.settings, _is_complete_command)
            settings.remove_leftovers()
            if planned is not None:
                settings.write(planned)
                changed = True

        if removed is not None and os.path.realpath(removed.config_dir) != config:
            warnings.append(
                "o comando removido era de outro perfil (arquivo copiado ou compartilhado); "
                "ele pode ter perdido a captura, e `metreo claude uninstall` nele limpa as sobras"
            )
        try:
            registered = _read_registry(state)
        except OSError, CorruptRegistry:
            warnings.append("o install.json do METREO está ilegível e foi mantido")
        else:
            if registered == config:
                _forget_readings(state)
                _forget(state, "install.json")
                changed = True
                if removed is None:
                    warnings.append(
                        "o comando atual da statusline não é do METREO; ele pode estar "
                        "encadeado em outro lugar (um wrapper, por exemplo), sem gravar nada"
                    )
    return warnings, changed


def _run(action: Callable[[], tuple[list[str], str]]) -> int:
    """Roda a ação, que devolve os avisos e a frase final, e traduz o que ela levantar."""
    # Nenhuma mensagem inclui o texto da exceção: ele pode citar o settings.json.
    try:
        warnings, done = action()
    except Refusal as refusal:
        return _fail(str(refusal))
    except files.LockTimeout:
        return _fail("outra operação do METREO está em andamento")
    except PermissionError:
        return _fail(
            "sem permissão para acessar a configuração do Claude Code ou o estado do METREO; "
            "confira as permissões e tente de novo"
        )
    except FileNotFoundError:
        return _fail(
            "um arquivo ou diretório necessário não existe; "
            "confira se o settings.json é um link simbólico quebrado"
        )
    except IsADirectoryError:
        return _fail(
            "há um diretório no lugar do settings.json ou de um arquivo de estado do METREO; "
            "corrija-o e tente de novo"
        )
    except OSError:
        return _fail(
            "erro do sistema de arquivos; confira o espaço em disco e o acesso à configuração "
            "do Claude Code e ao estado do METREO"
        )
    except Exception:
        return _fail("erro interno do METREO")
    for warning in warnings:
        print(f"metreo: aviso: {warning}", file=sys.stderr)
    print(done)
    return 0


def _fail(message: str) -> int:
    print(f"metreo: {message}", file=sys.stderr)
    return 1


def install() -> int:
    return _run(lambda: (_install(), "Captura da statusline do Claude Code instalada."))


def uninstall() -> int:
    def action() -> tuple[list[str], str]:
        warnings, changed = _uninstall()
        if changed:
            return warnings, "Captura da statusline do Claude Code desinstalada."
        return warnings, (
            "Não havia captura da statusline do Claude Code para desinstalar neste perfil."
        )

    return _run(action)


def statusline(config: str, state: str) -> int:
    """Lê a cópia do stdin e captura. Nunca escreve em stdout nem falha."""
    started_at = datetime.now(UTC)
    try:
        _capture(sys.stdin.buffer.read(), os.path.realpath(config), Path(state), started_at)
    except Exception:
        pass
    return 0


def _capture(data: bytes, config: str, state: Path, started_at: datetime) -> None:
    directory = _claude_dir(state)
    if not data or config_dir() != config or not directory.is_dir():
        return
    deadline = time.monotonic() + CAPTURE_LOCK_SECONDS
    with files.locked(directory / "capture.lock", deadline):
        if _read_registry(state) != config:
            return
        files.ensure_private_dir(state)
        files.ensure_private_dir(directory)
        files.remove_leftovers(directory)
        path = directory / "capture.json"
        capture = _load_capture(state)
        updated = claude_code.apply_capture(capture, data, config, started_at, datetime.now(UTC))
        if updated is not None:
            files.write_atomic(path, claude_code.dump_state(updated))
            _update_snapshot(directory, updated, deadline)


def _update_snapshot(
    directory: Path,
    capture: claude_code.CaptureState,
    deadline: float,
    *,
    only_new_status: bool = False,
) -> None:
    """Combina a captura com o snapshot anterior. Chame já com `capture.lock` (nessa ordem).

    Um snapshot corrompido levanta antes de qualquer gravação e fica intacto.
    """
    path = directory / "snapshot.json"
    with files.locked(directory / "snapshot.lock", deadline):
        previous = load_snapshot_strict(path, Harness.CLAUDE_CODE)
        now = datetime.now(UTC)
        generation = 0 if previous is None else previous.generation
        result = claude_code.build_result(capture, True, now, generation)
        merged = merge_snapshot(previous, result, now)
        if only_new_status and previous is not None and merged.status is previous.status:
            return
        if merged is not previous:
            save_snapshot(path, merged)


def captured_result(now: datetime | None = None, generation: int = 0) -> CollectionResult:
    """Converte a última captura num resultado de coleta, sem alterar nada em disco."""
    now = now or datetime.now(UTC)
    state = files.state_dir()
    present = shutil.which("claude") is not None or os.path.isdir(config_dir())
    capture = None
    failure = None
    if present:
        try:
            registered = _read_registry(state)
            if registered is not None:
                data = _read(_claude_dir(state) / "capture.json")
                if data is not None:
                    capture = claude_code.parse_state(data)
                    if capture.config_dir != registered:
                        capture = None
        except OSError:
            failure = FailureReason.INTERNAL_ERROR
        except CorruptRegistry, claude_code.CorruptState:
            failure = FailureReason.INVALID_RESPONSE
    return claude_code.build_result(capture, present, now, generation, read_failure=failure)


def _profile(state: Path) -> tuple[str | None, str]:
    """O perfil registrado e o que vale: ele, ou o do ambiente sem registro."""
    registered = _read_registry(state)
    return registered, registered or config_dir()


def _say(message: str) -> None:
    print(message, file=sys.stderr)


def collect(force: bool = False) -> int:
    """`metreo claude collect`: consulta o uso uma vez e grava. Devolve o código de saída."""
    signals = Signals()
    try:
        signals.install()
        return _collect(force, signals)
    except Interrupt as interrupt:
        _say("claude: consulta interrompida")
        return 128 + interrupt.signum
    except CorruptRegistry:
        _say(_CORRUPT_REGISTRY)
        return 1
    except CorruptSnapshot:
        _say(_CORRUPT_SNAPSHOT)
        return 1
    except OSError:
        _say(_STATE_ERROR)
        return 1
    except Exception:
        _say(_INTERNAL_ERROR)
        return 1
    finally:
        signals.restore()


def _collect(force: bool, signals: Signals) -> int:
    state = files.state_dir()
    directory = _claude_dir(state)
    files.ensure_private_dir(state)
    files.ensure_private_dir(directory)
    with ExitStack() as stack:
        try:
            stack.enter_context(files.locked(directory / "collect.lock", time.monotonic()))
        except files.LockTimeout:
            _say("claude: outra consulta já está em andamento")
            return 0
        return _single_flight(state, force, signals)


@contextmanager
def _capture_lock(directory: Path) -> Iterator[float]:
    """Só na leitura e na gravação: a statusline espera muito pouco por esta trava."""
    deadline = time.monotonic() + LOCK_SECONDS
    with files.locked(directory / "capture.lock", deadline):
        yield deadline


def _single_flight(state: Path, force: bool, signals: Signals) -> int:
    directory = _claude_dir(state)
    profile = _profile(state)
    with _capture_lock(directory) as deadline:
        capture = _load_capture(state)
        usage = None
        if capture is not None and capture.config_dir == profile[1]:
            usage = capture.usage
        if not force and usage is not None:
            interval = INTERVAL_AFTER_FAILURE if usage.failed else INTERVAL
            if timedelta(0) <= datetime.now(UTC) - usage.attempted_at < interval:
                # A leitura pode ter vencido desde a falha: o estado muda sem nova consulta.
                if not usage.failed:
                    return 0
                _update_snapshot(directory, capture, deadline, only_new_status=True)
                _say("claude: consulta pulada: a última tentativa falhou; use --force")
                return 1

    attempted_at = datetime.now(UTC)
    read, failure = _consult(directory, profile[1], signals)
    signals.restore()

    with _capture_lock(directory) as deadline:
        if _profile(state) != profile:
            _say("claude: o perfil mudou durante a consulta; o resultado foi descartado")
            return 1
        files.remove_leftovers(directory)
        capture = _load_capture(state)
        if capture is None or capture.config_dir != profile[1]:
            if capture is not None:
                _forget(state, "snapshot.json")
            capture = claude_code.CaptureState(profile[1])
        updated = claude_code.apply_usage(capture, attempted_at, read, failure)
        files.write_atomic(directory / "capture.json", claude_code.dump_state(updated))
        _update_snapshot(directory, updated, deadline)

    if read is not None:
        return 0
    if failure is None:
        _say(_NOT_FOUND)
    else:
        _say(f"claude: falha na consulta ({failure.value})")
    return 1


def _consult(
    directory: Path, profile: str, signals: Signals
) -> tuple[claude_usage.UsageRead | None, FailureReason | None]:
    """A leitura, ou o motivo da falha; os dois vazios, o `claude` não foi encontrado."""
    executable = claude_usage.find_claude(os.environ)
    if executable is None:
        return None, None
    signals.deferred = True
    read = failure = None
    try:
        read = claude_usage.read_usage(
            executable,
            cwd=directory,
            env=claude_usage.child_env(os.environ, profile),
            timeout=claude_usage.TIMEOUT,
            cancel=signals,
        )
    except ClaudeInterrupted as interrupted:
        raise Interrupt(interrupted.signum) from None
    except ClaudeAbsent:
        pass
    except ClaudeFailure as error:
        failure = error.reason
    except Exception:
        failure = FailureReason.INTERNAL_ERROR
    finally:
        signals.deferred = False
    # Um sinal que chegou durante o encerramento do processo também vale.
    if signals.pending is not None:
        raise Interrupt(signals.pending)
    return read, failure

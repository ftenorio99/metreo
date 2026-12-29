"""Comando `metreo status`: leitura do estado compartilhado sem coleta (issue #10)."""

import fcntl
import json
import os
import socket
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from metreo.collectors import opencode_go, provider_status
from metreo.core.provider_health import (
    HealthState,
    Provider,
    ProviderHealth,
    ProviderIncident,
    QueryResult,
    Scope,
    Severity,
    to_dict,
)
from metreo.core.serialization import to_display_dict
from metreo.core.snapshot import (
    Availability,
    Blocking,
    CollectorSnapshot,
    CollectorStatus,
    Completeness,
    FailureReason,
    Harness,
    Precision,
    QuotaIdentity,
    QuotaMetric,
    Source,
    WindowKind,
)
from metreo.core.staleness import DEFAULT_POLICIES
from metreo.interfaces.cli import status
from metreo.interfaces.cli.main import main
from metreo.storage import cooldown, files, provider_health
from metreo.storage.provider_health import HealthRead
from metreo.storage.snapshots import ReadError, SnapshotRead, save_snapshot

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
ACCOUNT = "acct-0123456789abcdef"
FORMATS = [[], ["--json"], ["--statusline"], ["--tmux"]]
SOURCES = {
    Harness.CLAUDE_CODE: Source.CLAUDE_STATUSLINE,
    Harness.CODEX_CLI: Source.CODEX_APP_SERVER,
    Harness.ANTIGRAVITY: Source.AGY_USAGE,
    Harness.OPENCODE_GO: Source.OPENCODE_GO_API,
}
WINDOWS = {"5h": 18000, "7d": 604800, "monthly": None}


def metric(
    harness=Harness.CODEX_CLI,
    value=42.0,
    window="5h",
    *,
    resets_in=timedelta(hours=2, minutes=13),
    age=timedelta(),
    availability=Availability.AVAILABLE,
    precision=Precision.NATIVE,
    blocking=Blocking.FREE,
    group="default",
    account=None,
    now=NOW,
) -> QuotaMetric:
    return QuotaMetric(
        identity=QuotaIdentity(
            harness=harness,
            account=account,
            limit_group=group,
            window=window,
            window_kind=WindowKind.FIXED,
            window_duration=WINDOWS[window],
            resets_at=None if resets_in is None else now + resets_in,
        ),
        remaining_percent=value,
        availability=availability,
        precision=precision,
        completeness=Completeness.COMPLETE,
        source=SOURCES[harness],
        blocking=blocking,
        observed_at=None if value is None else now - age,
    )


def snapshot(
    harness=Harness.CODEX_CLI, *metrics, state=CollectorStatus.OK, now=NOW
) -> CollectorSnapshot:
    return CollectorSnapshot(
        harness=harness,
        generation=1,
        status=state,
        status_at=now,
        metrics=metrics,
        last_attempt_at=None if state is CollectorStatus.DISABLED else now,
        last_success_at=now if metrics else None,
        failure_reason=FailureReason.TIMEOUT if state is CollectorStatus.FAILED else None,
    )


def reads(**by_harness) -> dict[Harness, SnapshotRead]:
    """Os quatro harnesses; os não citados ficam sem snapshot."""
    return {
        harness: SnapshotRead(by_harness.get(harness.value))
        if not isinstance(by_harness.get(harness.value), ReadError)
        else SnapshotRead(error=by_harness[harness.value])
        for harness in Harness
    }


def incident(
    ident="abc123",
    title="Erros no Codex",
    *,
    started=timedelta(hours=1),
    resolved=None,
    scope=Scope.COMPONENT,
    now=NOW,
) -> ProviderIncident:
    """`started` e `resolved`: há quanto tempo."""
    return ProviderIncident(
        id=ident,
        title=title,
        severity=Severity.MINOR,
        scope=scope,
        started_at=now - started,
        updated_at=None,
        resolved_at=None if resolved is None else now - resolved,
        link="https://status.openai.com",
    )


def health(
    state=HealthState.OPERATIONAL,
    *incidents,
    provider=Provider.OPENAI,
    age=timedelta(),
    failure=None,
    now=NOW,
) -> ProviderHealth:
    return ProviderHealth(
        provider=provider,
        result=QueryResult.OK if failure is None else QueryResult.FAILED,
        state=state,
        incidents=incidents,
        last_attempt_at=now,
        last_success_at=now - age,
        failure_reason=failure,
    )


def healths(**by_provider) -> dict[Provider, HealthRead]:
    """Os quatro provedores; os não citados ficam como num estado recém-instalado."""
    result = {provider: HealthRead() for provider in Provider}
    result[Provider.GOOGLE] = HealthRead(
        ProviderHealth(provider=Provider.GOOGLE, result=QueryResult.NO_SOURCE)
    )
    for name, value in by_provider.items():
        key = "error" if isinstance(value, ReadError) else "health"
        result[Provider(name)] = HealthRead(**{key: value})
    return result


def health_path(state: Path, provider: Provider) -> Path:
    return provider_health.directory(state, provider) / "health.json"


def store_health(state: Path, record: ProviderHealth) -> None:
    files.ensure_private_dir(provider_health.directory(state, record.provider))
    provider_health.save(state, record)


def path_of(state: Path, harness: Harness) -> Path:
    return state / harness.value / "snapshot.json"


def store_all(state: Path) -> None:
    now = datetime.now(UTC)
    for harness in Harness:
        directory = state / harness.value
        files.ensure_private_dir(directory)
        stored = snapshot(harness, metric(harness, account=ACCOUNT, now=now), now=now)
        save_snapshot(path_of(state, harness), stored)


def run(capsys, *options: str) -> tuple[int, str, str]:
    capsys.readouterr()
    code = main(["status", *options])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def assert_fixed_order(output: str, options: list[str]) -> None:
    names = {
        "": ("Claude Code", "Codex CLI", "Antigravity", "OpenCode Go"),
        "--json": ("claude_code", "codex_cli", "antigravity", "opencode_go"),
        "--statusline": ("Claude ", "Codex ", "Antigravity ", "OpenCode Go "),
        "--tmux": ("CC ", "CX ", "AG ", "OC "),
    }[" ".join(options)]
    positions = [output.index(name) for name in names]
    assert positions == sorted(positions)


def tree(root: Path) -> list[tuple]:
    return [
        (
            str(path),
            path.lstat().st_mode,
            path.lstat().st_mtime_ns,
            None if path.is_dir() else path.read_bytes(),
        )
        for path in sorted(root.rglob("*"))
    ]


# CA1 e CA2


@pytest.mark.parametrize("options", FORMATS)
def test_status_only_reads(sandbox, monkeypatch, options) -> None:
    store_all(sandbox.state)
    store_health(sandbox.state, health(now=datetime.now(UTC)))
    before = tree(sandbox.root)

    def forbidden(*args, **kwargs):
        raise AssertionError("a consulta só pode ler")

    class NoStdin:
        def __getattr__(self, name):
            forbidden()

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "Popen", forbidden)
        patch.setattr(socket, "socket", forbidden)
        patch.setattr(fcntl, "flock", forbidden)
        patch.setattr(files, "locked", forbidden)
        patch.setattr(os, "mkdir", forbidden)
        patch.setattr(sys, "stdin", NoStdin())
        code, output, errors = run(sandbox.capsys, *options)

    assert (code, errors) == (0, "")
    assert_fixed_order(output, options)
    assert tree(sandbox.root) == before


@pytest.mark.parametrize("options", FORMATS)
def test_status_without_state_directory(sandbox, options) -> None:
    code, output, errors = run(sandbox.capsys, *options)
    assert (code, errors) == (0, "")
    assert_fixed_order(output, options)
    if options == ["--json"]:
        items = json.loads(output)["harnesses"]
        assert [(item["error"], item["snapshot"]) for item in items] == [(None, None)] * 4
    else:
        assert output.count("nunca foi coletado" if not options else "sem leitura") == 4
    assert not sandbox.state.exists()


# CA3 e CA4


def local(moment: datetime) -> str:
    return moment.astimezone().strftime("%d/%m/%Y %H:%M")


def test_summary_shows_state_times_and_windows() -> None:
    weekly = metric(value=10, window="7d", resets_in=timedelta(hours=-1), group="gpt")
    five_hours = metric(value=80, precision=Precision.ESTIMATED, resets_in=None)
    failed = metric(Harness.OPENCODE_GO, 12, "monthly", availability=Availability.UNAVAILABLE)
    output = status.render_summary(
        reads(
            codex_cli=snapshot(Harness.CODEX_CLI, five_hours, weekly),
            opencode_go=snapshot(Harness.OPENCODE_GO, failed, state=CollectorStatus.FAILED),
        ),
        NOW,
    )
    blocks = output.split("\n\n")
    assert blocks[1].splitlines() == [
        "Codex CLI: ok",
        f"  última leitura válida: {local(NOW)}",
        f"  última tentativa: {local(NOW)}",
        "  5h: ~80% restante; mais restritiva",
        "    ICS indisponível; renovação desconhecida",
        f"  gpt 7d: 10% restante; renovação já passou ({local(NOW - timedelta(hours=1))}); antigo",
        "    ICS indisponível; renovação já passou",
    ]
    reset = local(NOW + timedelta(hours=2, minutes=13))
    assert blocks[3].splitlines()[0] == "OpenCode Go: falha na coleta (timeout)"
    assert blocks[3].splitlines()[-2] == (
        f"  monthly: 12% restante; renova em {reset} (faltam 2h13m); mais restritiva; falha"
    )


def test_summary_tells_states_apart() -> None:
    texts = [status.render_summary(reads(), NOW).split("\n\n")]
    commands = ("claude collect", "codex collect", "antigravity collect", "opencode-go collect")
    for block, command in zip(texts[0], commands, strict=True):
        assert "nunca foi coletado ou não está instalado" in block
        assert f"`metreo {command}`" in block
    states = [
        CollectorStatus.WAITING,
        CollectorStatus.FAILED,
        CollectorStatus.ABSENT,
        CollectorStatus.DISABLED,
    ]
    headers = [
        status.render_summary(reads(codex_cli=snapshot(Harness.CODEX_CLI, state=state)), NOW).split(
            "\n\n"
        )[1]
        for state in states
    ]
    first_lines = {header.splitlines()[0] for header in headers}
    assert len(first_lines | {texts[0][1].splitlines()[0]}) == 5
    assert "última tentativa" not in headers[-1]
    assert "última leitura válida" not in headers[0]


@pytest.mark.parametrize("metrics", [(metric(),), ()], ids=["com_leitura", "sem_leitura"])
def test_summary_waiting_text(metrics) -> None:
    stored = snapshot(Harness.CODEX_CLI, *metrics, state=CollectorStatus.WAITING)
    block = status.render_summary(reads(codex_cli=stored), NOW).split("\n\n")[1]
    lines = block.splitlines()
    assert lines[0] == "Codex CLI: aguardando leitura"
    assert "primeira leitura" not in block
    assert (f"  última leitura válida: {local(NOW)}" in lines) is bool(metrics)
    assert any(line.startswith("  5h: ") for line in lines) is bool(metrics)


# CA6


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0, "0%"),
        (0.4, "<1%"),
        (1, "1%"),
        (28.999999999999996, "29%"),
        (99.9, "99%"),
        (100, "100%"),
        (None, "--"),
    ],
)
def test_percent_format(value, text) -> None:
    assert status.format_percent(value, Precision.NATIVE) == text
    estimated = text if value is None else f"~{text}"
    assert status.format_percent(value, Precision.ESTIMATED) == estimated


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "<1m"),
        (59, "<1m"),
        (60, "1m"),
        (3600, "1h0m"),
        (2 * 3600 + 13 * 60 + 59, "2h13m"),
        (86400, "1d0h"),
        (3 * 86400 + 4 * 3600 + 59 * 60, "3d4h"),
    ],
)
def test_duration_format(seconds, text) -> None:
    assert status.format_duration(timedelta(seconds=seconds)) == text


def test_reset_exactly_now_has_no_countdown() -> None:
    now_reset = reads(codex_cli=snapshot(Harness.CODEX_CLI, metric(resets_in=timedelta())))
    assert "Codex 42% 5h antigo |" in status.render_statusline(now_reset, NOW)
    assert "renovação já passou" in status.render_summary(now_reset, NOW)


# CA7

OLD = timedelta(seconds=181)
UNAVAILABLE = Availability.UNAVAILABLE


def codex(*metrics, state=CollectorStatus.OK) -> CollectorSnapshot:
    return snapshot(Harness.CODEX_CLI, *metrics, state=state)


@pytest.mark.parametrize(
    ("stored", "statusline", "tmux"),
    [
        (ReadError.CORRUPT_STATE, "erro de leitura", "erro de leitura"),
        (ReadError.UNREADABLE, "erro de leitura", "erro de leitura"),
        (codex(state=CollectorStatus.DISABLED), "desabilitado", "desabilitado"),
        (
            codex(metric(availability=UNAVAILABLE), state=CollectorStatus.DISABLED),
            "desabilitado",
            "desabilitado",
        ),
        (None, "sem leitura", "sem leitura"),
        (codex(state=CollectorStatus.WAITING), "sem leitura", "sem leitura"),
        (codex(), "sem leitura", "sem leitura"),
        (codex(state=CollectorStatus.FAILED), "falha", "falha"),
        (codex(state=CollectorStatus.ABSENT), "ausente", "ausente"),
        (codex(metric()), "42% 5h (2h13m)", "42% 5h"),
        (
            codex(metric(blocking=Blocking.BLOCKED, resets_in=None)),
            "42% 5h bloqueado",
            "42% 5h bloqueado",
        ),
        (
            codex(
                metric(availability=UNAVAILABLE, age=OLD, resets_in=None),
                state=CollectorStatus.FAILED,
            ),
            "42% 5h falha antigo",
            "42% 5h falha antigo",
        ),
        (
            codex(
                metric(availability=UNAVAILABLE, resets_in=None),
                state=CollectorStatus.ABSENT,
            ),
            "42% 5h ausente",
            "42% 5h ausente",
        ),
        (
            codex(metric(availability=UNAVAILABLE, resets_in=None)),
            "42% 5h indisponível",
            "42% 5h indisponível",
        ),
        (
            codex(
                metric(
                    value=None,
                    availability=UNAVAILABLE,
                    blocking=Blocking.BLOCKED,
                    resets_in=timedelta(hours=-1),
                )
            ),
            "-- 5h bloqueado indisponível antigo",
            "-- 5h bloqueado indisponível antigo",
        ),
    ],
)
def test_compact_situations(stored, statusline, tmux) -> None:
    current = reads(codex_cli=stored)
    for render, name, text in (
        (status.render_statusline, "Codex", statusline),
        (status.render_tmux, "CX", tmux),
    ):
        output = render(current, NOW)
        assert output.split(" | ")[1] == f"{name} {text}"
        assert not {"\n", "\x1b", "#"} & set(output)


# CA8


def test_json_envelope(sandbox) -> None:
    store_all(sandbox.state)
    path_of(sandbox.state, Harness.ANTIGRAVITY).write_text("{")
    path_of(sandbox.state, Harness.OPENCODE_GO).unlink()
    code, output, _ = run(sandbox.capsys, "--json")

    assert code == 1
    document = json.loads(output)
    assert list(document) == ["format_version", "generated_at", "harnesses", "providers"]
    assert document["format_version"] == 1
    items = document["harnesses"]
    keys = ["harness", "error", "snapshot", "sustainable_index", "coincidences", "cooldown"]
    assert all(list(item) == keys for item in items)
    assert [item["error"] for item in items] == [None, None, "corrupt_state", None]
    assert [item["snapshot"] is None for item in items] == [False, False, True, True]
    assert items[0]["snapshot"]["generated_at"] == document["generated_at"]

    stored = codex(metric())
    rendered = json.loads(status.render_json(reads(codex_cli=stored), NOW))
    assert rendered["generated_at"] == "2026-12-22T12:00:00.000000Z"
    assert rendered["harnesses"][1]["snapshot"] == to_display_dict(stored, DEFAULT_POLICIES, NOW)


# CA9


def damage(path: Path, how: str) -> None:
    if how == "corrompido":
        path.write_text('{"segredo": "sk9Q7secretTOKEN123"')
    elif how == "outra-versao":
        path.write_text(path.read_text().replace('"schema_version": 1', '"schema_version": 2'))
    elif how == "outro-harness":
        path.write_text(path.read_text().replace('"codex_cli"', '"antigravity"'))
    else:
        path.chmod(0)


@pytest.mark.parametrize("how", ["corrompido", "outra-versao", "outro-harness", "sem-permissao"])
def test_unreadable_snapshot_is_isolated(sandbox, how) -> None:
    store_all(sandbox.state)
    path = path_of(sandbox.state, Harness.CODEX_CLI)
    damage(path, how)
    mode = path.stat().st_mode
    content = None if how == "sem-permissao" else path.read_bytes()

    for options in FORMATS:
        code, output, errors = run(sandbox.capsys, *options)
        assert code == 1
        assert_fixed_order(output, options)
        if options == ["--json"]:
            items = json.loads(output)["harnesses"]
            assert sum(item["snapshot"] is not None for item in items) == 3
        else:
            assert output.count("42%") == 3
            assert "erro de leitura" in output
        assert errors.count("\n") == 1
        assert "codex_cli/snapshot.json" in errors
        assert "sk9Q7" not in errors
        assert ("Recuperação de estado local" in errors) == (how != "sem-permissao")

    assert path.stat().st_mode == mode
    if content is not None:
        assert path.read_bytes() == content


@pytest.mark.parametrize(
    "state", [CollectorStatus.OK, CollectorStatus.FAILED, CollectorStatus.ABSENT]
)
def test_old_or_failed_data_is_not_a_read_error(sandbox, state) -> None:
    files.ensure_private_dir(sandbox.state / "codex_cli")
    stored = codex(metric(availability=UNAVAILABLE, age=timedelta(days=1)), state=state)
    save_snapshot(path_of(sandbox.state, Harness.CODEX_CLI), stored)
    code, _, errors = run(sandbox.capsys)
    assert (code, errors) == (0, "")


def test_unexpected_error_has_a_fixed_message(sandbox, monkeypatch) -> None:
    def fail(state):
        raise RuntimeError("sk9Q7secretTOKEN123")

    monkeypatch.setattr(status, "read_all", fail)
    assert run(sandbox.capsys) == (1, "", "metreo: erro interno do METREO\n")


# CA10


@pytest.mark.parametrize("options", FORMATS)
def test_account_only_in_json(sandbox, options) -> None:
    store_all(sandbox.state)
    path_of(sandbox.state, Harness.ANTIGRAVITY).write_text(ACCOUNT)
    _, output, errors = run(sandbox.capsys, *options)
    assert (ACCOUNT in output) == (options == ["--json"])
    assert ACCOUNT not in errors


# CA11


@pytest.mark.parametrize(
    "options",
    [["--json", "--tmux"], ["--statusline", "--json"], ["--tmux", "--statusline"], ["--cor"]],
)
def test_usage_errors(sandbox, options) -> None:
    code, output, errors = run(sandbox.capsys, *options)
    assert (code, output) == (2, "")
    assert "erro: argumento" in errors


def test_help_lists_status(capsys) -> None:
    assert main(["--help"]) == 0
    assert "mostra a franquia já gravada, sem coletar" in capsys.readouterr().out


# Issue #15: ICS e saúde dos provedores

PRD_SCENARIOS = [
    (
        metric(value=75, resets_in=timedelta(hours=2, minutes=30)),
        "ICS 30,0 %/h; saldo ideal 50,0%; folga +25,0 pp",
    ),
    (
        metric(value=20, resets_in=timedelta(hours=2, minutes=30)),
        "ICS 8,0 %/h; saldo ideal 50,0%; contenção -30,0 pp",
    ),
    (
        metric(value=50, window="7d", resets_in=timedelta(days=3, hours=12)),
        "ICS 14,3 %/dia; saldo ideal 50,0%; equilíbrio 0,0 pp",
    ),
    (
        metric(value=10, resets_in=timedelta(minutes=15)),
        "ICS 40,0 %/h; saldo ideal 5,0%; folga +5,0 pp",
    ),
]


def codex_block(*metrics, **kwargs) -> list[str]:
    output = status.render_summary(reads(codex_cli=codex(*metrics)), NOW, **kwargs)
    return output.split("\n\n")[1].splitlines()


@pytest.mark.parametrize(("window", "line"), PRD_SCENARIOS)
def test_summary_shows_the_index_below_each_window(window, line) -> None:
    """Issue #15, CA1."""
    lines = codex_block(window)
    assert lines[-2].startswith(f"  {window.identity.window}: ")
    assert lines[-1] == f"    {line}"


def rolling() -> QuotaMetric:
    window = metric()
    identity = replace(
        window.identity, window="rolling", window_kind=WindowKind.ROLLING, window_duration=None
    )
    return replace(window, identity=identity)


@pytest.mark.parametrize(
    ("window", "reason"),
    [
        (rolling(), "janela móvel ou desconhecida"),
        (metric(window="monthly"), "duração da janela desconhecida"),
        (metric(availability=Availability.UNAVAILABLE), "sem leitura válida"),
        (metric(resets_in=None), "renovação desconhecida"),
        (metric(resets_in=timedelta(minutes=-1)), "renovação já passou"),
        (metric(age=timedelta(seconds=181)), "leitura antiga"),
        (metric(resets_in=timedelta(hours=6)), "renovação além da duração"),
    ],
)
def test_summary_index_without_calculation_shows_only_the_reason(window, reason) -> None:
    """Issue #15, CA3: sem taxa, saldo ideal nem condição."""
    summary = "\n".join(codex_block(window))
    assert f"ICS indisponível; {reason}" in summary
    assert not any(word in summary for word in ("%/", "saldo ideal", "folga", "contenção"))


def test_summary_of_a_blocked_window_still_shows_the_index() -> None:
    """Issue #15, CA5."""
    lines = codex_block(metric(blocking=Blocking.BLOCKED))
    assert "bloqueado" in lines[-2]
    assert lines[-1].startswith("    ICS 18,9 %/h")


def test_json_carries_index_coincidences_and_providers() -> None:
    """Issue #15, CA15: campos atuais intactos e números sem arredondar."""
    window = metric(value=50, window="7d", resets_in=timedelta(days=3), blocking=Blocking.BLOCKED)
    stored = codex(window)
    record = health(HealthState.DEGRADED, incident())
    document = json.loads(
        status.render_json(
            reads(codex_cli=stored),
            NOW,
            healths(openai=record, anthropic=ReadError.CORRUPT_STATE),
        )
    )

    assert document["format_version"] == 1
    empty, item = document["harnesses"][0], document["harnesses"][1]
    assert (empty["snapshot"], empty["sustainable_index"], empty["coincidences"]) == (
        None,
        None,
        [],
    )
    assert item["snapshot"] == to_display_dict(stored, DEFAULT_POLICIES, NOW)
    ideal = 100 * 3 / 7
    assert item["sustainable_index"] == [
        {
            "account": None,
            "limit_group": "default",
            "window": "7d",
            "unit": "percent_per_day",
            "reference_rate": pytest.approx(100 / 7),
            "sustainable_rate": pytest.approx(50 / 3),
            "ideal_balance": pytest.approx(ideal),
            "margin": pytest.approx(50 - ideal),
            "relative_index": pytest.approx(100 * (50 / 3) / (100 / 7)),
            "condition": "surplus",
            "unavailable_reason": None,
        }
    ]
    assert item["sustainable_index"][0]["margin"] != round(50 - ideal, 1)
    at = "2026-12-22T12:00:00.000000Z"
    assert item["coincidences"] == [
        {
            "signal": "blocking",
            "failure_reason": None,
            "limit_group": "default",
            "window": "7d",
            "at": at,
            "incident_ids": ["abc123"],
        },
    ]
    providers = {entry["provider"]: entry for entry in document["providers"]}
    assert list(providers) == ["anthropic", "openai", "opencode", "google"]
    assert providers["openai"] == {
        "provider": "openai",
        "error": None,
        "current_state": "degraded",
        "health": to_dict(record),
        "cooldown": None,
    }
    assert providers["anthropic"]["error"] == "corrupt_state"
    for name in ("anthropic", "opencode", "google"):
        assert providers[name]["health"] is None
        assert providers[name]["current_state"] == "unknown"

    failed = codex(metric(availability=UNAVAILABLE), state=CollectorStatus.FAILED)
    document = json.loads(status.render_json(reads(codex_cli=failed), NOW, healths(openai=record)))
    assert document["harnesses"][1]["coincidences"] == [
        {
            "signal": "collection_failure",
            "failure_reason": "timeout",
            "limit_group": None,
            "window": None,
            "at": at,
            "incident_ids": ["abc123"],
        }
    ]

    old = health(HealthState.DEGRADED, age=timedelta(minutes=16))
    document = json.loads(status.render_json(reads(), NOW, healths(openai=old)))
    expired = document["providers"][1]
    assert (expired["current_state"], expired["health"]["state"]) == ("unknown", "degraded")


@pytest.mark.parametrize("option", ["--statusline", "--tmux"])
def test_compact_lines_ignore_provider_health(sandbox, monkeypatch, option) -> None:
    """Issue #15, CA16: mesma saída e mesmo código, sem ler `provider_health/`."""
    store_all(sandbox.state)
    expected = run(sandbox.capsys, option)
    path = health_path(sandbox.state, Provider.OPENAI)
    files.ensure_private_dir(path.parent)
    path.write_text("{")

    def forbidden(state):
        raise AssertionError("linha compacta não lê a saúde")

    monkeypatch.setattr(status, "read_health", forbidden)
    assert run(sandbox.capsys, option) == expected
    assert expected[0] == 0


@pytest.mark.parametrize("how", ["corrompido", "sem-permissao"])
@pytest.mark.parametrize("options", [[], ["--json"]])
def test_unreadable_health_is_isolated(sandbox, how, options) -> None:
    """Issue #15, CA17: sai com 1, sem esconder os snapshots nem os outros provedores."""
    store_all(sandbox.state)
    now = datetime.now(UTC)
    store_health(sandbox.state, health(now=now))
    store_health(sandbox.state, health(provider=Provider.ANTHROPIC, now=now))
    damage(health_path(sandbox.state, Provider.OPENAI), how)

    code, output, errors = run(sandbox.capsys, *options)

    assert code == 1
    assert errors.count("\n") == 1
    assert "provider_health/openai/health.json" in errors
    assert "sk9Q7" not in errors + output
    if options:
        document = json.loads(output)
        assert all(item["snapshot"] is not None for item in document["harnesses"])
        states = [entry["current_state"] for entry in document["providers"]]
        assert states == ["operational", "unknown", "unknown", "unknown"]
    else:
        assert output.count("42%") == 4
        assert "provedor Anthropic: operacional" in output
        assert "provedor OpenAI: desconhecido; erro de leitura" in output


@pytest.mark.parametrize(
    "record",
    [
        None,
        health(age=timedelta(days=1), now=datetime.now(UTC)),
        health(failure=FailureReason.NETWORK_ERROR, now=datetime.now(UTC)),
    ],
    ids=["nunca", "antiga", "em-falha"],
)
def test_missing_old_or_failed_health_is_not_a_read_error(sandbox, record) -> None:
    """Issue #15, CA17."""
    store_all(sandbox.state)
    if record is not None:
        store_health(sandbox.state, record)
    for options in ([], ["--json"]):
        code, _, errors = run(sandbox.capsys, *options)
        assert (code, errors) == (0, "")


# Issue #70, CA17 -------------------------------------------------------------------------


def cooldowns_of(sandbox) -> tuple[dict, dict, str]:
    code, output, errors = run(sandbox.capsys, "--json")
    assert (code, errors) == (0, "")
    document = json.loads(output)
    assert document["format_version"] == 1
    assert all(list(item)[-1] == "cooldown" for item in document["harnesses"])
    assert all(list(item)[-1] == "cooldown" for item in document["providers"])
    return (
        {item["harness"]: item["cooldown"] for item in document["harnesses"]},
        {item["provider"]: item["cooldown"] for item in document["providers"]},
        document["generated_at"],
    )


def cooldown_targets(state: Path) -> dict[str, tuple[Path, tuple[str, ...]]]:
    targets = {"opencode_go": (state / "opencode_go", (opencode_go.ROUTES[0].url,))}
    for provider, source in provider_status.SOURCES.items():
        targets[provider.value] = (provider_health.directory(state, provider), source.urls)
    return targets


def test_json_shows_the_cooldown_of_each_target(sandbox) -> None:
    started = datetime.now(UTC)
    for directory, urls in cooldown_targets(sandbox.state).values():
        files.ensure_private_dir(directory)
        cooldown.start(directory, urls, started)
    harnesses, providers, _ = cooldowns_of(sandbox)
    until = (started + timedelta(seconds=300)).replace(tzinfo=None)
    expected = {"reason": "http_429", "until": until.isoformat(timespec="microseconds") + "Z"}
    assert harnesses == {
        "claude_code": None,
        "codex_cli": None,
        "antigravity": None,
        "opencode_go": expected,
    }
    assert providers == {
        "anthropic": expected,
        "openai": expected,
        "opencode": expected,
        "google": None,
    }
    texts = [run(sandbox.capsys, *options) for options in ([], ["--statusline"], ["--tmux"])]
    for directory, _ in cooldown_targets(sandbox.state).values():
        (directory / "cooldown.json").unlink()
    assert [run(sandbox.capsys, *o) for o in ([], ["--statusline"], ["--tmux"])] == texts


@pytest.mark.parametrize("how", ["ausente", "vencido", "corrompido", "ilegivel", "outro"])
def test_json_cooldown_is_null_without_changing_the_exit_code(sandbox, how) -> None:
    for directory, urls in cooldown_targets(sandbox.state).values():
        files.ensure_private_dir(directory)
        path = directory / "cooldown.json"
        if how == "vencido":
            cooldown.start(directory, urls, datetime.now(UTC) - timedelta(seconds=301))
        elif how == "corrompido":
            path.write_text("{")
        elif how == "ilegivel":
            path.mkdir()
        elif how == "outro":
            cooldown.start(directory, ("https://outro.invalid/",), datetime.now(UTC))
    harnesses, providers, _ = cooldowns_of(sandbox)
    assert set(harnesses.values()) | set(providers.values()) == {None}

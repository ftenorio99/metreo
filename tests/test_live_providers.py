"""Suíte live opt-in: respostas reais dos provedores, fora do CI (issue #72).

Roda com `METREO_LIVE_TESTS=1` (`make test-live`), no ambiente real de quem roda e com as
sessões e a chave já configuradas. Sem a variável, tudo é pulado.
"""

import os

import pytest

import provider_samples

ENABLE_VARIABLE = "METREO_LIVE_TESTS"

pytestmark = pytest.mark.skipif(
    os.environ.get(ENABLE_VARIABLE) != "1",
    reason=f"suíte live: defina {ENABLE_VARIABLE}=1 para rodar",
)


@pytest.fixture(autouse=True)
def fake_vault() -> None:
    """Sem efeito: troca o cofre e o D-Bus falsos do `conftest.py` pelos reais."""


@pytest.mark.parametrize("name", provider_samples.CONSULTABLE_SOURCES)
def test_live_source(name):
    report = provider_samples.query(name)
    message = "\n".join(provider_samples.report_lines(report))

    if report.state == provider_samples.ABSENT:
        pytest.skip(f"{message} (executável fora do PATH ou nenhuma chave configurada)")
    if report.state == provider_samples.FAILED:
        pytest.fail(message, pytrace=False)

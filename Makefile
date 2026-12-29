.PHONY: install lint test smoke test-live deb verify-deb

REF ?= HEAD

install:
	uv sync --frozen

lint:
	uv run ruff check .
	uv run ruff format --check .

test:
	uv run pytest

# Consultam os provedores de verdade, com as contas de quem roda: fora do `make test` e do CI.
smoke:
	uv run python tests/provider_samples.py check

test-live:
	METREO_LIVE_TESTS=1 uv run pytest tests/test_live_providers.py -rs

# Pacote .deb (ADR 0010): fora do `make test`, porque precisa do PyPI e, para verificar, do Docker.
deb:
	packaging/build-deb.sh "$(REF)"

verify-deb:
	packaging/verify-deb.sh

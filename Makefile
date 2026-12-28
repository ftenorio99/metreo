.PHONY: install lint test deb verify-deb

REF ?= HEAD

install:
	uv sync --frozen

lint:
	uv run ruff check .
	uv run ruff format --check .

test:
	uv run pytest

# Pacote .deb (ADR 0010): fora do `make test`, porque precisa do PyPI e, para verificar, do Docker.
deb:
	packaging/build-deb.sh "$(REF)"

verify-deb:
	packaging/verify-deb.sh

"""Erro do contrato e validações comuns.

As mensagens citam apenas nomes de campos do próprio contrato: um valor recebido pode
ser um segredo, então ele nunca entra na mensagem nem na cadeia de exceções.
"""

from datetime import UTC, datetime


class SnapshotContractError(ValueError):
    """Entrada que viola o contrato de snapshot."""


def require_instance[T](value: object, expected: type[T], field: str) -> T:
    if not isinstance(value, expected):
        raise SnapshotContractError(f"tipo inválido no campo '{field}'")
    return value


def require_int(value: object, field: str, *, minimum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise SnapshotContractError(f"inteiro inválido no campo '{field}'")
    return value


def require_tuple[T](value: object, item_type: type[T], field: str) -> tuple[T, ...]:
    if not isinstance(value, (tuple, list)):
        raise SnapshotContractError(f"o campo '{field}' deve ser uma sequência")
    return tuple(require_instance(item, item_type, field) for item in value)


def to_utc(value: object, field: str) -> datetime:
    """Exige data com fuso e a normaliza para UTC, mantendo os microssegundos."""
    moment = require_instance(value, datetime, field)
    if moment.utcoffset() is None:
        raise SnapshotContractError(f"data sem fuso no campo '{field}'")
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        raise SnapshotContractError(f"data fora do intervalo no campo '{field}'") from None


def to_optional_utc(value: object, field: str) -> datetime | None:
    return None if value is None else to_utc(value, field)

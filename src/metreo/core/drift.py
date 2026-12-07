"""Verificação de *schema drift*: compara a resposta de uma fonte com o formato declarado.

Os achados nunca carregam valores, chaves de mapa nem nomes de campos desconhecidos:
o caminho é montado só com nomes declarados, `*` (chave de mapa) e `[]` (item de lista).
"""

import math
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from .validation import SnapshotContractError, require_instance, require_int

_FIELD_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_MAP_KEY = "*"
_LIST_ITEM = "[]"
_SCALAR_TYPES = frozenset({"string", "integer", "number", "boolean"})
_EXPECTED_TYPES = _SCALAR_TYPES | {"object", "list"}
_FOUND_TYPES = _EXPECTED_TYPES | {"null", "non_finite"}


class DriftCategory(StrEnum):
    MISSING = "missing"
    WRONG_TYPE = "wrong_type"
    NULL_NOT_ALLOWED = "null_not_allowed"
    UNKNOWN_FIELDS = "unknown_fields"

    @property
    def is_breaking(self) -> bool:
        return self is not DriftCategory.UNKNOWN_FIELDS


@dataclass(frozen=True, kw_only=True)
class DriftFinding:
    path: tuple[str, ...]
    category: DriftCategory
    expected: tuple[str, ...] | None
    found: str | None
    count: int

    def __post_init__(self) -> None:
        if not isinstance(self.path, (tuple, list)) or not all(map(_is_segment, self.path)):
            raise SnapshotContractError("caminho inválido no campo 'path'")
        object.__setattr__(self, "path", tuple(self.path))
        require_instance(self.category, DriftCategory, "category")
        require_int(self.count, "count", minimum=1)

        unknown = self.category is DriftCategory.UNKNOWN_FIELDS
        if unknown:
            if self.expected is not None:
                raise SnapshotContractError("o campo 'expected' deve ser ausente")
        else:
            if not _is_type_list(self.expected):
                raise SnapshotContractError("lista de tipos inválida no campo 'expected'")
            object.__setattr__(self, "expected", tuple(self.expected))

        if self.category is DriftCategory.WRONG_TYPE:
            valid_found = isinstance(self.found, str) and self.found in _FOUND_TYPES - {"null"}
        elif self.category is DriftCategory.NULL_NOT_ALLOWED:
            valid_found = self.found == "null"
        else:
            valid_found = self.found is None
        if not valid_found:
            raise SnapshotContractError("tipo inválido no campo 'found'")


def _is_segment(segment: object) -> bool:
    if not isinstance(segment, str):
        return False
    return segment in (_MAP_KEY, _LIST_ITEM) or _FIELD_NAME.fullmatch(segment) is not None


def _is_type_list(value: object) -> bool:
    if not isinstance(value, (tuple, list)) or not value:
        return False
    if not all(isinstance(item, str) and item in _EXPECTED_TYPES for item in value):
        return False
    return list(value) == sorted(set(value))


@dataclass(frozen=True)
class Scalar:
    types: tuple[str, ...]
    nullable: bool = False

    def __post_init__(self) -> None:
        names = (self.types,) if isinstance(self.types, str) else self.types
        if not isinstance(names, (tuple, list, set, frozenset)) or not names:
            raise SnapshotContractError("tipo inválido no campo 'types'")
        if not all(isinstance(name, str) and name in _SCALAR_TYPES for name in names):
            raise SnapshotContractError("tipo desconhecido no campo 'types'")
        object.__setattr__(self, "types", tuple(sorted(set(names))))


@dataclass(frozen=True)
class ListOf:
    item: Node
    nullable: bool = False

    def __post_init__(self) -> None:
        _require_node(self.item, "item")


@dataclass(frozen=True)
class MapOf:
    value: Node
    nullable: bool = False

    def __post_init__(self) -> None:
        _require_node(self.value, "value")


@dataclass(frozen=True)
class Field:
    node: Node
    required: bool = True

    def __post_init__(self) -> None:
        _require_node(self.node, "node")


@dataclass(frozen=True)
class Obj:
    fields: Mapping[str, Field]
    nullable: bool = False

    def __post_init__(self) -> None:
        fields = dict(require_instance(self.fields, Mapping, "fields"))
        for name, declared in fields.items():
            if not isinstance(name, str) or _FIELD_NAME.fullmatch(name) is None:
                raise SnapshotContractError("nome de campo declarado inválido")
            require_instance(declared, Field, "fields")
        object.__setattr__(self, "fields", MappingProxyType(fields))


type Node = Obj | ListOf | MapOf | Scalar


def _require_node(node: object, field: str) -> None:
    if not isinstance(node, (Obj, ListOf, MapOf, Scalar)):
        raise SnapshotContractError(f"nó de formato inválido no campo '{field}'")


type _Key = tuple[tuple[str, ...], DriftCategory, tuple[str, ...] | None, str | None]


def check_shape(payload: object, shape: Node) -> tuple[DriftFinding, ...]:
    """Devolve os achados agregados e ordenados por caminho, categoria e tipo encontrado."""
    _require_node(shape, "shape")
    counts: Counter[_Key] = Counter()
    _walk(payload, shape, (), counts)
    findings = (
        DriftFinding(path=path, category=category, expected=expected, found=found, count=count)
        for (path, category, expected, found), count in counts.items()
    )
    return tuple(
        sorted(
            findings,
            key=lambda f: (f.path, f.category.value, f.found or "", f.expected or ()),
        )
    )


def _type_of(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number" if math.isfinite(value) else "non_finite"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, (list, tuple)):
        return "list"
    raise SnapshotContractError("a resposta contém um tipo que não existe em JSON")


def _expected_types(node: Node) -> tuple[str, ...]:
    match node:
        case Scalar():
            return node.types
        case ListOf():
            return ("list",)
        case Obj() | MapOf():
            return ("object",)
    raise SnapshotContractError("nó de formato desconhecido")


def _walk(value: object, node: Node, path: tuple[str, ...], counts: Counter[_Key]) -> None:
    expected = _expected_types(node)
    found = _type_of(value)

    if found == "null":
        if not node.nullable:
            counts[(path, DriftCategory.NULL_NOT_ALLOWED, expected, found)] += 1
        return

    accepted = found in expected or (found == "integer" and "number" in expected)
    if not accepted:
        counts[(path, DriftCategory.WRONG_TYPE, expected, found)] += 1
        return

    match node:
        case ListOf():
            for item in value:
                _walk(item, node.item, (*path, _LIST_ITEM), counts)
        case MapOf():
            for item in value.values():
                _walk(item, node.value, (*path, _MAP_KEY), counts)
        case Obj():
            for name, declared in node.fields.items():
                if name in value:
                    _walk(value[name], declared.node, (*path, name), counts)
                elif declared.required:
                    missing = _expected_types(declared.node)
                    counts[((*path, name), DriftCategory.MISSING, missing, None)] += 1
            unknown = sum(1 for key in value if key not in node.fields)
            if unknown:
                counts[(path, DriftCategory.UNKNOWN_FIELDS, None, None)] += unknown

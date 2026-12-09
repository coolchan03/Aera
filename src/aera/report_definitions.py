"""Immutable saved report definitions and reproducibility snapshots."""
from dataclasses import dataclass
from datetime import date
from copy import deepcopy
import re
from uuid import uuid4
from uuid import UUID
from types import MappingProxyType
from collections.abc import Mapping


class ReportDefinitionError(ValueError):
    pass


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True)
class ReportDefinition:
    definition_id: str
    name: str
    basis: str
    period_start: date
    period_end: date
    filters: dict
    group_by: tuple = ()

    def __post_init__(self):
        if not isinstance(self.filters, Mapping):
            raise ReportDefinitionError("Report filters must be an object.")
        object.__setattr__(self, "filters", _freeze(deepcopy(dict(self.filters))))
        object.__setattr__(self, "group_by", tuple(self.group_by))


@dataclass(frozen=True)
class ReportSnapshot:
    definition_id: str
    generation: int
    book_hash: str
    basis: str
    period_start: date
    period_end: date
    filters: dict
    group_by: tuple = ()

    def __post_init__(self):
        if not isinstance(self.filters, Mapping):
            raise ReportDefinitionError("Report snapshot filters must be an object.")
        object.__setattr__(self, "filters", _freeze(deepcopy(dict(self.filters))))
        object.__setattr__(self, "group_by", tuple(self.group_by))


class ReportDefinitionBook:
    def __init__(self):
        self._definitions = {}
        self._snapshots = []

    @property
    def definitions(self):
        return tuple(self._definitions[key] for key in sorted(self._definitions))

    def get(self, definition_id):
        try:
            identity = UUID(definition_id)
            if not identity.int:
                raise ReportDefinitionError("Report definition ID cannot be the zero UUID.")
            key = str(identity)
        except (TypeError, ValueError, AttributeError) as error:
            raise ReportDefinitionError("Report definition ID is invalid.") from error
        definition = self._definitions.get(key)
        if definition is None:
            raise ReportDefinitionError("Report definition was not found.")
        return definition

    @property
    def snapshots(self):
        return tuple(self._snapshots)

    def save(self, name, basis, period_start, period_end, filters, *, group_by=()):
        if not isinstance(name, str) or not name.strip() or basis not in {"cash", "accrual", "tax"}:
            raise ReportDefinitionError("Report name and basis are required.")
        if not isinstance(period_start, date) or not isinstance(period_end, date) or period_start > period_end:
            raise ReportDefinitionError("Report period is invalid.")
        if not isinstance(filters, dict):
            raise ReportDefinitionError("Report filters must be an object.")
        allowed = {"customer", "vendor", "project", "location", "department", "class", "fund"}
        if any(not isinstance(key, str) or key.strip() not in allowed for key in filters):
            raise ReportDefinitionError("Report filter dimension is unsupported.")
        normalized_filters = {}
        for key, value in filters.items():
            normalized_key = key.strip()
            if normalized_key in normalized_filters:
                raise ReportDefinitionError("Report filter dimensions collide after normalization.")
            normalized_filters[normalized_key] = value.strip() if isinstance(value, str) else value
        normalized_group_by = tuple(value.strip() for value in group_by) if isinstance(group_by, (tuple, list)) and all(isinstance(value, str) for value in group_by) else None
        if normalized_group_by is None or any(value not in allowed for value in normalized_group_by):
            raise ReportDefinitionError("Report grouping dimension is unsupported.")
        if len(set(normalized_group_by)) != len(normalized_group_by):
            raise ReportDefinitionError("Report grouping dimensions must be unique.")
        definition = ReportDefinition(str(uuid4()), name.strip(), basis, period_start, period_end,
                                      _freeze(deepcopy(normalized_filters)), normalized_group_by)
        self._definitions[definition.definition_id] = definition
        return definition

    def clone(self, definition_id, name):
        """Create a reusable definition copy with a new identity."""
        definition = self.get(definition_id)
        return self.save(name, definition.basis, definition.period_start,
                         definition.period_end, dict(definition.filters),
                         group_by=definition.group_by)

    def snapshot(self, definition_id, *, generation, book_hash):
        definition = self.get(definition_id)
        if type(generation) is not int or generation < 0 or not isinstance(book_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", book_hash):
            raise ReportDefinitionError("Snapshot source identity is invalid.")
        for prior in self._snapshots:
            if (prior.definition_id, prior.generation, prior.book_hash) == (
                    definition.definition_id, generation, book_hash):
                return prior
        snapshot = ReportSnapshot(definition.definition_id, generation, book_hash, definition.basis,
                                  definition.period_start, definition.period_end, definition.filters,
                                  definition.group_by)
        self._snapshots.append(snapshot)
        return snapshot

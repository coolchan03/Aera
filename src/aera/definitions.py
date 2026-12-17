"""Saved report definitions: stable IDs, immutable versions, canonical content hashes.
Formulas are validated with the safe evaluator at save time."""
import hashlib
import json
from dataclasses import dataclass, replace, field
from decimal import Decimal
from uuid import uuid4

from aera.formulas import evaluate, FormulaError, FormulaDivisionError

KINDS = ("profit_and_loss", "balance_sheet", "trial_balance", "general_ledger", "cash_flow")


class DefinitionError(ValueError):
    pass


@dataclass(frozen=True)
class ReportDefinition:
    name: str
    kind: str
    periods: tuple
    group_by: str = ""
    formulas: tuple = ()
    row_names: tuple = ()
    definition_id: str = ""
    version: int = 0

    def to_dict(self):
        return {"name": self.name, "kind": self.kind, "periods": [dict(p) for p in self.periods],
                "group_by": self.group_by, "formulas": [dict(f) for f in self.formulas],
                "row_names": list(self.row_names)}

    @classmethod
    def from_dict(cls, value):
        return cls(value["name"], value["kind"], tuple(value["periods"]), value.get("group_by", ""),
                   tuple(value.get("formulas", ())), tuple(value.get("row_names", ())))

    def content_hash(self):
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def validate(self):
        if not self.name or not self.name.strip():
            raise DefinitionError("a definition needs a name")
        if self.kind not in KINDS:
            raise DefinitionError(f"unknown report kind {self.kind!r}")
        labels = [f["label"] for f in self.formulas]
        if len(set(labels)) != len(labels):
            raise DefinitionError("formula labels must be unique")
        sample = {name: Decimal("1") for name in self.row_names}
        for f in self.formulas:
            try:
                evaluate(f["expression"], sample)
            except FormulaDivisionError:
                continue  # well formed; only this sample divides by zero
            except FormulaError as error:
                raise DefinitionError(f"formula {f['label']!r}: {error}") from None


@dataclass(frozen=True)
class DefinitionStore:
    versions: tuple = field(default=())  # tuple of saved ReportDefinition, oldest first

    def all_ids(self):
        return tuple(dict.fromkeys(d.definition_id for d in self.versions))

    def history(self, definition_id):
        return [d for d in self.versions if d.definition_id == definition_id]

    def latest(self, definition_id):
        history = self.history(definition_id)
        if not history:
            raise DefinitionError(f"unknown definition {definition_id!r}")
        return history[-1]

    def get(self, definition_id, version):
        match = next((d for d in self.history(definition_id) if d.version == version), None)
        if match is None:
            raise DefinitionError(f"definition {definition_id!r} has no version {version}")
        return match

    def save(self, definition, definition_id=None):
        definition.validate()
        if definition_id is None:
            saved = replace(definition, definition_id=str(uuid4()), version=1)
        else:
            current = self.latest(definition_id)
            if current.content_hash() == definition.content_hash():
                return self, current
            saved = replace(definition, definition_id=definition_id, version=current.version + 1)
        return DefinitionStore(self.versions + (saved,)), saved

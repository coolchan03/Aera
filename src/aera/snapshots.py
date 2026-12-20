"""Saved report snapshots: reproducible, tamper-evident records of exactly what a report showed.

A snapshot stores the report definition identity and version, the source company revision, the exact
rows shown, and optional provenance metadata (accounting basis, company identity, period and notes).
Older snapshots saved without the optional metadata still load and verify with the original hash.
"""
import hashlib
import json
from dataclasses import dataclass

BASES = ("accrual", "cash", "tax")


class SnapshotError(ValueError):
    pass


def _clean_notes(notes):
    if notes is None:
        return ()
    if isinstance(notes, str):
        notes = (notes,)
    return tuple(str(n).strip() for n in notes if str(n).strip())


def _clean_optional_text(value, name):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SnapshotError(f"{name} must be text")
    return value.strip()


def _metadata_default(basis, company_id, period, notes):
    return basis == "accrual" and not company_id and not period and not notes


def _hash(definition_id, definition_version, definition_hash, source_revision, rows,
          basis="accrual", company_id="", period="", notes=()):
    canonical = [definition_id, definition_version, definition_hash, source_revision,
                 [list(r) for r in rows]]
    # Keep the original six-field hash for old snapshots with no optional metadata, so saved
    # snapshot hashes in existing company files continue to verify.
    if not _metadata_default(basis, company_id, period, notes):
        canonical.append([basis, company_id, period, list(notes)])
    return hashlib.sha256(json.dumps(canonical, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ReportSnapshot:
    definition_id: str
    definition_version: int
    definition_hash: str
    source_revision: int
    rows: tuple
    snapshot_hash: str
    basis: str = "accrual"
    company_id: str = ""
    period: str = ""
    notes: tuple = ()

    def verify(self):
        return self.snapshot_hash == _hash(self.definition_id, self.definition_version, self.definition_hash,
                                           self.source_revision, self.rows, self.basis, self.company_id,
                                           self.period, self.notes)

    def to_dict(self):
        return {"definition_id": self.definition_id, "definition_version": self.definition_version,
                "definition_hash": self.definition_hash, "source_revision": self.source_revision,
                "rows": [list(r) for r in self.rows], "snapshot_hash": self.snapshot_hash,
                "basis": self.basis, "company_id": self.company_id, "period": self.period,
                "notes": list(self.notes)}

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise SnapshotError("saved snapshot must be an object")
        try:
            rows = tuple(tuple(str(cell) for cell in row) for row in data["rows"])
            return cls(str(data["definition_id"]), int(data["definition_version"]),
                       str(data["definition_hash"]), int(data["source_revision"]), rows,
                       str(data["snapshot_hash"]), str(data.get("basis") or "accrual"),
                       str(data.get("company_id") or ""), str(data.get("period") or ""),
                       _clean_notes(data.get("notes")))
        except (KeyError, TypeError, ValueError) as error:
            raise SnapshotError(f"saved snapshot is damaged: {error}") from None


def make_snapshot(definition_id, definition_version, definition_hash, source_revision, rows,
                  basis="accrual", company_id="", period="", notes=()):
    if not definition_id:
        raise SnapshotError("a snapshot needs a definition ID")
    if not isinstance(source_revision, int) or isinstance(source_revision, bool) or source_revision < 0:
        raise SnapshotError("source revision must be a non-negative integer")
    if basis not in BASES:
        raise SnapshotError(f"basis must be one of: {', '.join(BASES)}")
    company_id = _clean_optional_text(company_id, "company_id")
    period = _clean_optional_text(period, "period")
    notes = _clean_notes(notes)
    frozen = tuple(tuple(str(cell) for cell in row) for row in rows)
    if not frozen:
        raise SnapshotError("a snapshot needs at least one row")
    return ReportSnapshot(definition_id, definition_version, definition_hash, source_revision, frozen,
                          _hash(definition_id, definition_version, definition_hash, source_revision, frozen,
                                basis, company_id, period, notes), basis, company_id, period, notes)


def is_stale(snapshot, current_revision):
    """A snapshot is stale once the ledger has moved past the revision it was built from."""
    return current_revision != snapshot.source_revision

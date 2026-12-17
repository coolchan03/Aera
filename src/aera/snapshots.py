"""Saved report snapshots: reproducible, tamper-evident records of exactly what a report showed."""
import hashlib
import json
from dataclasses import dataclass


class SnapshotError(ValueError):
    pass


def _hash(definition_id, definition_version, definition_hash, source_revision, rows):
    canonical = json.dumps([definition_id, definition_version, definition_hash, source_revision,
                            [list(r) for r in rows]], separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ReportSnapshot:
    definition_id: str
    definition_version: int
    definition_hash: str
    source_revision: int
    rows: tuple
    snapshot_hash: str

    def verify(self):
        return self.snapshot_hash == _hash(self.definition_id, self.definition_version, self.definition_hash,
                                           self.source_revision, self.rows)


def make_snapshot(definition_id, definition_version, definition_hash, source_revision, rows):
    if not definition_id:
        raise SnapshotError("a snapshot needs a definition ID")
    if not isinstance(source_revision, int) or isinstance(source_revision, bool) or source_revision < 0:
        raise SnapshotError("source revision must be a non-negative integer")
    frozen = tuple(tuple(str(cell) for cell in row) for row in rows)
    if not frozen:
        raise SnapshotError("a snapshot needs at least one row")
    return ReportSnapshot(definition_id, definition_version, definition_hash, source_revision, frozen,
                          _hash(definition_id, definition_version, definition_hash, source_revision, frozen))


def is_stale(snapshot, current_revision):
    """A snapshot is stale once the ledger has moved past the revision it was built from."""
    return current_revision != snapshot.source_revision

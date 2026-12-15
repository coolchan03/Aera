# ============================================================================
# DRAFT (M20.05): Taxora proposal intake with retry, changed-content collision
# and persisted local approval.
#
# A proposal is keyed by its id. The same content under the same id is a retry
# and returns the stored record without writing again. Different content under
# the same id is a collision and is refused. Local approval is recorded in the
# store file, separate from anything Taxora says; it survives a reload.
# Remote approval fields never grant posting authority (schemas/taxora-adjustment).
# ============================================================================

from __future__ import annotations

import hashlib
import json
from pathlib import Path


class ProposalCollision(Exception):
    """The same proposal id arrived with different content."""


class ProposalNotFound(Exception):
    pass


def content_digest(content: dict) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class ProposalStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.records: dict[str, dict] = {}
        if self.path.exists():
            self.records = json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.records, sort_keys=True, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def submit(self, proposal_id: str, content: dict) -> dict:
        digest = content_digest(content)
        existing = self.records.get(proposal_id)
        if existing is not None:
            if existing["digest"] == digest:
                return {**existing, "retry": True}
            raise ProposalCollision(f"proposal {proposal_id} was sent with different content")
        self.records[proposal_id] = {"digest": digest, "content": content, "approved_by": None}
        self._save()
        return {**self.records[proposal_id], "retry": False}

    def approve(self, proposal_id: str, approver: str) -> dict:
        if not approver or not approver.strip():
            raise ValueError("an approver name is required")
        record = self.records.get(proposal_id)
        if record is None:
            raise ProposalNotFound(proposal_id)
        if record["approved_by"] is None:
            record["approved_by"] = approver.strip()
            self._save()
        return record

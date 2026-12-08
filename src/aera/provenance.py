"""Immutable provenance records shared by non-UI accounting workflows."""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import hashlib
import json
import re


class Availability(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def canonical_json(value) -> bytes:
    """Serialize JSON deterministically for hashes and replay evidence."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


def content_hash(value) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


@dataclass(frozen=True)
class SourceRecord:
    source_id: str
    source_type: str
    content_hash: str | None
    captured_at: datetime
    availability: Availability
    reason: str | None = None

    def __post_init__(self):
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("Source ID is required.")
        if not isinstance(self.source_type, str) or not self.source_type.strip():
            raise ValueError("Source type is required.")
        if not isinstance(self.captured_at, datetime) or self.captured_at.tzinfo is None:
            raise ValueError("Captured time must be timezone-aware.")
        if not isinstance(self.availability, Availability):
            raise ValueError("Availability must be explicit.")
        if self.content_hash is not None and (not isinstance(self.content_hash, str) or
                                              not _HEX64.fullmatch(self.content_hash)):
            raise ValueError("Content hash must be a lowercase SHA-256 hex digest.")
        if self.availability is Availability.AVAILABLE and self.content_hash is None:
            raise ValueError("Available sources require a content hash.")
        if self.availability is not Availability.AVAILABLE and (not isinstance(self.reason, str) or not self.reason.strip()):
            raise ValueError("Unavailable sources require a reason.")
        object.__setattr__(self, "source_id", self.source_id.strip())
        object.__setattr__(self, "source_type", self.source_type.strip())
        if isinstance(self.reason, str):
            object.__setattr__(self, "reason", self.reason.strip())

    @property
    def identity(self):
        return {"source_id": self.source_id, "source_type": self.source_type,
                "content_hash": self.content_hash, "captured_at": self.captured_at.isoformat(),
                "availability": self.availability.value, "reason": self.reason}

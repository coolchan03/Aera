"""Immutable boundary data; none of these objects stores a second ledger."""
from dataclasses import dataclass
from datetime import date
import hashlib
import json

@dataclass(frozen=True)
class AccountView:
    account_id: str
    company_id: str
    currency: str
    fraction: int
    account_type: str
    placeholder: bool = False
    inactive: bool = False

@dataclass(frozen=True)
class BookView:
    company_id: str
    currency: str
    fraction: int
    accounts: tuple[AccountView, ...]

@dataclass(frozen=True)
class SplitInput:
    account_id: str
    value: object
    memo: str = ""

@dataclass(frozen=True)
class PostingCommand:
    command_id: str
    company_id: str
    posted_on: str
    currency: str
    description: str
    splits: tuple[SplitInput, ...]
    kind: str = "journal"

@dataclass(frozen=True)
class ValidatedSplit:
    account_id: str
    value_minor: int
    memo: str

@dataclass(frozen=True)
class ValidatedPosting:
    command_id: str
    company_id: str
    posted_on: date
    currency: str
    fraction: int
    description: str
    splits: tuple[ValidatedSplit, ...]
    kind: str = "journal"

    def as_dict(self):
        return {
            "command_id": self.command_id, "company_id": self.company_id,
            "posted_on": self.posted_on.isoformat(), "currency": self.currency,
            "fraction": self.fraction, "description": self.description,
            "kind": self.kind,
            "splits": [{"account_id": s.account_id, "value_minor": s.value_minor,
                        "memo": s.memo} for s in self.splits],
        }

    @property
    def request_hash(self):
        data = json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(data).hexdigest()

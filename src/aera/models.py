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

def clean_dimensions(value):
    """Normalize split dimensions to a sorted tuple of (name, value) text pairs."""
    if value is None or value == ():
        return ()
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, (tuple, list)):
        items = value
    else:
        raise ValueError("Split dimensions must be a mapping or a list of name/value pairs.")
    out = {}
    for item in items:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValueError("Split dimensions must be a mapping or a list of name/value pairs.")
        name, text = item
        if not isinstance(name, str) or not isinstance(text, str):
            raise ValueError("Split dimension names and values must be text.")
        name, text = name.strip(), text.strip()
        if not name or not text or len(name) > 64 or len(text) > 200:
            raise ValueError("Split dimension names must be 1-64 characters and values 1-200 characters.")
        if name in out:
            raise ValueError(f"Split dimension {name!r} is repeated.")
        out[name] = text
    if len(out) > 12:
        raise ValueError("A split can have at most 12 dimensions.")
    return tuple(sorted(out.items()))


@dataclass(frozen=True)
class SplitInput:
    account_id: str
    value: object
    memo: str = ""
    dimensions: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, "dimensions", clean_dimensions(self.dimensions))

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
    dimensions: tuple = ()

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
        splits = []
        for s in self.splits:
            item = {"account_id": s.account_id, "value_minor": s.value_minor, "memo": s.memo}
            if s.dimensions:
                item["dimensions"] = dict(s.dimensions)
            splits.append(item)
        return {
            "command_id": self.command_id, "company_id": self.company_id,
            "posted_on": self.posted_on.isoformat(), "currency": self.currency,
            "fraction": self.fraction, "description": self.description,
            "kind": self.kind, "splits": splits,
        }

    @property
    def request_hash(self):
        data = json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(data).hexdigest()

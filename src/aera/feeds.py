"""Bank-feed boundary: consent, credential isolation and idempotent sync.
Provider adapters (SimpleFIN, Plaid) plug in behind `fetch(credential, since)`; none is implemented here."""
import hashlib
from dataclasses import dataclass
from decimal import Decimal


class FeedError(ValueError):
    pass


class Credential:
    """Holds a provider secret. It is only readable through reveal(); repr/str never include it."""
    __slots__ = ("provider", "_secret")

    def __init__(self, provider, secret):
        self.provider, self._secret = provider, secret

    def reveal(self):
        return self._secret

    def __repr__(self):
        return f"Credential(provider={self.provider!r}, secret=<hidden>)"

    __str__ = __repr__


@dataclass(frozen=True)
class Consent:
    provider: str
    granted_by: str
    scope: str


@dataclass(frozen=True)
class FeedTransaction:
    provider_id: str
    date: str
    amount: Decimal
    description: str

    def __post_init__(self):
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise FeedError("amount must be a finite Decimal")

    @property
    def fingerprint(self):
        text = "\x1f".join((self.date, str(self.amount), self.description))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SyncResult:
    new: tuple
    duplicates: tuple
    changed: tuple   # same provider ID, different content: needs review, never auto-applied
    known: dict      # provider_id -> fingerprint after this sync


def sync_feed(adapter, credential, consent, known, since, required_scope="read-transactions", *, until=None):
    if consent is None or consent.provider != credential.provider or consent.scope != required_scope:
        raise FeedError(f"no matching consent for provider {credential.provider!r} with scope {required_scope!r}")
    fetched = adapter.fetch(credential, since) if until is None else adapter.fetch(credential, since, until)
    ids = [t.provider_id for t in fetched]
    if len(set(ids)) != len(ids):
        raise FeedError("provider returned duplicate transaction IDs in one response")
    new, duplicates, changed = [], [], []
    updated = dict(known)
    for t in fetched:
        if t.provider_id not in known:
            new.append(t)
            updated[t.provider_id] = t.fingerprint
        elif known[t.provider_id] == t.fingerprint:
            duplicates.append(t)
        else:
            changed.append(t)
    return SyncResult(tuple(new), tuple(duplicates), tuple(changed), updated)

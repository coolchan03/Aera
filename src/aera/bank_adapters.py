"""Bank feed adapter interface, idempotent sync ledger and a fake adapter.

SimpleFIN and Plaid adapters are interface stubs only: no network call is implemented, and
fetch fails closed with NotImplementedError. Access credentials are held as references and
are never shown in repr or str. Nothing here posts to a book.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal


class AdapterError(ValueError):
    pass


@dataclass(frozen=True)
class FeedTransaction:
    external_id: str
    posted_on: str
    amount: Decimal
    description: str

    def __post_init__(self):
        if type(self.amount) is not Decimal or not self.amount.is_finite():
            raise AdapterError("Feed amounts must be finite Decimal values")
        if not self.external_id:
            raise AdapterError("Feed transactions need a stable external id")


class FeedAdapter(ABC):
    name = "abstract"

    @abstractmethod
    def fetch(self, account_ref, since):
        """Return a tuple of FeedTransaction for the account since an ISO date."""


class FakeFeedAdapter(FeedAdapter):
    name = "fake"

    def __init__(self, transactions):
        self._transactions = tuple(transactions)

    def fetch(self, account_ref, since):
        return self._transactions


class _ReferenceOnlyAdapter(FeedAdapter):
    def __init__(self, access_ref):
        if not access_ref:
            raise AdapterError("An access reference is required")
        self._access_ref = access_ref

    def __repr__(self):
        return f"<{type(self).__name__} reference=hidden>"

    __str__ = __repr__

    def fetch(self, account_ref, since):
        raise NotImplementedError(
            f"{self.name} network sync is not implemented; pending live verification")


class SimpleFinAdapter(_ReferenceOnlyAdapter):
    name = "simplefin"


class PlaidAdapter(_ReferenceOnlyAdapter):
    name = "plaid"


class SyncLedger:
    """Remembers external ids so repeat syncs return only unseen transactions."""

    def __init__(self):
        self._seen = set()

    def merge(self, transactions):
        fresh = []
        for transaction in transactions:
            if transaction.external_id in self._seen:
                continue
            self._seen.add(transaction.external_id)
            fresh.append(transaction)
        return tuple(fresh)

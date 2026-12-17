"""Synthetic demo company. Its engine is a labelled test double: it is NOT a ledger and is used
only by the explicit Load demo action, in its own folder, never for a real company file."""
from dataclasses import asdict
from uuid import uuid4

from aera.engine import NativeResult
from aera.models import AccountView, BookView

DEMO_ACCOUNT_TYPES = {"a" * 32: "ASSET", "b" * 32: "INCOME"}
DEMO_ACCOUNT_NAMES = {"a" * 32: "DEMO bank (synthetic)", "b" * 32: "DEMO income (synthetic)"}

DEMO_POSTINGS = (
    ("2026-03-01", "125.25", "DEMO receipt: synthetic customer"),
    ("2026-03-05", "40.00", "DEMO receipt: synthetic refund"),
)


class DemoEngine:
    BANK = "a" * 32
    INCOME = "b" * 32

    @staticmethod
    def view(metadata):
        identity = metadata["company_id"]
        return BookView(identity, "USD", 100, (
            AccountView(DemoEngine.BANK, identity, "USD", 100, "BANK"),
            AccountView(DemoEngine.INCOME, identity, "USD", 100, "INCOME"),
        ))

    def create(self, profile, template):
        return NativeResult(b"DEMO-TEST-DOUBLE-NOT-GNUCASH", self.view(asdict(profile)))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.view(metadata))

    def post(self, payload, metadata, posting):
        return NativeResult(b"DEMO-POSTED-" + posting.command_id.encode("ascii"),
                            self.view(metadata), uuid4().hex)

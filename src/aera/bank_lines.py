"""Saved bank-feed lines: the company file's "bank_lines" records group (versioned, schema 1 of the group).

A line is stored once, keyed by the provider transaction ID. Its fingerprint is the feed fingerprint and is
re-derived on load, so a stored line whose fields do not match its hash is refused. Encoding is deterministic:
reloading and re-encoding gives identical bytes and an identical digest.

Statuses: unmatched (no treatment yet), categorised (offset account chosen, not posted), matched (linked to an
existing register entry that already exists in the ledger), posted (a posting was recorded from this line).
"""
import hashlib
import json
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation

from aera.feeds import FeedTransaction

GROUP_VERSION = 1
STATUSES = ("unmatched", "categorised", "matched", "posted", "excluded")


class BankLineError(ValueError):
    pass


@dataclass(frozen=True)
class BankLine:
    provider_id: str
    date: str
    amount: Decimal
    description: str
    fingerprint: str
    status: str = "unmatched"
    category_account_id: object = None   # chosen offset account (categorised)
    command_id: object = None            # posting created from this line (posted) or linked entry (matched)

    def transaction(self):
        return FeedTransaction(self.provider_id, self.date, self.amount, self.description)


@dataclass(frozen=True)
class BankLineBook:
    bank_account_id: object
    lines: tuple

    # --- lookups ----------------------------------------------------------
    def line(self, provider_id):
        for item in self.lines:
            if item.provider_id == provider_id:
                return item
        raise BankLineError(f"no saved bank line with id {provider_id!r}")

    def unmatched_count(self):
        return sum(1 for item in self.lines if item.status == "unmatched")

    def _replace(self, provider_id, **changes):
        self.line(provider_id)  # raises when absent
        lines = tuple(replace(item, **changes) if item.provider_id == provider_id else item
                      for item in self.lines)
        return replace(self, lines=lines)

    # --- transitions (each returns a new book) ------------------------------
    def with_bank_account(self, account_id):
        if not account_id:
            raise BankLineError("a bank account id is required")
        return replace(self, bank_account_id=account_id)

    def add_new(self, transactions):
        """Add transactions whose provider IDs are not saved yet. Returns (book, number added)."""
        known = {item.provider_id for item in self.lines}
        added = []
        for transaction in transactions:
            if transaction.provider_id in known:
                continue
            known.add(transaction.provider_id)
            added.append(BankLine(transaction.provider_id, transaction.date, transaction.amount,
                                  transaction.description, transaction.fingerprint))
        return replace(self, lines=self.lines + tuple(added)), len(added)

    def categorise(self, provider_id, account_id):
        item = self.line(provider_id)
        if item.status not in ("unmatched", "categorised"):
            raise BankLineError(f"line {provider_id} is {item.status}; only unmatched or categorised lines "
                                "can be categorised")
        if not account_id:
            raise BankLineError("choose an offset account before categorising")
        return self._replace(provider_id, status="categorised", category_account_id=account_id)

    def reverse_signs(self):
        """Negate every line that is not in the books yet. Returns (book, provider IDs changed)."""
        lines, changed = [], []
        for item in self.lines:
            if item.status in ("unmatched", "categorised"):
                item = replace(item, amount=-item.amount)
                item = replace(item, fingerprint=item.transaction().fingerprint)
                changed.append(item.provider_id)
            lines.append(item)
        return replace(self, lines=tuple(lines)), changed

    def match(self, provider_id, command_id):
        item = self.line(provider_id)
        if item.status not in ("unmatched", "categorised"):
            raise BankLineError(f"line {provider_id} is {item.status}; it cannot be matched")
        if not command_id:
            raise BankLineError("a register entry is required to match")
        return self._replace(provider_id, status="matched", command_id=command_id)

    def mark_posted(self, provider_id, command_id):
        item = self.line(provider_id)
        if item.status != "categorised":
            raise BankLineError(f"line {provider_id} is {item.status}; only categorised lines can be posted")
        return self._replace(provider_id, status="posted", command_id=command_id)

    def exclude(self, provider_id):
        """Set a line aside: it stays on file (so it is not imported again) but is not to be entered."""
        item = self.line(provider_id)
        if item.status not in ("unmatched", "categorised"):
            raise BankLineError(f"line {provider_id} is {item.status}; only lines still to review can be excluded")
        return self._replace(provider_id, status="excluded", category_account_id=None)

    def restore(self, provider_id):
        item = self.line(provider_id)
        if item.status != "excluded":
            raise BankLineError(f"line {provider_id} is not excluded")
        return self._replace(provider_id, status="unmatched")

    # --- codec --------------------------------------------------------------
    def to_dict(self):
        return {
            "version": GROUP_VERSION,
            "bank_account_id": self.bank_account_id,
            "lines": [
                {"provider_id": item.provider_id, "date": item.date, "amount": str(item.amount),
                 "description": item.description, "fingerprint": item.fingerprint, "status": item.status,
                 "category_account_id": item.category_account_id, "command_id": item.command_id}
                for item in self.lines],
        }

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or data.get("version") != GROUP_VERSION:
            raise BankLineError("unsupported bank_lines version")
        lines = []
        seen = set()
        for raw in data.get("lines", []):
            try:
                amount = Decimal(raw["amount"])
            except (InvalidOperation, KeyError, TypeError):
                raise BankLineError("a saved bank line has an invalid amount") from None
            item = BankLine(raw["provider_id"], raw["date"], amount, raw["description"], raw["fingerprint"],
                            raw["status"], raw.get("category_account_id"), raw.get("command_id"))
            if item.status not in STATUSES:
                raise BankLineError(f"unknown line status {item.status!r}")
            if item.provider_id in seen:
                raise BankLineError(f"duplicate saved bank line {item.provider_id!r}")
            try:
                expected = item.transaction().fingerprint
            except Exception as error:  # FeedError for a non-finite amount
                raise BankLineError(f"saved bank line {item.provider_id!r} is invalid: {error}") from None
            if expected != item.fingerprint:
                raise BankLineError(f"saved bank line {item.provider_id!r} does not match its hash")
            seen.add(item.provider_id)
            lines.append(item)
        return cls(data.get("bank_account_id"), tuple(lines))

    def digest(self):
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def empty_book():
    return BankLineBook(None, ())

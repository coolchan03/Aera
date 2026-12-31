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
from datetime import date as calendar_date
from decimal import Decimal, InvalidOperation

from aera.feeds import FeedTransaction

GROUP_VERSION = 1
STATUSES = ("unmatched", "categorised", "matched", "posted", "excluded")
EDITABLE_STATUSES = ("unmatched", "categorised")
MAX_DESCRIPTION = 500
_CENTS = Decimal("0.01")
MAX_AMOUNT = Decimal("999999999999.99")


class BankLineError(ValueError):
    pass


def _edit_date(value):
    if not isinstance(value, str):
        raise BankLineError("date must be text in YYYY-MM-DD form")
    try:
        return calendar_date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise BankLineError("date must be a real date in YYYY-MM-DD form") from None


def _edit_amount(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise BankLineError("amount must be a decimal number with at most 2 decimal places")
    text = str(value).strip()
    if not text:
        raise BankLineError("amount must be a decimal number with at most 2 decimal places")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise BankLineError("amount must be a decimal number with at most 2 decimal places") from None
    if not number.is_finite():
        raise BankLineError("amount must be a finite decimal number")
    if number == 0:
        raise BankLineError("amount cannot be zero; use a minus sign for money out")
    if abs(number) > MAX_AMOUNT:
        raise BankLineError("amount is too large")
    if number.as_tuple().exponent < -2:
        raise BankLineError("amount must have at most 2 decimal places")
    try:
        return Decimal(format(number.quantize(_CENTS), "f"))
    except InvalidOperation:
        raise BankLineError("amount is too large") from None


def _edit_description(value):
    if not isinstance(value, str):
        raise BankLineError("description must be text")
    text = value.strip()
    if "\n" in text or "\r" in text:
        raise BankLineError("description must be on one line")
    if len(text) > MAX_DESCRIPTION:
        raise BankLineError(f"description must be at most {MAX_DESCRIPTION} characters")
    return text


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

    @staticmethod
    def _name(item):
        """How a message refers to a line: what the person sees, not its internal id."""
        return f"The {item.date} line {item.description!r} ({item.amount})"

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
            raise BankLineError(f"{self._name(item)} is {item.status}; only lines still to review "
                                "can be categorised")
        if not account_id:
            raise BankLineError("choose an offset account before categorising")
        if account_id == self.bank_account_id:
            raise BankLineError("A line cannot be filed under the bank account it came from; choose what the "
                                "money was for, or the other account it moved to")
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
            raise BankLineError(f"{self._name(item)} is {item.status}; it cannot be matched")
        if not command_id:
            raise BankLineError("a register entry is required to match")
        return self._replace(provider_id, status="matched", command_id=command_id)

    def mark_posted(self, provider_id, command_id):
        item = self.line(provider_id)
        if item.status != "categorised":
            raise BankLineError(f"{self._name(item)} is {item.status}; only categorised lines can be posted")
        return self._replace(provider_id, status="posted", command_id=command_id)

    def release(self, provider_id):
        """Back to review: the entry the line was matched to or posted as no longer stands."""
        self.line(provider_id)
        return self._replace(provider_id, status="unmatched", command_id=None, category_account_id=None)

    def edit_line(self, provider_id, *, date=None, amount=None, description=None):
        """Correct the date, amount or description of a line still to review.

        Only unmatched or categorised lines can be edited. The provider ID, status and chosen
        category stay the same, and the fingerprint is recomputed from the corrected values so
        the saved line still matches its hash. Lines already matched or posted never change.
        """
        item = self.line(provider_id)
        if item.status not in EDITABLE_STATUSES:
            raise BankLineError(
                f"{self._name(item)} is already {item.status} and cannot be edited; only lines still to review "
                "can be edited")
        if date is None and amount is None and description is None:
            raise BankLineError("give a date, amount or description to change")
        new_date = item.date if date is None else _edit_date(date)
        new_amount = item.amount if amount is None else _edit_amount(amount)
        new_description = item.description if description is None else _edit_description(description)
        transaction = FeedTransaction(item.provider_id, new_date, new_amount, new_description)
        return self._replace(provider_id, date=new_date, amount=new_amount, description=new_description,
                             fingerprint=transaction.fingerprint)

    def exclude(self, provider_id):
        """Set a line aside: it stays on file (so it is not imported again) but is not to be entered."""
        item = self.line(provider_id)
        if item.status not in ("unmatched", "categorised"):
            raise BankLineError(f"{self._name(item)} is {item.status}; only lines still to review can be excluded")
        return self._replace(provider_id, status="excluded", category_account_id=None)

    def restore(self, provider_id):
        item = self.line(provider_id)
        if item.status != "excluded":
            raise BankLineError(f"{self._name(item)} is not excluded")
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

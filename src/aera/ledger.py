"""Read-only view of a native GnuCash book for reports and checks.

A LedgerView is built from the native worker's inspection details. It never
stores or changes balances; every figure it returns is computed from native
split values, and every split keeps its native identity for drill-down.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from fractions import Fraction

from .templates import TEMPLATES

# GnuCash stores debits as positive values. These account types normally
# carry credit balances, so reports show them with the sign flipped.
CREDIT_NORMAL = frozenset({"LIABILITY", "CREDIT", "PAYABLE", "EQUITY", "INCOME"})
BALANCE_SHEET = frozenset({"ASSET", "BANK", "CASH", "RECEIVABLE", "STOCK", "MUTUAL",
                           "LIABILITY", "CREDIT", "PAYABLE", "EQUITY", "TRADING"})
PROFIT_AND_LOSS = frozenset({"INCOME", "EXPENSE"})


class LedgerError(ValueError):
    pass


@dataclass(frozen=True)
class LedgerAccount:
    account_id: str
    name: str
    code: str
    account_type: str
    parent_id: str | None
    placeholder: bool = False
    roles: frozenset = frozenset()


@dataclass(frozen=True)
class LedgerSplit:
    split_id: str
    transaction_id: str
    account_id: str
    value: Fraction
    memo: str = ""
    reconcile: str = "n"


@dataclass(frozen=True)
class LedgerTransaction:
    transaction_id: str
    posted_on: date
    description: str
    splits: tuple


def _exact(raw):
    if isinstance(raw, Fraction):
        return raw
    if isinstance(raw, dict) and set(raw) == {"num", "denom"}:
        num, denom = raw["num"], raw["denom"]
        if type(num) is int and type(denom) is int and denom > 0:
            return Fraction(num, denom)
    raise LedgerError("Native value is not an exact number.")


def money(value):
    """Exact two-place decimal text. Refuses values that would need rounding."""
    value = Fraction(value)
    cents = value * 100
    if cents.denominator != 1:
        raise LedgerError("Value is not a whole number of cents.")
    return str((Decimal(cents.numerator) / 100).quantize(Decimal("0.01")))


def parse_money(text):
    """Exact decimal text to Fraction. Floats are refused."""
    if isinstance(text, bool) or not isinstance(text, (str, int, Fraction, Decimal)):
        raise ValueError("Use an exact decimal string for money.")
    try:
        value = Fraction(Decimal(text)) if isinstance(text, str) else Fraction(text)
    except (ArithmeticError, ValueError) as error:
        raise ValueError("Use an exact decimal string for money.") from error
    return value


@dataclass(frozen=True)
class LedgerView:
    accounts: dict
    transactions: tuple
    _by_account: dict = field(default_factory=dict, compare=False, repr=False)

    @classmethod
    def from_native(cls, details, *, template=None, role_overrides=None):
        """Build from inspection details.

        A role is inferred from the starter chart only when an account's code,
        type and name all match the chart's account. A renamed account, an
        account a user added under a chart code, or a company made with an
        older chart gets no inferred role; set one with role_overrides.
        """
        if not isinstance(details, dict):
            raise LedgerError("Native details must be an object.")
        roles_by_key = {}
        if template is not None:
            for account in TEMPLATES[template]:
                if account.role:
                    key = (account.code, account.account_type, account.name.casefold())
                    roles_by_key.setdefault(key, set()).add(account.role)
        overrides = role_overrides or {}
        accounts = {}
        for raw in details.get("accounts", ()):
            key = (raw.get("code") or "", raw.get("type"), (raw.get("name") or "").casefold())
            roles = set(roles_by_key.get(key, ()))
            roles.update(overrides.get(raw["id"], ()))
            accounts[raw["id"]] = LedgerAccount(raw["id"], raw.get("name") or "", raw.get("code") or "",
                                                raw["type"], raw.get("parent_id"),
                                                bool(raw.get("placeholder")), frozenset(roles))
        transactions = []
        for raw in details.get("transactions", ()):
            splits = []
            for split in raw["splits"]:
                if split["account_id"] not in accounts:
                    raise LedgerError("A native split refers to an unknown account.")
                splits.append(LedgerSplit(split["id"], raw["id"], split["account_id"],
                                          _exact(split["value"]), split.get("memo") or "",
                                          split.get("reconcile") or "n"))
            if sum(s.value for s in splits) != 0:
                raise LedgerError("A native transaction is unbalanced.")
            transactions.append(LedgerTransaction(raw["id"], date.fromisoformat(raw["posted_on"]),
                                                  raw.get("description") or "", tuple(splits)))
        transactions.sort(key=lambda t: (t.posted_on, t.transaction_id))
        return cls.build(accounts, transactions)

    @classmethod
    def build(cls, accounts, transactions):
        by_account = {}
        for transaction in transactions:
            for split in transaction.splits:
                by_account.setdefault(split.account_id, []).append((transaction, split))
        return cls(dict(accounts), tuple(transactions), by_account)

    # ----- lookups ----------------------------------------------------------
    def with_role(self, role):
        return [a for a in self.accounts.values() if role in a.roles]

    def role_ids(self, role):
        return {a.account_id for a in self.with_role(role)}

    def children(self, account_id):
        return [a for a in self.accounts.values() if a.parent_id == account_id]

    def path(self, account_id):
        names, current = [], self.accounts.get(account_id)
        while current is not None and current.account_type != "ROOT":
            names.append(current.name)
            current = self.accounts.get(current.parent_id)
        return ":".join(reversed(names))

    def splits(self, account_id, start=None, end=None):
        """(transaction, split) pairs for an account, optionally in a date range."""
        return [(t, s) for t, s in self._by_account.get(account_id, ())
                if (start is None or t.posted_on >= start) and (end is None or t.posted_on <= end)]

    def split(self, split_id):
        for transaction in self.transactions:
            for split in transaction.splits:
                if split.split_id == split_id:
                    return transaction, split
        return None

    # ----- figures ------------------------------------------------------------
    def balance(self, account_id, through=None, start=None):
        """Raw (debit-positive) total of an account's own splits."""
        return sum((s.value for _, s in self.splits(account_id, start, through)), Fraction(0))

    def natural(self, account_id, amount):
        """Show credit-normal accounts as positive when they carry credits."""
        account = self.accounts[account_id]
        return -amount if account.account_type in CREDIT_NORMAL else amount

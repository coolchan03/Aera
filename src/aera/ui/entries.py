"""Pure entry rules for the register and journal screens: amounts, balance checks, register rows and
posting commands. No Qt here. Every posted figure still goes through CompanyService.post, which runs
validate_posting; these checks exist so the screens can refuse early and name the problem next to the row.
"""
from aera import amounts
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera.models import PostingCommand, SplitInput

AMOUNT_TEXT = re.compile(r"[0-9]{1,15}(\.[0-9]{1,2})?\Z")
ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
SPLIT_LABEL = "-- Split --"


class EntryError(ValueError):
    """A refused entry. The message is shown next to the row or in the dialog."""


def parse_amount(text):
    """Positive amount typed by a user: digits with at most two decimals. Commas are accepted only between thousands; blanks are not accepted."""
    value = amounts.plain(text or "")
    if not value:
        raise EntryError("Enter an amount.")
    if not AMOUNT_TEXT.fullmatch(value):
        raise EntryError(f"Amount {value!r} must be a positive number with at most two decimals.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise EntryError(f"Amount {value!r} is not a number.") from error
    if number <= 0:
        raise EntryError("Amount must be greater than zero.")
    return number


def parse_signed(text):
    """Signed amount for split lines: a leading minus is allowed, up to two decimals. Blank means zero."""
    value = (text or "").strip()
    if not value:
        raise EntryError("Enter an amount for every line.")
    sign = -1 if value.startswith("-") else 1
    body = value[1:] if value.startswith("-") else value
    return sign * parse_amount(body)


def parse_date(text):
    value = (text or "").strip()
    if not ISO.fullmatch(value):
        raise EntryError(f"Date {value!r} must be YYYY-MM-DD.")
    try:
        date.fromisoformat(value)
    except ValueError as error:
        raise EntryError(f"Date {value!r} is not a real calendar date.") from error
    return value


def money(value):
    """Canonical text for a split value, two decimals, as the posting validator accepts it."""
    return f"{Decimal(value):.2f}"


def difference(lines):
    """Sum of signed split values. Zero means the entry balances. lines: iterable of (account_id, Decimal)."""
    total = Decimal("0")
    for _account, value in lines:
        total += Decimal(value)
    return total


def require_balanced(lines):
    left = difference(lines)
    if left != 0:
        raise EntryError(f"Entry does not balance: out of balance by {money(abs(left))}. Nothing was posted.")


@dataclass(frozen=True)
class RegisterRow:
    posted_on: str
    command_id: str
    description: str
    transfer: str
    deposit: Decimal | None
    withdrawal: Decimal | None
    balance: Decimal


@dataclass(frozen=True)
class RegisterView:
    rows: tuple
    brought_forward: Decimal


def _transfer_label(splits, account_id, names):
    others = [s for s in splits if s[0] != account_id]
    if not others:
        return ""
    if len(others) > 1:
        return SPLIT_LABEL
    return names.get(others[0][0], others[0][0])


def register_view(postings, account_id, names, *, date_from="", date_to="", text="",
                  sort="date", descending=False):
    """Register rows for one account. The running balance is always computed oldest first over the whole
    history, then filters and sorting only change what is shown. brought_forward is the balance before
    date_from (zero when no start date is given)."""
    if date_from:
        parse_date(date_from)
    if date_to:
        parse_date(date_to)
    history = []
    for order, posting in enumerate(postings):
        amount = Decimal("0")
        touched = False
        for split_account, value in posting["splits"]:
            if split_account == account_id:
                amount += Decimal(value)
                touched = True
        if not touched:
            continue
        history.append((posting["posted_on"], order, posting, amount))
    history.sort(key=lambda item: (item[0], item[1]))
    running = Decimal("0")
    brought_forward = Decimal("0")
    rows = []
    needle = (text or "").strip().lower()
    for posted_on, _order, posting, amount in history:
        if date_from and posted_on < date_from:
            brought_forward = running + amount
        running += amount
        if date_from and posted_on < date_from:
            continue
        if date_to and posted_on > date_to:
            continue
        label = _transfer_label(posting["splits"], account_id, names)
        if needle and needle not in posting["description"].lower() and needle not in label.lower():
            continue
        rows.append(RegisterRow(
            posted_on=posted_on, command_id=posting["command_id"], description=posting["description"],
            transfer=label,
            deposit=amount if amount > 0 else None,
            withdrawal=-amount if amount < 0 else None,
            balance=running))
    keys = {
        "date": lambda r: (r.posted_on,),
        "description": lambda r: (r.description.lower(),),
        "transfer": lambda r: (r.transfer.lower(),),
        "deposit": lambda r: (r.deposit or Decimal("0"),),
        "withdrawal": lambda r: (r.withdrawal or Decimal("0"),),
        "balance": lambda r: (r.balance,),
    }
    if sort not in keys:
        raise EntryError(f"Cannot sort by {sort!r}.")
    rows.sort(key=keys[sort], reverse=descending)
    return RegisterView(tuple(rows), brought_forward)


def register_command(company_id, currency, account_id, transfer_id, posted_on, description,
                     *, deposit=None, withdrawal=None):
    """One-line entry: money into (deposit) or out of (withdrawal) the register account, balanced against
    the transfer account. Exactly one of deposit and withdrawal must be given."""
    if (deposit is None) == (withdrawal is None):
        raise EntryError("Enter either a deposit or a withdrawal, not both and not neither.")
    if not account_id or not transfer_id:
        raise EntryError("Choose the account and the transfer account.")
    if account_id == transfer_id:
        raise EntryError("The transfer account must be different from this account.")
    amount = deposit if deposit is not None else withdrawal
    signed = amount if deposit is not None else -amount
    lines = [(account_id, signed), (transfer_id, -signed)]
    require_balanced(lines)
    return PostingCommand(str(uuid4()), company_id, parse_date(posted_on), currency, (description or "").strip(),
                          (SplitInput(account_id, money(signed)), SplitInput(transfer_id, money(-signed))))


def split_command(company_id, currency, posted_on, description, lines):
    """Multi-line entry from a split dialog. lines: iterable of (account_id, Decimal value, memo).
    Refuses an unbalanced set and any line without an account."""
    lines = list(lines)
    if len(lines) < 2:
        raise EntryError("An entry needs at least two lines.")
    for account_id, _value, _memo in lines:
        if not account_id:
            raise EntryError("Every line needs an account.")
    require_balanced([(a, v) for a, v, _m in lines])
    return PostingCommand(str(uuid4()), company_id, parse_date(posted_on), currency, (description or "").strip(),
                          tuple(SplitInput(a, money(v), m or "") for a, v, m in lines))


@dataclass(frozen=True)
class JournalTotals:
    debits: Decimal
    credits: Decimal
    difference: Decimal

    @property
    def status(self):
        if self.difference == 0:
            return "Balanced"
        return f"Out of balance by {money(abs(self.difference))}"


def journal_lines(rows):
    """rows: (account_id or None, debit_text, credit_text, memo) per journal line. Blank lines are skipped.
    A debit is positive, a credit negative. A line with both sides or no account is refused by line number."""
    lines = []
    for index, (account, debit, credit, memo) in enumerate(rows, start=1):
        debit_text = (debit or "").strip()
        credit_text = (credit or "").strip()
        if not debit_text and not credit_text:
            continue
        if debit_text and credit_text:
            raise EntryError(f"Line {index}: enter a debit or a credit, not both.")
        if not account:
            raise EntryError(f"Line {index}: choose an account.")
        value = parse_amount(debit_text) if debit_text else -parse_amount(credit_text)
        lines.append((account, value, memo or ""))
    return lines


def journal_totals(lines):
    debits = sum((v for _a, v, _m in lines if v > 0), Decimal("0"))
    credits = sum((-v for _a, v, _m in lines if v < 0), Decimal("0"))
    return JournalTotals(debits, credits, debits - credits)

"""Deterministic preflight. This module never opens or mutates a native book."""
from dataclasses import dataclass
from datetime import date
import re
from uuid import UUID
from .models import (AccountView, BookView, PostingCommand, SplitInput,
                     ValidatedPosting, ValidatedSplit)

MAX_NATIVE_NUMERATOR = (1 << 63) - 1
POSTABLE_TYPES = frozenset({"BANK", "CASH", "ASSET", "LIABILITY", "CREDIT",
                            "EQUITY", "INCOME", "EXPENSE"})
# Receivable and payable accounts take lines only from invoice and bill postings (kind "document").
# Ordinary journals still refuse them, so AR/AP balances cannot be changed without a document.
_KINDS = ("journal", "document")
_DOCUMENT_ONLY_TYPES = frozenset({"RECEIVABLE", "PAYABLE"})
AMOUNT = re.compile(r"(-?)([0-9]{1,19})(?:\.([0-9]{1,18}))?\Z")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")

@dataclass(frozen=True)
class Issue:
    code: str
    path: str
    message: str

class ValidationError(ValueError):
    def __init__(self, issues):
        self.issues = tuple(issues)
        super().__init__("; ".join(f"{i.path}: {i.message}" for i in self.issues))

def _valid_id(value):
    if not isinstance(value, str):
        return False
    try:
        return UUID(value).int != 0
    except (ValueError, AttributeError):
        return False

def _scale(fraction):
    if type(fraction) is not int or fraction < 1 or fraction > 1_000_000_000:
        return None
    scale = len(str(fraction)) - 1
    return scale if 10 ** scale == fraction else None

def _native_text(value):
    return isinstance(value, str) and all(
        ord(ch) in (9, 10, 13) or 0x20 <= ord(ch) <= 0xD7FF
        or 0xE000 <= ord(ch) <= 0xFFFD or 0x10000 <= ord(ch) <= 0x10FFFF
        for ch in value)

def _minor_units(value, fraction, scale, path, issues):
    if not isinstance(value, str) or not (match := AMOUNT.fullmatch(value)):
        issues.append(Issue("amount.format", path, "Use a plain exact decimal string."))
        return None
    decimals = match.group(3) or ""
    if len(decimals) > scale:
        issues.append(Issue("amount.precision", path, "Amount exceeds the currency precision."))
        return None
    magnitude = int(match.group(2)) * fraction
    if decimals:
        magnitude += int(decimals.ljust(scale, "0"))
    units = -magnitude if match.group(1) else magnitude
    if abs(units) > MAX_NATIVE_NUMERATOR:
        issues.append(Issue("amount.overflow", path, "Amount exceeds the native exact numeric range."))
        return None
    if units == 0:
        issues.append(Issue("amount.zero", path, "Posting splits must have a nonzero value."))
    return units

def validate_posting(command, book, closed_through=None):
    issues = []
    if not isinstance(command, PostingCommand) or not isinstance(book, BookView):
        raise ValidationError([Issue("entry.format", "entry", "Expected typed command and native book view.")])
    if not _valid_id(command.command_id):
        issues.append(Issue("entry.id", "command_id", "A permanent nonzero UUID is required."))
    if not _valid_id(command.company_id) or command.company_id != book.company_id:
        issues.append(Issue("entry.company", "company_id", "Command must belong to this company."))
    if command.kind not in _KINDS:
        issues.append(Issue("entry.kind", "kind", "Only ordinary journals and document postings are supported here."))
    posted_on = None
    if isinstance(command.posted_on, str) and ISO_DATE.fullmatch(command.posted_on):
        try:
            posted_on = date.fromisoformat(command.posted_on)
            if posted_on < date(1400, 1, 1):
                posted_on = None
        except ValueError:
            pass
    if posted_on is None:
        issues.append(Issue("entry.date", "posted_on", "A valid YYYY-MM-DD date in the native 1400-9999 range is required."))
    if closed_through is not None:
        if type(closed_through) is not date:
            issues.append(Issue("period.policy", "closed_through", "Period lock must be a calendar date."))
        elif posted_on is not None and posted_on <= closed_through:
            issues.append(Issue("period.locked", "posted_on", "This accounting period is closed."))
    if (not _native_text(command.description) or not command.description.strip()
            or len(command.description) > 500):
        issues.append(Issue("entry.description", "description", "Description must contain 1 to 500 characters."))
    if command.currency != book.currency:
        issues.append(Issue("entry.currency", "currency", "The first posting version is single-currency."))
    scale = _scale(book.fraction)
    if scale is None:
        issues.append(Issue("book.precision", "currency", "Unsupported native currency fraction."))
    if not isinstance(command.splits, tuple) or not 2 <= len(command.splits) <= 500:
        issues.append(Issue("entry.splits", "splits", "Provide between 2 and 500 posting splits."))
    if not isinstance(book.accounts, tuple) or not all(
            isinstance(a, AccountView) and _valid_id(a.account_id) and _valid_id(a.company_id)
            and isinstance(a.currency, str) and _scale(a.fraction) is not None
            and isinstance(a.account_type, str)
            and type(a.placeholder) is bool and type(a.inactive) is bool
            for a in book.accounts):
        raise ValidationError(issues + [Issue("book.accounts", "accounts", "Invalid native account catalogue.")])
    accounts = {a.account_id: a for a in book.accounts}
    if len(accounts) != len(book.accounts):
        issues.append(Issue("book.accounts", "accounts", "Native account identities must be unique."))
    validated = []
    raw_splits = command.splits if isinstance(command.splits, tuple) else ()
    for index, split in enumerate(raw_splits):
        path = f"splits[{index}]"
        if not isinstance(split, SplitInput):
            issues.append(Issue("split.format", path, "Invalid split structure."))
            continue
        account = accounts.get(split.account_id) if isinstance(split.account_id, str) else None
        if account is None:
            issues.append(Issue("account.missing", path + ".account_id", "Choose an existing native account."))
        else:
            if account.company_id != book.company_id:
                issues.append(Issue("account.company", path, "Account belongs to another company."))
            allowed = POSTABLE_TYPES | (_DOCUMENT_ONLY_TYPES if command.kind == "document" else frozenset())
            if account.placeholder or account.inactive or account.account_type not in allowed:
                issues.append(Issue("account.nonpostable", path, "Account is not available for ordinary posting."))
            if account.currency != book.currency or account.fraction != book.fraction:
                issues.append(Issue("account.currency", path, "Account commodity/precision must match the book."))
        if not _native_text(split.memo) or len(split.memo) > 2000:
            issues.append(Issue("split.memo", path + ".memo", "Memo must be text of at most 2000 characters."))
        dimensions = getattr(split, "dimensions", ())
        try:
            from aera.models import clean_dimensions
            dimensions = clean_dimensions(dimensions)
        except (TypeError, ValueError) as error:
            issues.append(Issue("split.dimensions", path + ".dimensions", str(error)))
            dimensions = ()
        units = _minor_units(split.value, book.fraction, scale, path + ".value", issues) if scale is not None else None
        if units is not None:
            validated.append(ValidatedSplit(split.account_id, units, split.memo, dimensions))
    if len(validated) == len(raw_splits) and raw_splits:
        issues.extend(_balance_issues([s.value_minor for s in validated]))
    if issues:
        raise ValidationError(issues)
    return ValidatedPosting(str(UUID(command.command_id)), command.company_id, posted_on, command.currency,
                            book.fraction, command.description.strip(), tuple(validated), command.kind)

def _balance_issues(units):
    """The single balance rule: exact zero sum and a bounded aggregate. Shared by every journal producer."""
    issues = []
    if sum(units) != 0:
        issues.append(Issue("entry.unbalanced", "splits", "Debits and credits must balance exactly."))
    if sum(abs(u) for u in units) > MAX_NATIVE_NUMERATOR:
        issues.append(Issue("amount.overflow", "splits", "Aggregate values exceed the safe native numeric range."))
    return issues

def validate_split_values(values, fraction=100):
    """Common journal-line rule for producers that build raw lines outside a PostingCommand (for example
    payroll). values: plain exact decimal strings. Applies the same format, precision, zero, overflow and
    balance rules as validate_posting and returns the integer minor units, or raises ValidationError."""
    issues = []
    scale = _scale(fraction)
    if scale is None:
        raise ValidationError([Issue("book.precision", "currency", "Unsupported native currency fraction.")])
    if not isinstance(values, (tuple, list)) or not 2 <= len(values) <= 500:
        raise ValidationError([Issue("entry.splits", "splits", "Provide between 2 and 500 posting splits.")])
    units = [_minor_units(value, fraction, scale, f"splits[{index}].value", issues)
             for index, value in enumerate(values)]
    if not issues:
        issues.extend(_balance_issues(units))
    if issues:
        raise ValidationError(issues)
    return tuple(units)

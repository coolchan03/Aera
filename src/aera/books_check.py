"""Books Check: deterministic checks over saved splits and saved company records.

Pure functions. Each check says True (passed), False (failed) or None (not available), and its
detail says exactly what was compared. Nothing is guessed: when an account type is unknown, a
mapping does not exist or a saved book is absent, the check says so instead of passing silently.
No tax rules and no ledger mutations live here.
"""
from dataclasses import dataclass
from decimal import Decimal

from aera import reports
from aera.reports import BALANCE_SHEET_SECTION


@dataclass(frozen=True)
class Check:
    name: str
    ok: object  # True, False or None (not available)
    detail: str


@dataclass(frozen=True)
class BooksCheckResult:
    as_of: str
    source_revision: int
    checks: tuple

    @property
    def all_ok(self):
        """True only when every check passed; None checks mean not available, never a pass."""
        return all(check.ok is True for check in self.checks)

    @property
    def failed(self):
        return tuple(check for check in self.checks if check.ok is False)

    @property
    def not_available(self):
        return tuple(check for check in self.checks if check.ok is None)


def _money(value):
    return f"{Decimal(value):.2f}"


def _check_trial_balance(splits, as_of):
    in_scope = [s for s in splits if s.date <= as_of]
    if not in_scope:
        return Check("Trial balance balanced", True, f"No postings up to {as_of}.")
    debits = sum((s.amount for s in in_scope if s.amount > 0), Decimal("0"))
    credits = sum((-s.amount for s in in_scope if s.amount < 0), Decimal("0"))
    if debits == credits:
        return Check("Trial balance balanced", True, f"Debits {_money(debits)} equal credits {_money(credits)}.")
    return Check("Trial balance balanced", False,
                 f"Debits {_money(debits)} differ from credits {_money(credits)} by {_money(debits - credits)}.")


def _check_known_types(splits, account_types, as_of):
    in_scope = [s for s in splits if s.date <= as_of]
    if not in_scope:
        return Check("Known account types", True, f"No postings up to {as_of}; no account types are needed.")
    missing = sorted({s.account for s in in_scope} - set(account_types))
    if missing:
        return Check("Known account types", False,
                     f"{len(missing)} account(s) have no saved type: {', '.join(missing)}.")
    unsupported = sorted({s.account for s in in_scope
                          if account_types[s.account] not in BALANCE_SHEET_SECTION})
    if unsupported:
        return Check("Known account types", False,
                     f"{len(unsupported)} account(s) have a type this check does not support: "
                     f"{', '.join(unsupported)}.")
    return Check("Known account types", True,
                 f"All {len({s.account for s in in_scope})} account(s) in {as_of} postings have a known type.")


def _check_balance_sheet(splits, account_types, as_of):
    in_scope = [s for s in splits if s.date <= as_of]
    if not in_scope:
        return Check("Balance sheet balances", True, f"No postings up to {as_of}.")
    missing = sorted({s.account for s in in_scope} - set(account_types))
    if missing:
        return Check("Balance sheet balances", None,
                     f"Not checked: {len(missing)} account(s) have no saved type: {', '.join(missing)}.")
    unsupported = sorted({s.account for s in in_scope
                          if account_types[s.account] not in BALANCE_SHEET_SECTION})
    if unsupported:
        return Check("Balance sheet balances", None,
                     f"Not checked: {len(unsupported)} account(s) have a type this check does not support: "
                     f"{', '.join(unsupported)}.")
    totals = {}
    for s in in_scope:
        totals[s.account] = totals.get(s.account, Decimal("0")) + s.amount
    assets = sum((t for a, t in totals.items() if BALANCE_SHEET_SECTION[account_types[a]] == "ASSET"),
                 Decimal("0"))
    liabilities = -sum((t for a, t in totals.items() if BALANCE_SHEET_SECTION[account_types[a]] == "LIABILITY"),
                       Decimal("0"))
    equity = -sum((t for a, t in totals.items() if BALANCE_SHEET_SECTION[account_types[a]] == "EQUITY"),
                  Decimal("0"))
    earnings = -sum((t for a, t in totals.items()
                     if BALANCE_SHEET_SECTION[account_types[a]] in ("INCOME", "EXPENSE")), Decimal("0"))
    right = liabilities + equity + earnings
    if assets == right:
        return Check("Balance sheet balances", True,
                     f"Assets {_money(assets)} equal liabilities {_money(liabilities)} plus equity "
                     f"{_money(equity)} plus current earnings {_money(earnings)}.")
    return Check("Balance sheet balances", False,
                 f"Assets {_money(assets)} differ from liabilities plus equity plus current earnings "
                 f"{_money(right)} by {_money(assets - right)}.")


def _check_cash_flow(splits, account_types, as_of, source_revision, cash_accounts):
    if cash_accounts is None:
        return Check("Cash flow ties to cash accounts", None,
                     "No cash accounts were supplied, so cash flow was not tied to the cash account balances.")
    cash_accounts = set(cash_accounts)
    if not cash_accounts:
        return Check("Cash flow ties to cash accounts", None, "The cash account list is empty.")
    in_scope = [s for s in splits if s.date <= as_of]
    if not in_scope:
        return Check("Cash flow ties to cash accounts", True, f"No postings up to {as_of}.")
    try:
        categories = reports.default_cash_flow_categories(account_types)
        statement = reports.cash_flow_statement(in_scope, cash_accounts, categories,
                                                "0001-01-01", as_of, source_revision)
    except reports.ReportError as error:
        return Check("Cash flow ties to cash accounts", None, f"Not checked: {error}.")
    balance = sum((s.amount for s in in_scope if s.account in cash_accounts), Decimal("0"))
    if statement.closing_cash == balance:
        return Check("Cash flow ties to cash accounts", True,
                     f"Cash flow closing cash {_money(statement.closing_cash)} equals the cash accounts' "
                     f"balance {_money(balance)}.")
    return Check("Cash flow ties to cash accounts", False,
                 f"Cash flow closing cash {_money(statement.closing_cash)} differs from the cash accounts' "
                 f"balance {_money(balance)} by {_money(statement.closing_cash - balance)}.")


def _link_doc_ids(links):
    ids = set()
    for link in links or ():
        if isinstance(link, dict):
            doc_id, native_id = link.get("doc_id", ""), link.get("native_transaction_id", "")
        else:
            doc_id, native_id = getattr(link, "doc_id", ""), getattr(link, "native_transaction_id", "")
        if doc_id and native_id:
            ids.add(doc_id)
    return ids


def _check_unposted_documents(receivables_book, links):
    if receivables_book is None:
        return Check("Unposted documents", None,
                     "No saved receivables book was supplied, so saved invoices and bills were not checked. "
                     "Subledger balances are not compared to a control account because no control-account "
                     "mapping exists in this company file.")
    documents = receivables_book.to_dict().get("documents", [])
    if not documents:
        return Check("Unposted documents", True, "No saved invoices or bills.")
    posted = _link_doc_ids(links)
    unposted = sorted(doc["id"] for doc in documents if doc["id"] not in posted)
    if not unposted:
        return Check("Unposted documents", True,
                     f"All {len(documents)} saved document(s) are linked to a posted ledger transaction. "
                     "Subledger balances are not compared to a control account: no control-account mapping "
                     "exists in this company file.")
    return Check("Unposted documents", False,
                 f"{len(unposted)} of {len(documents)} saved document(s) are not posted to a ledger yet: "
                 f"{', '.join(unposted)}. Subledger balances are not compared to a control account: no "
                 "control-account mapping exists in this company file.")


def books_check(splits, account_types, as_of, source_revision, receivables_book=None, links=None,
                cash_accounts=None):
    """Run the deterministic checks up to as_of. splits are aera.reports.Split objects; account_types maps
    account id to type; receivables_book is a saved ReceivablesBook or None; links are saved arap Links
    (dicts or Link objects); cash_accounts is the cash account id set, or None when not supplied."""
    account_types = dict(account_types or {})
    checks = (
        _check_trial_balance(splits, as_of),
        _check_known_types(splits, account_types, as_of),
        _check_balance_sheet(splits, account_types, as_of),
        _check_cash_flow(splits, account_types, as_of, source_revision, cash_accounts),
        _check_unposted_documents(receivables_book, links),
    )
    return BooksCheckResult(as_of, source_revision, checks)

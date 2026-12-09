"""Build explicitly accrual-basis reports from the verified native book view."""
from datetime import date
from decimal import Decimal, InvalidOperation

from .reports import ReportEngine, SourcePosting


_REPORT_TYPES = frozenset({
    "trial_balance", "income_summary", "cash_flow_summary", "balance_sheet",
    "general_ledger", "annual_columns", "monthly_columns", "quarterly_columns",
})
_ACCOUNT_TYPES = {
    "ROOT": None,
    "BANK": "ASSET", "CASH": "ASSET", "ASSET": "ASSET", "RECEIVABLE": "ASSET",
    "LIABILITY": "LIABILITY", "PAYABLE": "LIABILITY", "CREDIT": "LIABILITY",
    "EQUITY": "EQUITY", "INCOME": "INCOME", "EXPENSE": "EXPENSE",
}


def _account_catalog(native):
    accounts = native.details.get("accounts")
    if not isinstance(accounts, (tuple, list)):
        raise ValueError("Verified native account details are required for reporting.")
    result = {}
    for account in accounts:
        if not isinstance(account, dict):
            raise ValueError("Native account details are invalid.")
        account_id, kind = account.get("id"), account.get("type")
        if not isinstance(account_id, str) or not account_id or account_id in result:
            raise ValueError("Native account identities must be present and unique.")
        if kind not in _ACCOUNT_TYPES:
            raise ValueError("Native account type is not supported by accrual reports.")
        result[account_id] = _ACCOUNT_TYPES[kind]
    return result


def _amount(value, currency_fraction):
    if not isinstance(value, dict) or set(value) != {"num", "denom"}:
        raise ValueError("Native split amount must be an exact rational value.")
    numerator, denominator = value["num"], value["denom"]
    if type(numerator) is not int or type(denominator) is not int or denominator <= 0:
        raise ValueError("Native split amount is invalid.")
    fraction_text = str(currency_fraction)
    if (type(currency_fraction) is not int or currency_fraction <= 0 or
            fraction_text[0] != "1" or any(char != "0" for char in fraction_text[1:])):
        raise ValueError("Native report currency precision must be a power of ten.")
    try:
        amount = Decimal(numerator) / Decimal(denominator)
        quantum = Decimal(1).scaleb(-(len(fraction_text) - 1))
        rounded = amount.quantize(quantum)
    except (InvalidOperation, ZeroDivisionError) as error:
        raise ValueError("Native split amount exceeds supported currency precision.") from error
    if rounded != amount:
        raise ValueError("Native split amount exceeds supported currency precision.")
    return format(rounded, "f")


def build_native_report(snapshot, native, report_type, period_start, period_end, basis):
    """Return source-linked accrual reports from a fresh company/native snapshot.

    Cash and tax bases are deliberately rejected until Aera can provide
    settlement and tax adjustment lineage for the native transactions.
    """
    if report_type not in _REPORT_TYPES:
        raise ValueError("Unsupported native report type.")
    if basis != "accrual":
        raise ValueError("Native report provider currently supports accrual basis only.")
    if type(snapshot.generation) is not int or not isinstance(snapshot.payload_hash, str):
        raise ValueError("A versioned company snapshot is required.")
    book = getattr(native, "book", None)
    fraction = getattr(book, "fraction", None)
    if type(fraction) is not int or fraction <= 0:
        raise ValueError("Native company currency precision is unavailable.")
    accounts = _account_catalog(native)
    transactions = native.details.get("transactions")
    if not isinstance(transactions, (tuple, list)):
        raise ValueError("Verified native transactions are required for reporting.")
    rows = []
    seen_transactions = set()
    for transaction in transactions:
        if not isinstance(transaction, dict):
            raise ValueError("Native transaction details are invalid.")
        transaction_id = transaction.get("id")
        if not isinstance(transaction_id, str) or not transaction_id or transaction_id in seen_transactions:
            raise ValueError("Native transaction identities must be present and unique.")
        seen_transactions.add(transaction_id)
        try:
            posted_on_text = transaction["posted_on"]
            posted_on = date.fromisoformat(posted_on_text)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Native transaction date must use YYYY-MM-DD.") from error
        if posted_on.isoformat() != posted_on_text:
            raise ValueError("Native transaction date must use YYYY-MM-DD.")
        splits = transaction.get("splits")
        if not isinstance(splits, (tuple, list)):
            raise ValueError("Native transaction splits are invalid.")
        for split in splits:
            if not isinstance(split, dict):
                raise ValueError("Native split details are invalid.")
            account_id, split_id = split.get("account_id"), split.get("id")
            if (account_id not in accounts or accounts[account_id] is None or
                    not isinstance(split_id, str) or not split_id):
                raise ValueError("Native split source or account identity is invalid.")
            rows.append(SourcePosting(
                account_id, accounts[account_id], _amount(split.get("value"), fraction),
                posted_on, f"{transaction_id}:{split_id}", "accrual"))
    return ReportEngine().build(
        rows, basis="accrual", generation=snapshot.generation,
        book_hash=snapshot.payload_hash, period_start=period_start,
        period_end=period_end)

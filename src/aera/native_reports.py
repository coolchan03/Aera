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


def build_native_report(snapshot, native, report_type, period_start, period_end, basis,
                        *, ar_ap_book=None):
    """Return source-linked reports from a fresh company/native snapshot.

    Cash reports require durable AR/AP receipts so accrual documents can be
    replaced by their recognized source splits at the payment dates.
    """
    if report_type not in _REPORT_TYPES:
        raise ValueError("Unsupported native report type.")
    if basis not in {"accrual", "cash"}:
        raise ValueError("Native report provider supports accrual and evidenced cash basis only.")
    if basis == "cash":
        from .ar_ap import ArApBook
        if not isinstance(ar_ap_book, ArApBook) or not ar_ap_book.is_durable:
            raise ValueError("Cash reports require a durable AR/AP book with posting lineage.")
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
    receipts = ar_ap_book.ledger_receipts if basis == "cash" else ()
    receipt_transactions = {}
    document_transaction_ids = set()
    control_account_ids = set()
    if basis == "cash":
        metadata = getattr(snapshot, "metadata", None)
        if (not isinstance(metadata, dict) or not metadata.get("company_id") or
                not metadata.get("currency")):
            raise ValueError("Cash reports require company and currency identity.")
        intents = {item["event_id"]: item for item in ar_ap_book.ledger_posting_intents}
        for receipt in receipts:
            transaction_id = receipt.get("native_transaction_id")
            intent = intents.get(receipt.get("event_id"))
            if (not isinstance(transaction_id, str) or not transaction_id or intent is None or
                    intent.get("company_id") != metadata["company_id"] or
                    receipt.get("currency") != metadata["currency"] or
                    transaction_id in receipt_transactions):
                raise ValueError("AR/AP posting receipt identity does not match the company snapshot.")
            receipt_transactions[transaction_id] = receipt
            if receipt.get("event_type") in {"invoice", "bill"}:
                document_transaction_ids.add(transaction_id)
        if any(item.get("type") in {"credit", "refund"} or item.get("action") == "reversed"
               for item in ar_ap_book.settlement_history):
            raise ValueError("Cash reports are unavailable while credits, refunds or reversals lack ledger recognition.")
        native_accounts = native.details.get("accounts", ())
        control_account_ids = {account.get("id") for account in native_accounts
                               if isinstance(account, dict) and account.get("type") in {
                                   "RECEIVABLE", "PAYABLE"}}
    seen_transactions = set()
    native_transactions = {}
    for transaction in transactions:
        if not isinstance(transaction, dict):
            raise ValueError("Native transaction details are invalid.")
        transaction_id = transaction.get("id")
        if not isinstance(transaction_id, str) or not transaction_id or transaction_id in seen_transactions:
            raise ValueError("Native transaction identities must be present and unique.")
        seen_transactions.add(transaction_id)
        native_transactions[transaction_id] = transaction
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
        if any(not isinstance(split, dict) for split in splits):
            raise ValueError("Native split details are invalid.")
        if basis == "cash" and transaction_id in receipt_transactions:
            receipt = receipt_transactions[transaction_id]
            if (posted_on_text != receipt.get("posted_on") or
                    transaction.get("currency") != receipt.get("currency")):
                raise ValueError("Native AR/AP transaction does not match its durable receipt date/currency.")
            receipt_splits = sorted((item.get("account_id"), item.get("value"), item.get("memo"))
                                    for item in receipt.get("splits", ()))
            actual_splits = sorted((item.get("account_id"), _amount(item.get("value"), fraction),
                                    item.get("memo")) for item in splits)
            if receipt_splits != actual_splits:
                raise ValueError("Native AR/AP transaction splits differ from the durable receipt.")
        if basis == "cash" and any(split.get("account_id") in control_account_ids
                                    for split in splits) and transaction_id not in receipt_transactions:
            raise ValueError("Cash report found a receivable/payable posting without AR/AP lineage.")
        if basis == "accrual" or transaction_id not in document_transaction_ids:
            for split in splits:
                if not isinstance(split, dict):
                    raise ValueError("Native split details are invalid.")
                account_id, split_id = split.get("account_id"), split.get("id")
                if (account_id not in accounts or accounts[account_id] is None or
                        not isinstance(split_id, str) or not split_id):
                    raise ValueError("Native split source or account identity is invalid.")
                rows.append(SourcePosting(
                    account_id, accounts[account_id], _amount(split.get("value"), fraction),
                    posted_on, f"{transaction_id}:{split_id}", basis))
    if basis == "cash":
        if set(receipt_transactions) - set(native_transactions):
            raise ValueError("A durable AR/AP receipt references a missing native transaction.")
        for event in ar_ap_book.cash_basis_settlement_lineage:
            payment = event["payment_posting"]
            if payment["native_transaction_id"] not in native_transactions:
                raise ValueError("A cash event references a missing native payment transaction.")
            for allocation in event.get("allocations", (event,)):
                for index, split in enumerate(allocation["cash_recognition_splits"]):
                    account_id = split["account_id"]
                    if account_id not in accounts or accounts[account_id] is None:
                        raise ValueError("Cash recognition references an unsupported native account.")
                    source_id = (f"cash-recognition:{event['payment_id']}:{allocation['document_id']}:"
                                 f"{split['source_id']}")
                    rows.append(SourcePosting(
                        account_id, accounts[account_id], split["value"],
                        date.fromisoformat(payment["posted_on"]), source_id, basis))
    return ReportEngine().build(
        rows, basis=basis, generation=snapshot.generation,
        book_hash=snapshot.payload_hash, period_start=period_start,
        period_end=period_end)

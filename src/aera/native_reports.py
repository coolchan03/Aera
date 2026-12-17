"""Build cash and accrual reports from the verified native book view."""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import UUID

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


def _transaction_key(value):
    """Use the canonical UUID text for native GUIDs.

    GnuCash reports a GUID as 32 hex digits, while every saved receipt holds the
    hyphenated UUID form; both must name the same native transaction.
    """
    try:
        return str(UUID(value))
    except (TypeError, ValueError, AttributeError):
        return value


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


def _split_reversal(allocations, cumulative, original_amount):
    """Each layer's share of a cumulative reversal, rounded to cents, with the
    rounding left over put on the last layer so the shares add up exactly."""
    targets = [(allocation["amount"] * cumulative / original_amount).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP) for allocation in allocations]
    if targets:
        targets[-1] = cumulative - sum(targets[:-1], Decimal("0"))
        if targets[-1] < 0 or targets[-1] > allocations[-1]["amount"]:
            raise ValueError("Schedule reversal cannot be spread across its source layers.")
    return targets


def build_native_report(snapshot, native, report_type, period_start, period_end, basis,
                        *, ar_ap_book=None, schedule_books=(), tax_overlay_book=None,
                        dimension_book=None, filters=None, group_by=()):
    """Return source-linked reports from a fresh company/native snapshot.

    Cash reports require durable AR/AP receipts so accrual documents can be
    replaced by their recognized source splits at the payment dates.
    """
    if report_type not in _REPORT_TYPES:
        raise ValueError("Unsupported native report type.")
    if basis not in {"accrual", "cash", "tax"}:
        raise ValueError("Native report provider supports accrual, tax and evidenced cash basis only.")
    if basis == "tax":
        from .tax_overlays import TaxOverlayBook
        if not isinstance(tax_overlay_book, TaxOverlayBook) or not tax_overlay_book.is_durable:
            raise ValueError("Tax-basis reports require a durable tax overlay book.")
    if dimension_book is not None:
        from .report_dimensions import ReportDimensionBook
        if not isinstance(dimension_book, ReportDimensionBook) or not dimension_book.is_durable:
            raise ValueError("Native report dimensions require a durable, typed dimension book.")
        if dimension_book.company_id != getattr(snapshot, "metadata", {}).get("company_id"):
            raise ValueError("Report dimension book does not match the company snapshot.")
    elif filters or group_by:
        raise ValueError("Report filters and grouping require a durable dimension book.")
    if filters is not None and not isinstance(filters, dict):
        raise ValueError("Report dimension filters must be a mapping.")
    if not isinstance(group_by, (tuple, list)):
        raise ValueError("Report grouping must be a sequence.")

    def split_dimensions(split_id, on_date):
        return (dimension_book.dimensions_for_split(split_id, on_date)
                if dimension_book is not None else {})

    def source_dimensions(source_id, on_date):
        marker = ":split:"
        split_id = source_id.rsplit(marker, 1)[-1] if marker in source_id else source_id
        return split_dimensions(split_id, on_date)
    if basis == "cash":
        from .ar_ap import ArApBook
        if not isinstance(ar_ap_book, ArApBook) or not ar_ap_book.is_durable:
            raise ValueError("Cash reports require a durable AR/AP book with posting lineage.")
        from .schedules import PrepaidSchedule
        if not isinstance(schedule_books, (tuple, list)) or any(
                not isinstance(book, PrepaidSchedule) or not book.is_durable
                for book in schedule_books):
            raise ValueError("Cash reports require durable, typed schedule books when schedules are bound.")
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
    schedule_transactions = {}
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
            if receipt.get("event_type") in {"invoice", "bill", "credit"}:
                document_transaction_ids.add(transaction_id)
        posted_payment_reversals = {
            (item.get("payment_id"), item.get("reversal_source_id"))
            for item in ar_ap_book.ledger_receipts
            if item.get("event_type") == "customer_payment_reversal"}
        posted_refunds = {item.get("payment_id") for item in ar_ap_book.ledger_receipts
                          if item.get("event_type") == "customer_refund"}
        for item in ar_ap_book.settlement_history:
            if item.get("type") == "refund" and item.get("source_id") not in posted_refunds:
                raise ValueError("Cash reports are unavailable while refunds lack ledger recognition.")
            if item.get("action") == "reversed" and (
                    item.get("customer_payment_id"),
                    item.get("payment_reversal_source_id")) not in posted_payment_reversals:
                raise ValueError("Cash reports are unavailable while settlement reversals lack ledger recognition.")
        native_accounts = native.details.get("accounts", ())
        control_account_ids = {account.get("id") for account in native_accounts
                               if isinstance(account, dict) and account.get("type") in {
                                   "RECEIVABLE", "PAYABLE"}}
        for schedule in schedule_books:
            if schedule.company_id != metadata["company_id"]:
                raise ValueError("A schedule book does not match the company snapshot.")
            for entry in schedule.entries:
                receipt = entry.ledger_receipt
                if receipt is None:
                    continue
                transaction_id = receipt.get("native_transaction_id")
                if (not isinstance(transaction_id, str) or not transaction_id or
                        receipt.get("currency") != metadata["currency"] or
                        transaction_id in receipt_transactions or transaction_id in schedule_transactions):
                    raise ValueError("Schedule posting receipt identity does not match the company snapshot.")
                schedule_transactions[transaction_id] = (schedule, entry, receipt)
    if basis == "tax":
        metadata = getattr(snapshot, "metadata", None)
        if (not isinstance(metadata, dict) or metadata.get("company_id") != tax_overlay_book.company_id or
                not metadata.get("currency")):
            raise ValueError("Tax overlay book does not match the company snapshot.")
    seen_transactions = set()
    native_transactions = {}
    native_account_types = {account["id"]: account["type"]
                            for account in native.details.get("accounts", ())}
    for transaction in transactions:
        if not isinstance(transaction, dict):
            raise ValueError("Native transaction details are invalid.")
        transaction_id = transaction.get("id")
        if isinstance(transaction_id, str) and transaction_id:
            transaction_id = _transaction_key(transaction_id)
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
        description = transaction.get("description", "")
        is_schedule_transaction = (isinstance(description, str) and
                                   description.startswith(("Prepaid schedule ", "Accrual schedule ")))
        if basis == "cash" and is_schedule_transaction and transaction_id not in schedule_transactions:
            raise ValueError("Cash report found a schedule posting without its durable schedule book.")
        schedule_context = schedule_transactions.get(transaction_id)
        if basis == "cash" and schedule_context is not None:
            schedule, entry, receipt = schedule_context
            expected_description = (f"{schedule.schedule_type.title()} schedule {entry.kind}: "
                                    f"{schedule.schedule_id} / {entry.entry_id}")
            if (description != expected_description or posted_on_text != receipt.get("posted_on") or
                    transaction.get("currency") != receipt.get("currency")):
                raise ValueError("Native schedule transaction does not match its durable receipt.")
            receipt_splits = sorted((item.get("account_id"), item.get("value"), item.get("memo"))
                                    for item in receipt.get("splits", ()))
            actual_splits = sorted((item.get("account_id"), _amount(item.get("value"), fraction),
                                    item.get("memo")) for item in splits)
            if receipt_splits != actual_splits:
                raise ValueError("Native schedule transaction splits differ from the durable receipt.")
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
        if (basis == "accrual" or
                (transaction_id not in document_transaction_ids and schedule_context is None)):
            for split in splits:
                if not isinstance(split, dict):
                    raise ValueError("Native split details are invalid.")
                account_id, split_id = split.get("account_id"), split.get("id")
                if (account_id not in accounts or accounts[account_id] is None or
                        not isinstance(split_id, str) or not split_id):
                    raise ValueError("Native split source or account identity is invalid.")
                rows.append(SourcePosting(
                    account_id, accounts[account_id], _amount(split.get("value"), fraction),
                    posted_on, f"{transaction_id}:{split_id}", basis,
                    dimensions=split_dimensions(split_id, posted_on)))
    if basis == "cash":
        if set(receipt_transactions) - set(native_transactions):
            raise ValueError("A durable AR/AP receipt references a missing native transaction.")
        if set(schedule_transactions) - set(native_transactions):
            raise ValueError("A durable schedule receipt references a missing native transaction.")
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
                        date.fromisoformat(payment["posted_on"]), source_id, basis,
                        dimensions=source_dimensions(split["source_id"],
                                                     date.fromisoformat(payment["posted_on"]))))
        for schedule in schedule_books:
            if schedule.schedule_type not in {"prepaid", "accrual"}:
                continue
            expense_layers = []
            release_allocations = {}
            reversed_release_amounts = {}
            reversed_layer_amounts = {}
            reversed_expense_amounts = {}
            ordered_entries = sorted(schedule.entries, key=lambda item: (item.entry_date, item.entry_id))
            for entry in ordered_entries:
                receipt = entry.ledger_receipt
                if receipt is None:
                    continue
                transaction = native_transactions[receipt["native_transaction_id"]]
                native_splits = transaction["splits"]
                if schedule.schedule_type == "prepaid":
                    if entry.kind == "addition":
                        asset_rows, cash_rows = [], []
                        for index, split in enumerate(receipt["splits"]):
                            value = Decimal(split["value"])
                            account_type = native_account_types.get(split["account_id"])
                            if value > 0 and account_type == "ASSET":
                                asset_rows.append((index, split, value))
                            elif value < 0 and account_type in {"BANK", "CASH"}:
                                cash_rows.append((index, split, value))
                        if (sum((value for _, _, value in asset_rows), Decimal("0")) !=
                                Decimal(entry.amount) or
                                -sum((value for _, _, value in cash_rows), Decimal("0")) !=
                                Decimal(entry.amount) or len(cash_rows) != 1):
                            raise ValueError("Prepaid-schedule addition lacks exact asset and cash splits.")
                        for index, split, value in asset_rows:
                            expense_layers.append({
                                "account_id": None, "asset_account_id": split["account_id"],
                                "remaining": value,
                                "source_id": (f"{receipt['native_transaction_id']}:"
                                              f"split:{native_splits[index]['id']}"),
                                "memo": split["memo"],
                            })
                        # The asset leg stays too, so the cash-basis trial balance balances.
                        for index, split, value in asset_rows + cash_rows:
                            rows.append(SourcePosting(
                                split["account_id"], accounts[split["account_id"]], format(value, "f"),
                                entry.entry_date,
                                f"{receipt['native_transaction_id']}:split:{native_splits[index]['id']}",
                                basis, dimensions=split_dimensions(native_splits[index]["id"],
                                                                   entry.entry_date)))
                        continue
                    if entry.kind == "release":
                        expense_rows, asset_rows = [], []
                        asset_totals = {}
                        for index, split in enumerate(receipt["splits"]):
                            value = Decimal(split["value"])
                            account_type = native_account_types.get(split["account_id"])
                            if value > 0 and account_type == "EXPENSE":
                                expense_rows.append((index, split, value))
                            elif value < 0 and account_type == "ASSET":
                                asset_rows.append((index, split, -value))
                                asset_totals[split["account_id"]] = (
                                    asset_totals.get(split["account_id"], Decimal("0")) - value)
                        if (sum((value for _, _, value in expense_rows), Decimal("0")) !=
                                Decimal(entry.amount) or
                                sum((value for _, _, value in asset_rows), Decimal("0")) !=
                                Decimal(entry.amount)):
                            raise ValueError("Prepaid-schedule release lacks exact expense and asset splits.")
                        remaining_by_asset = {account_id: value for account_id, value in asset_totals.items()}
                        allocations = []
                        for layer in expense_layers:
                            available = min(layer["remaining"], remaining_by_asset.get(
                                layer["asset_account_id"], Decimal("0")))
                            if available <= 0:
                                continue
                            quantity = available
                            if quantity:
                                layer["remaining"] -= quantity
                                remaining_by_asset[layer["asset_account_id"]] -= quantity
                                allocations.append({
                                    "account_id": None,
                                    "amount": quantity, "source_id": layer["source_id"],
                                    "asset_account_id": layer["asset_account_id"],
                                })
                        if any(remaining_by_asset.values()):
                            raise ValueError("Prepaid-schedule release exceeds its funded asset layers.")
                        expense_remaining = [[split["account_id"], value]
                                             for _, split, value in expense_rows]
                        for allocation in allocations:
                            amount_left = allocation["amount"]
                            for target in expense_remaining:
                                quantity = min(amount_left, target[1])
                                target[1] -= quantity
                                amount_left -= quantity
                                if quantity:
                                    allocation.setdefault("expense_allocations", []).append({
                                        "account_id": target[0], "amount": quantity,
                                    })
                                if amount_left == 0:
                                    break
                            if amount_left:
                                raise ValueError("Prepaid-schedule expense splits do not reconcile to funded assets.")
                        if any(target[1] for target in expense_remaining):
                            raise ValueError("Prepaid-schedule expense splits do not reconcile to funded assets.")
                        release_allocations[entry.entry_id] = allocations
                        for index, split, value in asset_rows:
                            rows.append(SourcePosting(
                                split["account_id"], accounts[split["account_id"]], format(-value, "f"),
                                entry.entry_date,
                                f"{receipt['native_transaction_id']}:split:{native_splits[index]['id']}",
                                basis, dimensions=split_dimensions(native_splits[index]["id"],
                                                                   entry.entry_date)))
                        for allocation in allocations:
                            for expense_allocation in allocation["expense_allocations"]:
                                rows.append(SourcePosting(
                                    expense_allocation["account_id"],
                                    accounts[expense_allocation["account_id"]],
                                    format(expense_allocation["amount"], "f"), entry.entry_date,
                                    f"cash-recognition:schedule:{entry.entry_id}:{allocation['source_id']}:{expense_allocation['account_id']}", basis,
                                    dimensions=source_dimensions(allocation["source_id"], entry.entry_date)))
                        continue
                    original_allocations = release_allocations.get(entry.reverses_entry_id)
                    original_entry = next((item for item in ordered_entries
                                           if item.entry_id == entry.reverses_entry_id), None)
                    if original_allocations is None or original_entry is None:
                        raise ValueError("Prepaid-schedule reversal lacks its recognized release source.")
                    cumulative = reversed_release_amounts.get(entry.reverses_entry_id, Decimal("0")) + Decimal(entry.amount)
                    if cumulative > Decimal(original_entry.amount):
                        raise ValueError("Prepaid-schedule reversal exceeds its original release.")
                    native_expense = {}
                    for split in receipt["splits"]:
                        if (native_account_types.get(split["account_id"]) == "EXPENSE" and
                                Decimal(split["value"]) < 0):
                            native_expense[split["account_id"]] = (
                                native_expense.get(split["account_id"], Decimal("0")) -
                                Decimal(split["value"]))
                    native_asset = sum((-Decimal(split["value"]) for split in receipt["splits"]
                                        if Decimal(split["value"]) < 0 and
                                        native_account_types.get(split["account_id"]) == "ASSET"),
                                       Decimal("0"))
                    native_asset += sum((Decimal(split["value"]) for split in receipt["splits"]
                                         if Decimal(split["value"]) > 0 and
                                         native_account_types.get(split["account_id"]) == "ASSET"),
                                        Decimal("0"))
                    if (sum(native_expense.values(), Decimal("0")) != Decimal(entry.amount) or
                            native_asset != Decimal(entry.amount)):
                        raise ValueError("Prepaid-schedule reversal lacks exact expense and asset splits.")
                    layer_targets = _split_reversal(original_allocations, cumulative,
                                                    Decimal(original_entry.amount))
                    for allocation, target in zip(original_allocations, layer_targets):
                        key = (entry.reverses_entry_id, allocation["source_id"])
                        previous = reversed_layer_amounts.get(key, Decimal("0"))
                        reversal_amount = target - previous
                        reversed_layer_amounts[key] = target
                        expense_deltas = []
                        allocated_target = Decimal("0")
                        expense_rows_for_layer = allocation["expense_allocations"]
                        for index, expense_allocation in enumerate(expense_rows_for_layer):
                            if index == len(expense_rows_for_layer) - 1:
                                target_expense = target - allocated_target
                            else:
                                target_expense = (
                                    expense_allocation["amount"] * cumulative /
                                    Decimal(original_entry.amount)).quantize(
                                        Decimal("0.01"), rounding=ROUND_HALF_UP)
                                allocated_target += target_expense
                            expense_key = (entry.reverses_entry_id, allocation["source_id"], index)
                            previous_expense = reversed_expense_amounts.get(expense_key, Decimal("0"))
                            expense_delta = target_expense - previous_expense
                            reversed_expense_amounts[expense_key] = target_expense
                            account_id = expense_allocation["account_id"]
                            if native_expense.get(account_id, Decimal("0")) < expense_delta:
                                raise ValueError("Prepaid-schedule reversal expense split does not match its release.")
                            native_expense[account_id] -= expense_delta
                            expense_deltas.append((expense_allocation, expense_delta))
                        layer = next((item for item in expense_layers
                                      if item["source_id"] == allocation["source_id"]), None)
                        if layer is None:
                            raise ValueError("Prepaid-schedule reversal lost its asset source layer.")
                        layer["remaining"] += reversal_amount
                        for expense_allocation, expense_delta in expense_deltas:
                            if expense_delta:
                                rows.append(SourcePosting(
                                    expense_allocation["account_id"],
                                    accounts[expense_allocation["account_id"]],
                                    format(-expense_delta, "f"), entry.entry_date,
                                    f"cash-reversal:schedule:{entry.entry_id}:{allocation['source_id']}:{expense_allocation['account_id']}", basis,
                                    dimensions=source_dimensions(allocation["source_id"], entry.entry_date)))
                    for index, split in enumerate(receipt["splits"]):
                        if native_account_types.get(split["account_id"]) == "ASSET":
                            rows.append(SourcePosting(
                                split["account_id"], accounts[split["account_id"]],
                                format(Decimal(split["value"]), "f"), entry.entry_date,
                                f"{receipt['native_transaction_id']}:split:{native_splits[index]['id']}",
                                basis, dimensions=split_dimensions(native_splits[index]["id"],
                                                                   entry.entry_date)))
                    reversed_release_amounts[entry.reverses_entry_id] = cumulative
                    continue
                if entry.kind == "reversal":
                    original_entry = next((item for item in ordered_entries
                                           if item.entry_id == entry.reverses_entry_id), None)
                    original_allocations = release_allocations.get(entry.reverses_entry_id)
                    if original_entry is None or original_allocations is None:
                        raise ValueError("Accrual-schedule reversal lacks its recognized payment source.")
                    cumulative_reversed = (reversed_release_amounts.get(entry.reverses_entry_id,
                                                                         Decimal("0")) +
                                           Decimal(entry.amount))
                    if cumulative_reversed > Decimal(original_entry.amount):
                        raise ValueError("Accrual-schedule reversal exceeds its original cash recognition.")
                    bank_rows = []
                    liability_total = Decimal("0")
                    for index, split in enumerate(receipt["splits"]):
                        value = Decimal(split["value"])
                        account_type = native_account_types.get(split["account_id"])
                        if value > 0 and account_type in {"BANK", "CASH"}:
                            bank_rows.append((index, split, value))
                        elif value < 0 and account_type == "LIABILITY":
                            liability_total += -value
                    if (liability_total != Decimal(entry.amount) or
                            sum((value for _, _, value in bank_rows), Decimal("0")) !=
                            Decimal(entry.amount) or len(bank_rows) != 1):
                        raise ValueError("Accrual-schedule reversal lacks exact liability and cash splits.")
                    layer_targets = _split_reversal(original_allocations, cumulative_reversed,
                                                    Decimal(original_entry.amount))
                    for allocation, cumulative_target in zip(original_allocations, layer_targets):
                        key = (entry.reverses_entry_id, allocation["source_id"])
                        previous_amount = reversed_layer_amounts.get(key, Decimal("0"))
                        reversal_amount = cumulative_target - previous_amount
                        reversed_layer_amounts[key] = cumulative_target
                        layer = next((item for item in expense_layers
                                      if item["source_id"] == allocation["source_id"]), None)
                        if layer is None:
                            raise ValueError("Accrual-schedule reversal lost its expense source layer.")
                        layer["remaining"] += reversal_amount
                        if reversal_amount:
                            source_id = (f"cash-reversal:schedule:{entry.entry_id}:"
                                         f"{allocation['source_id']}")
                            rows.append(SourcePosting(
                                allocation["account_id"], accounts[allocation["account_id"]],
                                format(-reversal_amount, "f"), entry.entry_date, source_id, basis,
                                dimensions=source_dimensions(allocation["source_id"], entry.entry_date)))
                    reversed_release_amounts[entry.reverses_entry_id] = cumulative_reversed
                    for index, split, cash_value in bank_rows:
                        source_id = f"{receipt['native_transaction_id']}:split:{native_splits[index]['id']}"
                        rows.append(SourcePosting(
                            split["account_id"], accounts[split["account_id"]], format(cash_value, "f"),
                            entry.entry_date, source_id, basis,
                            dimensions=split_dimensions(native_splits[index]["id"], entry.entry_date)))
                    continue
                if entry.kind == "addition":
                    added_amount = Decimal("0")
                    for index, split in enumerate(receipt["splits"]):
                        amount = Decimal(split["value"])
                        if amount <= 0:
                            continue
                        if native_account_types.get(split["account_id"]) != "EXPENSE":
                            raise ValueError("Accrual-schedule additions must debit a supported expense account.")
                        expense_layers.append({
                            "account_id": split["account_id"], "remaining": amount,
                            "source_id": f"{receipt['native_transaction_id']}:split:{native_splits[index]['id']}",
                            "memo": split["memo"],
                        })
                        added_amount += amount
                    if added_amount != Decimal(entry.amount):
                        raise ValueError("Accrual-schedule addition has no expense source account.")
                    continue
                amount_due = Decimal(entry.amount)
                cash_rows = []
                liability_rows = []
                for index, split in enumerate(receipt["splits"]):
                    value = Decimal(split["value"])
                    account_type = native_account_types.get(split["account_id"])
                    if value > 0 and account_type == "LIABILITY":
                        liability_rows.append((index, split, value))
                    elif value < 0 and account_type in {"BANK", "CASH"}:
                        cash_rows.append((index, split, value))
                if (sum((value for _, _, value in liability_rows), Decimal("0")) != amount_due or
                        -sum((value for _, _, value in cash_rows), Decimal("0")) != amount_due or
                        len(cash_rows) != 1 or not liability_rows):
                    raise ValueError("Accrual-schedule release lacks exact liability and cash splits.")
                remaining = amount_due
                consumed = []
                for layer in expense_layers:
                    if not remaining:
                        break
                    quantity = min(remaining, layer["remaining"])
                    if quantity:
                        layer["remaining"] -= quantity
                        remaining -= quantity
                        consumed.append({"account_id": layer["account_id"], "amount": quantity,
                                         "source_id": layer["source_id"], "memo": layer["memo"]})
                if remaining:
                    raise ValueError("Accrual-schedule cash settlement exceeds posted expense funding.")
                release_allocations[entry.entry_id] = consumed
                for index, split, cash_value in cash_rows:
                    source_id = f"{receipt['native_transaction_id']}:split:{native_splits[index]['id']}"
                    rows.append(SourcePosting(
                        split["account_id"], accounts[split["account_id"]], format(cash_value, "f"),
                        entry.entry_date, source_id, basis,
                        dimensions=split_dimensions(native_splits[index]["id"], entry.entry_date)))
                for allocation in consumed:
                    source_id = (f"cash-recognition:schedule:{entry.entry_id}:"
                                 f"{allocation['source_id']}")
                    rows.append(SourcePosting(
                        allocation["account_id"], accounts[allocation["account_id"]],
                        format(allocation["amount"], "f"), entry.entry_date, source_id, basis,
                        dimensions=source_dimensions(allocation["source_id"], entry.entry_date)))
    if basis == "tax":
        from .taxora import validate_adjustment_proposal
        from hashlib import sha256
        from .tax_overlays import SQLiteTaxOverlayStore
        for approval in tax_overlay_book.approvals:
            proposal = validate_adjustment_proposal(approval["proposal"])
            canonical = SQLiteTaxOverlayStore._canonical(proposal)
            if (proposal["scope"] != "tax_only" or proposal["company_id"] != tax_overlay_book.company_id or
                    proposal["source_company_generation"] != snapshot.generation or
                    proposal["source_book_sha256"] != snapshot.payload_hash or
                    proposal["journal"]["currency"] != snapshot.metadata["currency"] or
                    approval.get("proposal_hash") != sha256(canonical.encode("utf-8")).hexdigest()):
                raise ValueError("Tax overlay is stale or does not match its approved source book.")
            for index, split in enumerate(proposal["journal"]["splits"]):
                account_id = split["account_id"]
                if account_id not in accounts or accounts[account_id] is None:
                    raise ValueError("Tax overlay references an unsupported native account.")
                source_id = f"tax-overlay:{proposal['proposal_id']}:{index}"
                posted_on = date.fromisoformat(proposal["journal"]["posted_on"])
                rows.append(SourcePosting(
                    account_id, accounts[account_id], split["value"], posted_on,
                    source_id, "tax", dimensions=split_dimensions(source_id, posted_on)))
    return ReportEngine().build(
        rows, basis=basis, generation=snapshot.generation,
        book_hash=snapshot.payload_hash, period_start=period_start,
        period_end=period_end, filters=filters, group_by=group_by)

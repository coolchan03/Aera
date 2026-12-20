"""Report screens' data. No Qt here.

Runs the existing functions in aera.reports over saved postings and shapes the results into rows for
the table and the exporters in aera.export. Accrual is the default basis. Cash basis comes from saved
settlement records. Tax basis is a labelled draft presentation with caller-supplied adjustments and
no invented tax rules. Every figure comes from aera.reports or aera.cashbasis. When a report cannot
be computed, the result carries the reason and no rows: a missing figure is never shown as zero.
"""
from dataclasses import dataclass
from decimal import Decimal

from aera import books_check as _books_check
from aera import cashbasis, cashflow_indirect, export, reports, tax_basis
from aera.dashboard import postings_to_splits

REPORTS = (
    ("profit_and_loss", "Profit and Loss"),
    ("balance_sheet", "Balance Sheet"),
    ("general_ledger", "General Ledger"),
    ("trial_balance", "Trial Balance"),
    ("cash_flow", "Cash Flow"),
    ("books_check", "Books Check"),
)
EXPORT_FORMATS = ("csv", "html", "xlsx", "pdf")
BASES = ("accrual", "cash", "tax")
NO_TYPES_REASON = ("This company file has no saved account types (it was created before they were "
                   "recorded), so this report cannot be computed for it.")


@dataclass(frozen=True)
class ReportResult:
    kind: str
    title: str
    rows: tuple = ()  # header row first; empty when there is no data or the report is unavailable
    state: str = "ok"  # "ok", "no data" or "unavailable"
    reason: str = ""
    # Account id per row (same index as rows), or None when the row cannot be drilled to an account.
    drill_accounts: tuple = ()
    source_revision: int = 0
    basis: str = "accrual"
    # Multiple account ids per row when a row is a total of several accounts (cash flow categories).
    drill_targets: tuple = ()

    @property
    def exportable(self):
        return self.state == "ok" and bool(self.rows)


def _title(kind, start, end, demo, basis="accrual"):
    label = dict(REPORTS)[kind]
    flag = " [DEMO]" if demo else ""
    period = (f"as of {end}" if kind in ("balance_sheet", "trial_balance", "books_check")
              else f"{start} to {end}")
    suffix = "" if basis == "accrual" else (f" ({basis} basis)" if basis == "cash" else " (tax basis, draft)")
    return f"{label} {period}{suffix}{flag}"


def _money(value):
    return f"{Decimal(value):.2f}"


def _unavailable(kind, title, reason, *, basis="accrual", source_revision=0):
    return ReportResult(kind, title, (), "unavailable", reason, (), source_revision, basis, ())


def splits_from_postings(postings):
    """Saved posting dicts to Split objects, preserving an optional third split item of dimensions."""
    result = []
    for posting in postings:
        for index, item in enumerate(posting["splits"]):
            account, value = item[0], item[1]
            dimensions = item[2] if len(item) > 2 and isinstance(item[2], dict) else {}
            result.append(reports.Split(f"{posting['command_id']}:{index}", posting["command_id"],
                                        posting["posted_on"], account, Decimal(str(value)),
                                        dimensions=dict(dimensions)))
    return result


def build_report(kind, postings, *, start, end, types, names, demo, account=None, cash_accounts=(),
                 hide_zero=False, receivables_book=None, links=None, basis="accrual",
                 source_revision=0, filters=None, tax_adjustments=None, prepaids=()):
    """Run one report. Accrual reads saved postings; cash reads saved AR/AP/fee/prepaid records;
    tax is a draft presentation over accrual net income with explicit caller adjustments.
    hide_zero removes exact zero account rows from P&L, balance sheet and trial balance."""
    if kind not in dict(REPORTS):
        raise ValueError(f"unknown report {kind!r}")
    if basis not in BASES:
        raise ValueError(f"unknown accounting basis {basis!r}; choose accrual, cash or tax")
    if type(source_revision) is not int or source_revision < 0:
        raise ValueError("source_revision must be a nonnegative integer")
    title = _title(kind, start, end, demo, basis)
    if start > end:
        return _unavailable(kind, title, "The start date is after the end date.", basis=basis,
                            source_revision=source_revision)
    splits = splits_from_postings(postings)
    if kind == "books_check":
        if basis != "accrual":
            return _unavailable(kind, title, "Books Check uses the saved ledger and is accrual only.",
                                basis=basis, source_revision=source_revision)
        return _books_check_report(splits, types, end, names, title, cash_accounts, receivables_book,
                                   links, source_revision)
    if basis != "accrual" and kind != "profit_and_loss":
        return _unavailable(kind, title, f"The {basis} basis is available for Profit and Loss only.",
                            basis=basis, source_revision=source_revision)
    if basis == "cash":
        return _cash_profit_and_loss(receivables_book, prepaids, start, end, names, title,
                                     source_revision)
    if basis == "tax":
        if not types:
            return _unavailable(kind, title, NO_TYPES_REASON, basis=basis,
                                source_revision=source_revision)
        return _tax_profit_and_loss(splits, types, start, end, names, title, tax_adjustments,
                                    source_revision)
    if not postings:
        return ReportResult(kind, title, (), "no data", "No data yet: nothing has been posted to this company.",
                            (), source_revision, basis, ())
    try:
        if kind == "trial_balance":
            return _trial_balance(splits, end, names, title, hide_zero, source_revision, filters)
        if kind == "general_ledger":
            return _general_ledger(splits, account, start, end, names, title, source_revision, filters)
        if not types:
            return _unavailable(kind, title, NO_TYPES_REASON, basis=basis,
                                source_revision=source_revision)
        if kind == "profit_and_loss":
            return _profit_and_loss(splits, types, start, end, names, title, hide_zero,
                                    source_revision, filters)
        if kind == "balance_sheet":
            return _balance_sheet(splits, types, end, names, title, hide_zero, source_revision, filters)
        return _cash_flow(splits, types, cash_accounts, start, end, names, title, source_revision,
                          filters)
    except reports.ReportError as error:
        return _unavailable(kind, title, str(error), basis=basis, source_revision=source_revision)


def _books_check_report(splits, types, end, names, title, cash_accounts, receivables_book, links,
                        source_revision=0):
    result = _books_check.books_check(splits, types, end, source_revision,
                                      receivables_book=receivables_book, links=links,
                                      cash_accounts=cash_accounts if cash_accounts else None)
    words = {True: "passed", False: "failed", None: "not available"}
    rows = [["Check", "Result", "Detail"]]
    for check in result.checks:
        rows.append([check.name, words[check.ok], check.detail])
    return ReportResult("books_check", title, tuple(rows), drill_accounts=(None,) * len(rows),
                        source_revision=source_revision, basis="accrual",
                        drill_targets=(None,) * len(rows))


def _cash_profit_and_loss(receivables_book, prepaids, start, end, names, title, source_revision):
    if receivables_book is None and not prepaids:
        return ReportResult("profit_and_loss", title, (), "no data",
                            "No saved settlement records are available for cash basis.", (),
                            source_revision, "cash", ())
    try:
        summary = cashbasis.saved_cash_basis(receivables_book, start, end, prepaids=prepaids)
    except cashbasis.CashBasisError as error:
        return _unavailable("profit_and_loss", title, str(error), basis="cash",
                            source_revision=source_revision)
    rows = [["Section", "Account", "Amount"],
            ["Cash receipts", "Customer payments received", _money(summary.receipts)],
            ["Cash receipts", "Customer refunds", _money(-summary.refunds)],
            ["Cash receipts", "Customer credits applied", _money(-summary.credits)],
            ["Cash receipts", "Cash-basis revenue", _money(summary.revenue)],
            ["Cash paid", "Vendor bill payments", _money(-summary.bill_payments)],
            ["Cash paid", "Vendor credits and refunds", _money(summary.vendor_credits)],
            ["Cash paid", "Merchant fees", _money(-summary.merchant_fees)],
            ["Cash paid", "Prepayments paid", _money(-summary.prepayments)],
            ["Cash paid", "Cash-basis expenses", _money(summary.expenses)],
            ["Net income", "Net income (cash basis)", _money(summary.net_income)]]
    if summary.undated:
        rows.append(["Not recognized", "Undated saved records excluded", str(len(summary.undated))])
    result = ReportResult("profit_and_loss", title, tuple(rows), source_revision=source_revision,
                          basis="cash", drill_targets=(None,) * len(rows),
                          drill_accounts=(None,) * len(rows))
    return result


def _tax_profit_and_loss(splits, types, start, end, names, title, tax_adjustments, source_revision):
    if tax_adjustments is None:
        return _unavailable("profit_and_loss", title,
                            "Tax basis needs typed adjustments; pass an empty list for no adjustments.",
                            basis="tax", source_revision=source_revision)
    try:
        pnl = reports.profit_and_loss(splits, types, start, end, source_revision)
        presented = tax_basis.tax_basis_presentation(pnl.net_income, list(tax_adjustments))
    except (reports.ReportError, tax_basis.TaxBasisError) as error:
        return _unavailable("profit_and_loss", title, str(error), basis="tax",
                            source_revision=source_revision)
    rows = [["Section", "Item", "Amount", "Source"],
            ["Management", "Management net income (accrual)", _money(presented["management_income"]), "Saved postings"]]
    for line in presented["lines"]:
        rows.append(["Adjustment", line["label"], _money(line["amount"]), line["source"]])
    rows.append(["Adjustment", "Total adjustments", _money(presented["total_adjustment"]), "Sum of typed lines"])
    rows.append(["Tax basis (DRAFT)", "Tax-adjusted income", _money(presented["tax_adjusted_income"]),
                 "Management income plus typed adjustments"])
    return ReportResult("profit_and_loss", title, tuple(rows), source_revision=source_revision,
                        basis="tax", drill_accounts=(None,) * len(rows),
                        drill_targets=(None,) * len(rows))


def _label(account, names):
    return names.get(account) or account


def _trial_balance(splits, end, names, title, hide_zero=False, source_revision=0, filters=None):
    tb = reports.trial_balance(splits, end, source_revision=source_revision, filters=filters)
    rows = [["Account", "Balance"]]
    accounts = [None]
    for account, figure in sorted(tb.balances.items()):
        if hide_zero and figure.amount == 0:
            continue
        rows.append([_label(account, names), _money(figure.amount)])
        accounts.append(account)
    return ReportResult("trial_balance", title, tuple(rows), drill_accounts=tuple(accounts),
                        source_revision=source_revision, basis="accrual",
                        drill_targets=tuple((a,) if a else None for a in accounts))


def _general_ledger(splits, account, start, end, names, title, source_revision=0, filters=None):
    if not account:
        return _unavailable("general_ledger", title, "Choose an account to run the General Ledger.",
                            source_revision=source_revision)
    gl = reports.general_ledger(splits, account, start, end, source_revision=source_revision,
                                filters=filters)
    rows = [["Date", "Transaction", "Amount", "Balance"],
            ["", "Opening balance", "", _money(gl.opening_balance)]]
    rows += [[line.date, line.transaction_id, _money(line.amount), _money(line.running_balance)]
             for line in gl.lines]
    rows.append(["", "Closing balance", "", _money(gl.closing_balance)])
    accounts = [None, None] + [account] * len(gl.lines) + [None]
    return ReportResult("general_ledger", title, tuple(rows), drill_accounts=tuple(accounts),
                        source_revision=source_revision, basis="accrual",
                        drill_targets=tuple((a,) if a else None for a in accounts))


def _profit_and_loss(splits, types, start, end, names, title, hide_zero=False, source_revision=0,
                     filters=None):
    pnl = reports.profit_and_loss(splits, types, start, end, source_revision=source_revision,
                                  filters=filters)
    rows = [["Section", "Account", "Amount"]]
    accounts = [None]
    for section, figures in (("Income", pnl.income), ("Expense", pnl.expenses)):
        for account, figure in sorted(figures.items()):
            if hide_zero and figure.amount == 0:
                continue
            rows.append([section, _label(account, names), _money(figure.amount)])
            accounts.append(account)
    rows.append(["Net income", "", _money(pnl.net_income)])
    accounts.append(None)
    return ReportResult("profit_and_loss", title, tuple(rows), drill_accounts=tuple(accounts),
                        source_revision=source_revision, basis="accrual",
                        drill_targets=tuple((a,) if a else None for a in accounts))


def _balance_sheet(splits, types, end, names, title, hide_zero=False, source_revision=0, filters=None):
    bs = reports.balance_sheet(splits, types, end, source_revision=source_revision, filters=filters)
    rows = [["Section", "Account", "Amount"]]
    accounts = [None]
    for section, figures in (("Asset", bs.assets), ("Liability", bs.liabilities), ("Equity", bs.equity)):
        for account, figure in sorted(figures.items()):
            if hide_zero and figure.amount == 0:
                continue
            rows.append([section, _label(account, names), _money(figure.amount)])
            accounts.append(account)
    rows.append(["Current earnings", "", _money(bs.current_earnings)])
    rows.append(["Total assets", "", _money(bs.total_assets)])
    rows.append(["Total liabilities and equity", "",
                 _money(bs.total_liabilities + bs.total_equity + bs.current_earnings)])
    earnings_accounts = tuple(sorted(a for a, t in types.items() if t in ("INCOME", "EXPENSE")))
    accounts += [None, None, None]
    targets = [(a,) if a else None for a in accounts]
    targets[-3] = earnings_accounts or None
    return ReportResult("balance_sheet", title, tuple(rows), drill_accounts=tuple(accounts),
                        source_revision=source_revision, basis="accrual", drill_targets=tuple(targets))


def _cash_flow(splits, types, cash_accounts, start, end, names, title, source_revision=0, filters=None):
    cash = set(cash_accounts)
    if not cash:
        return _unavailable("cash_flow", title, "No cash accounts are identified for this company.",
                            source_revision=source_revision)
    categories = reports.default_cash_flow_categories(types)
    cf = reports.cash_flow_statement(splits, cash, categories, start, end,
                                     source_revision=source_revision, filters=filters)
    rows = [["Section", "Amount"],
            ["Opening cash", _money(cf.opening_cash)],
            ["Operating", _money(cf.operating.amount)],
            ["Investing", _money(cf.investing.amount)],
            ["Financing", _money(cf.financing.amount)],
            ["Net change in cash", _money(cf.net_change)],
            ["Closing cash", _money(cf.closing_cash)]]
    targets = [None, None, cf.operating.account_ids or None, cf.investing.account_ids or None,
               cf.financing.account_ids or None, None, None]
    return ReportResult("cash_flow", title, tuple(rows), drill_accounts=(None,) * len(rows),
                        source_revision=source_revision, basis="accrual", drill_targets=tuple(targets))


def cash_flow_reconciliation(splits, types, cash_accounts, start, end, source_revision=0, *,
                             filters=None, noncash_adjustments=None):
    """Direct and indirect cash flow with an explicit difference row. A mismatch is reported."""
    cash = set(cash_accounts)
    if not cash:
        raise reports.ReportError("No cash accounts are identified for this company.")
    categories = reports.default_cash_flow_categories(types)
    direct = reports.cash_flow_statement(splits, cash, categories, start, end,
                                         source_revision=source_revision, filters=filters)
    pnl = reports.profit_and_loss(splits, types, start, end, source_revision=source_revision,
                                  filters=filters)
    filtered = reports.apply_dimension_filters(splits, filters)
    working = sum((s.amount for s in filtered
                   if start <= s.date <= end and types.get(s.account) in ("RECEIVABLE", "PAYABLE", "CREDIT")),
                  Decimal("0"))
    adjustments = dict(noncash_adjustments or {})
    indirect = cashflow_indirect.indirect_cash_flow(
        direct.opening_cash, pnl.net_income, adjustments, {"working_capital_change": -working},
        direct.investing.amount, direct.financing.amount)
    reconciliation = cashflow_indirect.reconcile_to_direct(indirect, direct.closing_cash)
    return {"direct": direct, "indirect": indirect, "reconciliation": reconciliation,
            "net_income": pnl.net_income, "working_capital_change": -working,
            "noncash_adjustments": adjustments}


def cash_flow_reconciliation_rows(result):
    """Table rows for cash_flow_reconciliation(), including the unforced difference line."""
    indirect = result["indirect"]
    reconciliation = result["reconciliation"]
    rows = [["Section", "Amount"],
            ["Indirect: net income", _money(result["net_income"])]]
    for label, amount in sorted(result["noncash_adjustments"].items()):
        rows.append([f"Indirect: {label}", _money(amount)])
    rows += [["Indirect: working capital change", _money(result["working_capital_change"])],
             ["Indirect: operating cash flow", _money(indirect["operating"])],
             ["Indirect: investing cash flow", _money(indirect["investing"])],
             ["Indirect: financing cash flow", _money(indirect["financing"])],
             ["Indirect: net change in cash", _money(indirect["net_change"])],
             ["Indirect: closing cash", _money(indirect["closing"])],
             ["Direct: closing cash", _money(reconciliation["direct_closing"])],
             ["Difference (indirect minus direct)", _money(reconciliation["difference"])],
             ["Ties", "yes" if reconciliation["ties"] else "no"]]
    return tuple(rows)


@dataclass(frozen=True)
class DrillRow:
    """One saved posting split on an account, in ledger sign (debit positive, credit negative)."""
    date: str
    description: str
    transaction_id: str
    amount: Decimal
    other_accounts: tuple  # ((account_id, Decimal amount), ...) from the same posting


def drilldown(postings, account, start, end, filters=None):
    """Saved splits for one account or a tuple of accounts from start to end (inclusive). Refuses a
    missing account, bad period or bad dimension filters. Amounts are exact Decimals in ledger sign."""
    if isinstance(account, str):
        accounts = (account,)
    elif isinstance(account, (tuple, list)):
        accounts = tuple(account)
    else:
        accounts = ()
    if not accounts or any(not isinstance(a, str) or not a for a in accounts):
        raise ValueError("choose an account to drill into")
    if start > end:
        raise ValueError("the start date is after the end date")
    if filters:
        for name, value in filters.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(value, str) or not value:
                raise ValueError("dimension filters need non-blank string names and values")
    wanted = set(accounts)
    rows = []
    for posting in postings:
        if not start <= posting["posted_on"] <= end:
            continue
        splits = posting["splits"]
        for index, item in enumerate(splits):
            split_account, value = item[0], item[1]
            dimensions = item[2] if len(item) > 2 and isinstance(item[2], dict) else {}
            if split_account not in wanted:
                continue
            if filters and any((dimensions.get(name) or reports.UNASSIGNED) != value
                               for name, value in filters.items()):
                continue
            others = tuple((other[0], Decimal(str(other[1])))
                           for other_index, other in enumerate(splits)
                           if other_index != index)
            rows.append(DrillRow(posting["posted_on"], posting.get("description", ""),
                                 posting["command_id"], Decimal(str(value)), others))
    return tuple(rows)


def export_report(result, fmt, footnotes=()):
    """Export bytes for a report. Text formats are returned as str, binary formats as bytes.

    footnotes is an optional list of company footnote lines added below the table.
    """
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"unknown export format {fmt!r}")
    if not result.exportable:
        raise ValueError("this report has no figures to export")
    rows = [list(r) for r in result.rows]
    notes = tuple(footnotes or ())
    if fmt == "csv":
        return export.to_csv(rows, footnotes=notes)
    if fmt == "html":
        return export.to_html(rows, result.title, footnotes=notes)
    if fmt == "xlsx":
        return export.to_xlsx(rows, result.title, footnotes=notes)
    return export.to_pdf(rows, result.title, footnotes=notes)

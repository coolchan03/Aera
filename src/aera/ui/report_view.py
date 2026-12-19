"""Report screens' data. No Qt here.

Runs the existing functions in aera.reports over saved postings and shapes the results into rows for
the table and the exporters in aera.export. Every figure comes from aera.reports. When a report cannot
be computed, the result carries the reason and no rows: a missing figure is never shown as zero.
"""
from dataclasses import dataclass
from decimal import Decimal

from aera import books_check as _books_check
from aera import export, reports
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

    @property
    def exportable(self):
        return self.state == "ok" and bool(self.rows)


def _title(kind, start, end, demo):
    label = dict(REPORTS)[kind]
    flag = " [DEMO]" if demo else ""
    period = (f"as of {end}" if kind in ("balance_sheet", "trial_balance", "books_check")
              else f"{start} to {end}")
    return f"{label} {period}{flag}"


def _money(value):
    return f"{Decimal(value):.2f}"


def _unavailable(kind, title, reason):
    return ReportResult(kind, title, (), "unavailable", reason)


def build_report(kind, postings, *, start, end, types, names, demo, account=None, cash_accounts=(),
                 hide_zero=False, receivables_book=None, links=None):
    """Run one report. postings are saved posting records; types maps account id to ASSET, LIABILITY,
    EQUITY, INCOME or EXPENSE (empty when the company does not provide them). hide_zero removes exact
    zero account rows from P&L, balance sheet and trial balance; section totals and headers are kept.
    receivables_book and links are used only by the Books Check."""
    if kind not in dict(REPORTS):
        raise ValueError(f"unknown report {kind!r}")
    title = _title(kind, start, end, demo)
    if start > end:
        return _unavailable(kind, title, "The start date is after the end date.")
    splits = postings_to_splits(postings)
    if kind == "books_check":
        return _books_check_report(splits, types, end, names, title, cash_accounts, receivables_book,
                                   links)
    if not postings:
        return ReportResult(kind, title, (), "no data", "No data yet: nothing has been posted to this company.")
    try:
        if kind == "trial_balance":
            return _trial_balance(splits, end, names, title, hide_zero)
        if kind == "general_ledger":
            return _general_ledger(splits, account, start, end, names, title)
        if not types:
            return _unavailable(kind, title, NO_TYPES_REASON)
        if kind == "profit_and_loss":
            return _profit_and_loss(splits, types, start, end, names, title, hide_zero)
        if kind == "balance_sheet":
            return _balance_sheet(splits, types, end, names, title, hide_zero)
        return _cash_flow(splits, types, cash_accounts, start, end, names, title)
    except reports.ReportError as error:
        return _unavailable(kind, title, str(error))


def _books_check_report(splits, types, end, names, title, cash_accounts, receivables_book, links):
    result = _books_check.books_check(splits, types, end, 0, receivables_book=receivables_book, links=links,
                                      cash_accounts=cash_accounts if cash_accounts else None)
    words = {True: "passed", False: "failed", None: "not available"}
    rows = [["Check", "Result", "Detail"]]
    for check in result.checks:
        rows.append([check.name, words[check.ok], check.detail])
    return ReportResult("books_check", title, tuple(rows),
                        drill_accounts=(None,) * len(rows))


def _label(account, names):
    return names.get(account) or account


def _trial_balance(splits, end, names, title, hide_zero=False):
    tb = reports.trial_balance(splits, end, source_revision=0)
    rows = [["Account", "Balance"]]
    accounts = [None]
    for account, figure in sorted(tb.balances.items()):
        if hide_zero and figure.amount == 0:
            continue
        rows.append([_label(account, names), _money(figure.amount)])
        accounts.append(account)
    return ReportResult("trial_balance", title, tuple(rows), drill_accounts=tuple(accounts))


def _general_ledger(splits, account, start, end, names, title):
    if not account:
        return _unavailable("general_ledger", title, "Choose an account to run the General Ledger.")
    gl = reports.general_ledger(splits, account, start, end, source_revision=0)
    rows = [["Date", "Transaction", "Amount", "Balance"],
            ["", "Opening balance", "", _money(gl.opening_balance)]]
    rows += [[line.date, line.transaction_id, _money(line.amount), _money(line.running_balance)]
             for line in gl.lines]
    rows.append(["", "Closing balance", "", _money(gl.closing_balance)])
    return ReportResult("general_ledger", title, tuple(rows), drill_accounts=(None,) * len(rows))


def _profit_and_loss(splits, types, start, end, names, title, hide_zero=False):
    pnl = reports.profit_and_loss(splits, types, start, end, source_revision=0)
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
    return ReportResult("profit_and_loss", title, tuple(rows), drill_accounts=tuple(accounts))


def _balance_sheet(splits, types, end, names, title, hide_zero=False):
    bs = reports.balance_sheet(splits, types, end, source_revision=0)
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
    accounts += [None, None, None]
    return ReportResult("balance_sheet", title, tuple(rows), drill_accounts=tuple(accounts))


def _cash_flow(splits, types, cash_accounts, start, end, names, title):
    cash = set(cash_accounts)
    if not cash:
        return _unavailable("cash_flow", title, "No cash accounts are identified for this company.")
    categories = reports.default_cash_flow_categories(types)
    cf = reports.cash_flow_statement(splits, cash, categories, start, end, source_revision=0)
    rows = [["Section", "Amount"],
            ["Opening cash", _money(cf.opening_cash)],
            ["Operating", _money(cf.operating.amount)],
            ["Investing", _money(cf.investing.amount)],
            ["Financing", _money(cf.financing.amount)],
            ["Net change in cash", _money(cf.net_change)],
            ["Closing cash", _money(cf.closing_cash)]]
    # Cash flow rows are section totals only; no account detail rows exist, so hide_zero hides nothing here.
    return ReportResult("cash_flow", title, tuple(rows), drill_accounts=(None,) * len(rows))


@dataclass(frozen=True)
class DrillRow:
    """One saved posting split on an account, in ledger sign (debit positive, credit negative)."""
    date: str
    description: str
    transaction_id: str
    amount: Decimal
    other_accounts: tuple  # ((account_id, Decimal amount), ...) from the same posting


def drilldown(postings, account, start, end):
    """Saved splits for one account from start to end (inclusive), in saved order. Refuses a missing
    account or a period whose start is after its end. Amounts are exact Decimals in ledger sign."""
    if not account or not isinstance(account, str):
        raise ValueError("choose an account to drill into")
    if start > end:
        raise ValueError("the start date is after the end date")
    rows = []
    for posting in postings:
        if not start <= posting["posted_on"] <= end:
            continue
        splits = posting["splits"]
        for index, (split_account, value) in enumerate(splits):
            if split_account != account:
                continue
            others = tuple((other_account, Decimal(str(other_value)))
                           for other_index, (other_account, other_value) in enumerate(splits)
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

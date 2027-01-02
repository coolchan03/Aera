"""Report screens' data. No Qt here.

Runs the existing functions in aera.reports over saved postings and shapes the results into rows for
the table and the exporters in aera.export. Every figure comes from aera.reports. When a report cannot
be computed, the result carries the reason and no rows: a missing figure is never shown as zero.
"""
from dataclasses import dataclass, replace
import re
from datetime import date
from decimal import Decimal

from aera import export, reports
from aera.dashboard import postings_to_splits
from aera.formulas import FormulaDivisionError, FormulaError, evaluate
from aera.periods import PeriodError, monthly_periods, quarterly_periods

REPORTS = (
    ("profit_and_loss", "Profit and Loss"),
    ("balance_sheet", "Balance Sheet"),
    ("general_ledger", "General Ledger"),
    ("general_ledger_all", "General Ledger, All Accounts"),
    ("account_list", "Account List"),
    ("customer_contacts", "Customer Contact List"),
    ("vendor_contacts", "Vendor Contact List"),
    ("trial_balance", "Trial Balance"),
    ("cash_flow", "Cash Flow"),
    ("by_customer", "Sales by Customer"),
    ("by_vendor", "Purchases by Vendor"),
    ("sales_by_item", "Sales by Item"),
    ("purchases_by_item", "Purchases by Item"),
    ("sales_by_rep", "Sales by Sales Rep"),
    ("vendors_1099", "1099 Vendors and W-9s"),
    ("positive_pay", "Positive Pay (Issued Checks)"),
    ("profit_and_loss_vs_last_year", "Profit and Loss vs Year Before"),
    ("balance_sheet_vs_last_year", "Balance Sheet vs Year Before"),
    ("cash_basis_profit_and_loss", "Profit and Loss, Cash Basis"),
    ("ar_aging", "Accounts Receivable Aging"),
    ("ap_aging", "Accounts Payable Aging"),
    ("open_invoices", "Open Invoices"),
    ("open_bills", "Unpaid Bills"),
    ("customer_statements", "Customer Statements"),
    ("customer_statement", "Statement for One Customer"),
    ("printed_invoice", "Printed Invoice or Bill"),
    ("packing_slip", "Packing Slip"),
    ("printed_order", "Printed Estimate or Purchase Order"),
    ("inventory_valuation", "Inventory Valuation"),
    ("reconciliation_report", "Bank Reconciliation"),
    ("journal", "Journal"),
    ("audit_trail", "Audit Trail"),
    ("unemployment", "State Unemployment by Quarter"),
    ("federal_deposits", "Federal Payroll Deposits"),
    ("tip_credit", "Employer Tip Credit (Form 8846)"),
    ("form_figures", "Payroll Form Figures (941, 940, W-2)"),
    ("state_programs", "State Payroll Programs by Quarter"),
    ("state_wage_detail", "State Wage Detail by Quarter"),
    ("bank_duplicates", "Possible Duplicate Bank Lines"),
    ("sales_tax_figures", "Sales Tax Source Figures"),
    ("backup_withholding", "Backup Withholding (Form 945 figures)"),
    ("by_job", "Profit and Loss by Job"),
    ("by_project", "Profit and Loss by Project"),
    ("by_class", "Profit and Loss by Class"),
    ("by_department", "Profit and Loss by Department"),
    ("by_location", "Profit and Loss by Location"),
    ("by_fund", "Profit and Loss by Fund"),
    ("by_custom", "Profit and Loss by Custom Field"),
)
TAG_REPORTS = {"by_job": "job", "by_project": "project", "by_class": "class",
               "by_department": "department", "by_location": "location", "by_fund": "fund", "by_custom": "custom"}
_TAG = re.compile(r"\[(job|project|class|department|location|fund|custom):\s*([^\]]+?)\s*\]", re.IGNORECASE)
TAG_WORDS = tuple(TAG_REPORTS.values())


def tag_report_label(name):
    return f"Profit and Loss by {name}"


def posting_tags(posting, line=None):
    """The job, project, class, department, location and fund of one saved entry: tags set on the entry (the "tags" key that
    services adds from the entry_tags records) win over [Job: x] style tags in its description. With line, a position
    in its splits, the tags of that one line, which win over the entry's."""
    found = {m.group(1).lower(): m.group(2) for m in _TAG.finditer(posting.get("description") or "")}
    found.update({word: value for word, value in (posting.get("tags") or {}).items() if value})
    if line is not None:
        found.update((posting.get("line_tags") or {}).get(line, {}))
    return found
EXPORT_FORMATS = ("csv", "html", "xlsx", "pdf")
COLUMN_CHOICES = (("total", "Total only"), ("percent", "Total and percent"), ("year", "Years"), ("quarter", "Quarters"), ("month", "Months"))
MAX_PERIOD_COLUMNS = 60
# Leading text columns of each report that can be compared across periods. Other columns are amounts.
_LABEL_COLUMNS = {"profit_and_loss": 2, "balance_sheet": 2, "trial_balance": 1, "cash_flow": 1}
_FLOW_REPORTS = ("profit_and_loss", "cash_flow")  # only flows add up to a Total column
NO_TYPES_REASON = ("This company file has no saved account types (it was created before they were "
                   "recorded), so this report cannot be computed for it.")


@dataclass(frozen=True)
class ReportResult:
    kind: str
    title: str
    rows: tuple = ()  # header row first; empty when there is no data or the report is unavailable
    state: str = "ok"  # "ok", "no data" or "unavailable"
    reason: str = ""
    amount_columns: int = 1  # number of trailing amount columns
    ids: tuple = ()  # general ledger: the entry behind each row ("" for a balance row)
    logo: bytes = b""  # printed documents only

    @property
    def exportable(self):
        return self.state == "ok" and bool(self.rows)


def _title(kind, start, end, demo, label=""):
    label = label or dict(REPORTS)[kind]
    flag = " [DEMO]" if demo else ""
    period = f"as of {end}" if kind in ("balance_sheet", "trial_balance") else f"{start} to {end}"
    return f"{label} {period}{flag}"


_PERCENT_OF = {"profit_and_loss": ("Total income", "% of income"),
               "balance_sheet": ("Total assets", "% of assets")}


def _with_percent(result):
    """Each amount beside its share of total income (profit and loss) or total assets (balance sheet)."""
    if result.state != "ok":
        return result
    if result.kind not in _PERCENT_OF:
        return _unavailable(result.kind, result.title, "Percent is shown on Profit and Loss and Balance Sheet.")
    label, heading = _PERCENT_OF[result.kind]
    base = next((Decimal(row[-1]) for row in result.rows[1:] if row[0] == label), Decimal("0"))
    share = lambda amount: f"{Decimal(amount) * 100 / base:.1f}" if base else ""
    rows = [(*result.rows[0], heading)] + [(*row, share(row[-1])) for row in result.rows[1:]]
    return replace(result, rows=tuple(rows), amount_columns=2)


def _money(value):
    value = Decimal(value)
    return f"{value if value else Decimal('0'):.2f}"  # never "-0.00"


def _unavailable(kind, title, reason):
    return ReportResult(kind, title, (), "unavailable", reason)


def build_report(kind, postings, *, start, end, types, names, demo, account=None, cash_accounts=(),
                 columns="total", fiscal_start_month=1, signed=False, tag_names=None):
    """Run one report. postings are saved posting records; types maps account id to ASSET, LIABILITY,
    EQUITY, INCOME or EXPENSE (empty when the company does not provide them). columns other than "total"
    gives one column per fiscal year, fiscal quarter or month between start and end. tag_names holds the company's
    own kinds of tag (id to name); each has a report called by_ and its id."""
    own_tag = (tag_names or {}).get(kind[3:]) if kind.startswith("by_") else None
    if columns not in dict(COLUMN_CHOICES):
        raise ValueError(f"unknown column choice {columns!r}")
    if own_tag and columns != "total":
        return _unavailable(kind, _title(kind, start, end, demo, tag_report_label(own_tag)),
                            "This report shows a total only.")
    if columns == "percent":
        return _with_percent(build_report(kind, postings, start=start, end=end, types=types, names=names, demo=demo,
                                          account=account, cash_accounts=cash_accounts,
                                          fiscal_start_month=fiscal_start_month))
    if columns != "total":
        return _compare(kind, postings, columns, fiscal_start_month, start=start, end=end, types=types,
                        names=names, demo=demo, cash_accounts=cash_accounts)
    if not own_tag and kind not in dict(REPORTS):
        raise ValueError(f"unknown report {kind!r}")
    title = _title(kind, start, end, demo, tag_report_label(own_tag) if own_tag else "")
    if start > end:
        return _unavailable(kind, title, "The start date is after the end date.")
    if not postings:
        return ReportResult(kind, title, (), "no data", "No data yet: nothing has been posted to this company.")
    splits = postings_to_splits(postings)
    try:
        if kind == "trial_balance":
            return _trial_balance(splits, end, names, title, types or {}, signed, fiscal_start_month)
        if kind == "general_ledger":
            return _general_ledger(splits, account, start, end, names, title, postings)
        if kind == "general_ledger_all":
            return _general_ledger_all(splits, start, end, names, title, postings)
        if not types:
            return _unavailable(kind, title, NO_TYPES_REASON)
        if kind == "profit_and_loss":
            return _profit_and_loss(splits, types, start, end, names, title)
        if kind == "balance_sheet":
            return _balance_sheet(splits, types, end, names, title, fiscal_start_month)
        if own_tag or kind in TAG_REPORTS:
            return _by_tag(kind, postings, splits, types, start, end, names, title, own_tag)
        return _cash_flow(splits, types, cash_accounts, start, end, names, title)
    except reports.ReportError as error:
        return _unavailable(kind, title, str(error))


def _periods(start, end, grain, fiscal_start_month):
    """(label, start, end) for each period that overlaps start..end, clipped to it and marked "(part)"."""
    first, last = date.fromisoformat(start).year - 1, date.fromisoformat(end).year
    out = []
    for year in range(first, last + 1):
        months = monthly_periods(year, fiscal_start_month)
        if grain == "month":
            found = [(p.label, p.start, p.end) for p in months]
        elif grain == "quarter":
            found = [(p.label, p.start, p.end) for p in quarterly_periods(year, fiscal_start_month)]
        else:
            label = str(year) if fiscal_start_month == 1 else f"FY{year}"
            found = [(label, months[0].start, months[-1].end)]
        for label, low, high in found:
            if high < start or low > end:
                continue
            clipped = low < start or high > end
            out.append((f"{label} (part)" if clipped else label, max(low, start), min(high, end)))
    return out


def _compare(kind, postings, grain, fiscal_start_month, *, start, end, types, names, demo, cash_accounts):
    """The single-period report run once per period, merged by account id (never by name)."""
    def single(low, high):
        return build_report(kind, postings, start=low, end=high, types=types, names={}, demo=demo,
                            cash_accounts=cash_accounts, signed=True, fiscal_start_month=fiscal_start_month)

    heading = f"by {grain}"
    if kind not in _LABEL_COLUMNS:
        title = dict(REPORTS).get(kind, kind)
        return _unavailable(kind, title, f"{title} has no comparison columns. Choose Total only.")
    title = f"{dict(REPORTS)[kind]} {heading} {start} to {end}" + (" [DEMO]" if demo else "")
    if start > end:
        return _unavailable(kind, title, "The start date is after the end date.")
    whole = single(start, end)  # every account and section that appears anywhere in the range
    if whole.state != "ok":
        return replace(whole, title=title)
    try:
        periods = _periods(start, end, grain, fiscal_start_month)
    except PeriodError as error:
        return _unavailable(kind, title, str(error))
    if len(periods) > MAX_PERIOD_COLUMNS:
        return _unavailable(kind, title, f"This range has {len(periods)} {grain} columns; the limit is "
                                         f"{MAX_PERIOD_COLUMNS}. Choose a shorter range or longer periods.")
    width = _LABEL_COLUMNS[kind]
    results = []
    for _label_text, low, high in periods:
        result = single(low, high)
        if result.state != "ok":
            return _unavailable(kind, title, result.reason)
        results.append({tuple(row[:width]): row[width] for row in result.rows[1:]})
    total = kind in _FLOW_REPORTS
    header = tuple(whole.rows[0][:width]) + tuple(p[0] for p in periods) + (("Total",) if total else ())
    body = []
    for row in whole.rows[1:]:
        key = tuple(row[:width])
        labels = list(key)
        if kind == "trial_balance":
            labels[0] = _label(key[0], names)
        elif width == 2:
            labels[1] = _label(key[1], names) if key[1] else ""
        values = [found.get(key, "0.00") for found in results] + ([row[width]] if total else [])
        body.append(tuple(labels + values))
    return ReportResult(kind, title, (header,) + tuple(body), amount_columns=len(header) - width)


def _label(account, names):
    return names.get(account) or account


TYPE_ORDER = ("BANK", "CASH", "ASSET", "RECEIVABLE", "PAYABLE", "CREDIT", "LIABILITY", "EQUITY", "INCOME", "EXPENSE")


def _by_name(figures, names):
    return sorted(figures.items(), key=lambda item: (str(_label(item[0], names)).casefold(), item[0]))


_EARLIER = "earlier-years"  # not an account id


def _year_opened(end, fiscal_start_month):
    last = date.fromisoformat(end)
    return date(last.year - (last.month < fiscal_start_month), fiscal_start_month, 1).isoformat()


def _trial_balance(splits, end, names, title, types, signed=False, fiscal_start_month=1):
    """Debit and credit columns in chart order. signed gives one balance column, for period comparisons.

    Income and expense accounts show this fiscal year only; earlier years' profit is one equity line, as on the
    balance sheet, with no closing entry."""
    balances = dict(reports.trial_balance(splits, end, source_revision=0).balances)
    opened = _year_opened(end, fiscal_start_month)
    old = [s for s in splits if s.date < opened
           and reports.BALANCE_SHEET_SECTION.get(types.get(s.account, "")) in ("INCOME", "EXPENSE")]
    if old:
        gone = {s.split_id for s in old}
        for account in {s.account for s in old}:
            kept = [i for i in balances[account].split_ids if i not in gone]
            amount = balances.pop(account).amount - sum((s.amount for s in old if s.account == account), Decimal("0"))
            if kept:
                balances[account] = reports.Figure(amount, tuple(kept))
        earlier = sum((s.amount for s in old), Decimal("0"))
        if earlier:
            balances[_EARLIER] = reports.Figure(earlier, tuple(s.split_id for s in old))
        types = dict(types, **{_EARLIER: "EQUITY"})
        names = dict(names or {}, **{_EARLIER: "Earnings from earlier years"})

    def place(item):
        kind = types.get(item[0], "")
        return (TYPE_ORDER.index(kind) if kind in TYPE_ORDER else len(TYPE_ORDER),
                str(_label(item[0], names)).casefold(), item[0])

    found = sorted(balances.items(), key=place)
    if signed:
        return ReportResult("trial_balance", title,
                            (("Account", "Balance"), *[(_label(a, names), _money(f.amount)) for a, f in found]))
    rows = [["Account", "Debit", "Credit"]]
    debits = credits = Decimal("0")
    for account, figure in found:
        amount = figure.amount
        if not amount:
            continue
        debits += max(amount, Decimal("0"))
        credits += max(-amount, Decimal("0"))
        rows.append([_label(account, names), _money(amount) if amount > 0 else "",
                     _money(-amount) if amount < 0 else ""])
    rows.append(["Total", _money(debits), _money(credits)])
    return ReportResult("trial_balance", title, tuple(rows), amount_columns=2)


def _general_ledger(splits, account, start, end, names, title, postings):
    if not account:
        return _unavailable("general_ledger", title, "Choose an account to run the General Ledger.")
    gl = reports.general_ledger(splits, account, start, end, source_revision=0)
    entries = {p["command_id"]: p for p in postings}

    def other(identity):
        found = [a for a, _v in entries.get(identity, {}).get("splits", ()) if a != account]
        return str(_label(found[0], names)) if len(found) == 1 else "-- Split --" if found else ""

    rows = [["Date", "Description", "Other account", "Amount", "Balance"],
            ["", "Opening balance", "", "", _money(gl.opening_balance)]]
    ids = ["", ""]
    for line in gl.lines:
        rows.append([line.date, entries.get(line.transaction_id, {}).get("description", ""), other(line.transaction_id),
                     _money(line.amount), _money(line.running_balance)])
        ids.append(line.transaction_id)
    rows.append(["", "Closing balance", "", "", _money(gl.closing_balance)])
    ids.append("")
    return ReportResult("general_ledger", title, tuple(rows), ids=tuple(ids), amount_columns=2)


def _general_ledger_all(splits, start, end, names, title, postings):
    """Every account with a balance brought forward or an entry in the period, one block each."""
    described = {p["command_id"]: p.get("description", "") for p in postings}
    rows = [["Account", "Date", "Description", "Amount", "Balance"]]
    for account in sorted({s.account for s in splits}, key=lambda a: str(_label(a, names)).casefold()):
        gl = reports.general_ledger(splits, account, start, end, source_revision=0)
        if not gl.lines and not gl.opening_balance:
            continue
        name = _label(account, names)
        rows.append([name, "", "Opening balance", "", _money(gl.opening_balance)])
        rows += [["", line.date, described.get(line.transaction_id, ""), _money(line.amount),
                  _money(line.running_balance)] for line in gl.lines]
        rows.append([name, "", "Closing balance", "", _money(gl.closing_balance)])
    if len(rows) == 1:
        return ReportResult("general_ledger_all", title, (), "no data", "No account has activity by this date.")
    return ReportResult("general_ledger_all", title, tuple(rows), amount_columns=2)


def _profit_and_loss(splits, types, start, end, names, title):
    pnl = reports.profit_and_loss(splits, types, start, end, source_revision=0)
    rows = [["Section", "Account", "Amount"]]
    rows += [["Income", _label(a, names), _money(f.amount)] for a, f in _by_name(pnl.income, names)]
    rows.append(["Total income", "", _money(sum((f.amount for f in pnl.income.values()), Decimal("0")))])
    rows += [["Expense", _label(a, names), _money(f.amount)] for a, f in _by_name(pnl.expenses, names)]
    rows.append(["Total expenses", "", _money(sum((f.amount for f in pnl.expenses.values()), Decimal("0")))])
    rows.append(["Net income", "", _money(pnl.net_income)])
    return ReportResult("profit_and_loss", title, tuple(rows))


def _by_tag(kind, postings, splits, types, start, end, names, title, own_tag=None):
    """One column per [Job: x], [Project: x], [Class: x] or other tag in entry descriptions. Entries
    without the tag stay visible under Unassigned, so Total always equals the plain profit and loss."""
    word = kind[3:]
    spelled, tags = {}, {}  # "Kitchen" and "kitchen" are one job; the first spelling is shown
    for posting in postings:
        for line in range(len(posting["splits"])):
            found = posting_tags(posting, line)
            if word in found:
                tags[f"{posting['command_id']}:{line}"] = spelled.setdefault(found[word].casefold(), found[word])
    splits = [replace(s, dimensions={word: tags[s.split_id]} if s.split_id in tags else {})
              for s in splits if start <= s.date <= end]
    if not any(s.dimensions for s in splits):
        return ReportResult(kind, title, (), "no data", f"No entry in this period is tagged. Give an entry a "
                            + (f"{own_tag}." if own_tag else
                               f"{word}, or put [{word.capitalize()}: name] in its description."))
    whole = reports.profit_and_loss(splits, types, start, end, source_revision=0)
    groups = reports.profit_and_loss_by_dimension(splits, types, word, start, end, source_revision=0).groups
    values = sorted((v for v in groups if v != reports.UNASSIGNED), key=str.casefold)
    values += [reports.UNASSIGNED] if reports.UNASSIGNED in groups else []
    rows = [["Section", "Account", *values, "Total"]]
    for section, side in (("Income", "income"), ("Expense", "expenses")):
        for account, figure in sorted(getattr(whole, side).items()):
            cells = [getattr(groups[v], side).get(account) for v in values]
            rows.append([section, _label(account, names), *[_money(c.amount if c else 0) for c in cells],
                         _money(figure.amount)])
    rows.append(["Net income", "", *[_money(groups[v].net_income) for v in values], _money(whole.net_income)])
    return ReportResult(kind, title, tuple(rows), amount_columns=len(values) + 1)


def _balance_sheet(splits, types, end, names, title, fiscal_start_month=1):
    bs = reports.balance_sheet(splits, types, end, source_revision=0)
    rows = [["Section", "Account", "Amount"]]
    for section, figures in (("Asset", bs.assets), ("Liability", bs.liabilities), ("Equity", bs.equity)):
        rows += [[section, _label(a, names), _money(f.amount)] for a, f in _by_name(figures, names)]
        if section == "Liability":
            rows.append(["Total liabilities", "", _money(bs.total_liabilities)])
    # Profit from before this fiscal year is retained; only this year's is current. No closing entry is needed.
    opened = _year_opened(end, fiscal_start_month)
    earlier = -sum((s.amount for s in splits if s.date < opened
                    and reports.BALANCE_SHEET_SECTION[types[s.account]] in ("INCOME", "EXPENSE")), Decimal("0"))
    if earlier:
        rows.append(["Earnings from earlier years", "", _money(earlier)])
    rows.append(["Current earnings", "", _money(bs.current_earnings - earlier)])
    rows.append(["Total equity", "", _money(bs.total_equity + bs.current_earnings)])
    rows.append(["Total assets", "", _money(bs.total_assets)])
    rows.append(["Total liabilities and equity", "",
                 _money(bs.total_liabilities + bs.total_equity + bs.current_earnings)])
    return ReportResult("balance_sheet", title, tuple(rows))


def _cash_flow(splits, types, cash_accounts, start, end, names, title):
    cash = set(cash_accounts)
    if not cash:
        return _unavailable("cash_flow", title, "No cash accounts are identified for this company.")
    categories = {a: "operating" for a, t in types.items() if t == "INCOME"}
    categories.update({a: "operating" for a, t in types.items() if t == "EXPENSE"})
    categories.update({a: "investing" for a, t in types.items() if t == "ASSET" and a not in cash})
    categories.update({a: "financing" for a, t in types.items() if t == "LIABILITY"})
    categories.update({a: "financing" for a, t in types.items() if t == "EQUITY"})
    # native account types: trade balances are operating, card debt is financing
    categories.update({a: "operating" for a, t in types.items() if t in ("RECEIVABLE", "PAYABLE")})
    categories.update({a: "financing" for a, t in types.items() if t == "CREDIT"})
    categories.update({a: "investing" for a, t in types.items() if t in ("BANK", "CASH") and a not in cash})
    cf = reports.cash_flow_statement(splits, cash, categories, start, end, source_revision=0)
    rows = [["Section", "Amount"],
            ["Opening cash", _money(cf.opening_cash)],
            ["Operating", _money(cf.operating.amount)],
            ["Investing", _money(cf.investing.amount)],
            ["Financing", _money(cf.financing.amount)],
            ["Net change in cash", _money(cf.net_change)],
            ["Closing cash", _money(cf.closing_cash)]]
    return ReportResult("cash_flow", title, tuple(rows))


def _variable(label):
    name = re.sub(r"\W+", "_", label.strip().lower()).strip("_")
    return f"r_{name}" if name[:1].isdigit() else name


def _variables(result):
    """Formula name -> one Decimal per amount column. A name shared by two rows is left out."""
    width = len(result.rows[0]) - result.amount_columns
    found, shared, totals = {}, set(), {}
    for row in result.rows[1:]:
        label = next((text for text in reversed(row[:width]) if text), "")
        name = _variable(label)
        values = [Decimal(v) if v else Decimal("0") for v in row[width:]]
        if name in found:
            shared.add(name)
        found[name] = values
        if result.kind == "profit_and_loss" and row[0] in ("Income", "Expense"):
            key = f"total_{row[0].lower()}"
            totals[key] = [a + b for a, b in zip(totals.get(key, [0] * len(values)), values)]
    if result.kind == "profit_and_loss":
        zero = [Decimal("0")] * result.amount_columns
        totals = {key: totals.get(key, zero) for key in ("total_income", "total_expense")}
    return {**{k: v for k, v in found.items() if k and k not in shared}, **totals}


def formula_names(result):
    """Row names a calculated row may use."""
    if result.state != "ok" or result.kind == "general_ledger":
        return ()
    return tuple(sorted(_variables(result)))


def apply_formulas(result, formulas):
    """result with one calculated row per (label, expression), worked out in every amount column.
    Division by zero shows "n/a". Any other problem makes the report unavailable and names the row."""
    if not formulas or result.state != "ok" or result.kind == "general_ledger":
        return result
    width = len(result.rows[0]) - result.amount_columns
    variables = _variables(result)
    added = []
    for label, expression in formulas:
        values = []
        for column in range(result.amount_columns):
            try:
                value = evaluate(expression, {name: v[column] for name, v in variables.items()})
                values.append(_money(value))
            except FormulaDivisionError:
                values.append("n/a")
            except (FormulaError, ArithmeticError, RecursionError) as error:
                return _unavailable(result.kind, result.title, f"Calculated row {label!r}: {error}")
        head = ("Calculated", label) if width == 2 else (label,)
        added.append(head + tuple(values))
    return replace(result, rows=tuple(result.rows) + tuple(added))


def apply_columns(result, columns):
    """result with one calculated column per (label, expression). The expression uses c1, c2, ... for the amount
    columns from left to right and total for the last of them. A blank amount counts as zero; a line with no amounts
    (a heading) stays blank; division by zero shows "n/a"."""
    if not columns or result.state != "ok" or result.kind == "general_ledger":
        return result
    width = len(result.rows[0]) - result.amount_columns
    rows = [tuple(result.rows[0]) + tuple(label for label, _expression in columns)]
    for row in result.rows[1:]:
        amounts = row[width:]
        added = []
        for label, expression in columns:
            if not any(amounts):
                added.append("")
                continue
            try:
                values = {f"c{n}": Decimal(text or "0") for n, text in enumerate(amounts, 1) if text != "n/a"}
                if amounts[-1] != "n/a":
                    values["total"] = values[f"c{len(amounts)}"]
                added.append(_money(evaluate(expression, values)))
            except FormulaDivisionError:
                added.append("n/a")
            except (FormulaError, ArithmeticError, RecursionError) as error:
                if "n/a" in amounts:
                    added.append("n/a")
                else:
                    return _unavailable(result.kind, result.title, f"Calculated column {label!r}: {error}")
        rows.append(tuple(row) + tuple(added))
    return replace(result, rows=tuple(rows), amount_columns=result.amount_columns + len(columns))


def export_report(result, fmt):
    """Export bytes for a report. Text formats are returned as str, binary formats as bytes."""
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"unknown export format {fmt!r}")
    if not result.exportable:
        raise ValueError("this report has no figures to export")
    rows = [list(r) for r in result.rows]
    if fmt == "csv":
        return export.to_csv(rows)
    if fmt == "html":
        return export.to_html(rows, result.title, logo=result.logo)
    if fmt == "xlsx":
        return export.to_xlsx(rows, result.title, amount_columns=result.amount_columns)
    return export.to_pdf(rows, result.title, amount_columns=result.amount_columns, logo=result.logo)

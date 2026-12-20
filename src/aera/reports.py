"""Core reports over native split data. Each figure keeps the split IDs that produced it."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


class ReportError(ValueError):
    pass


def _iso(value, label):
    if not isinstance(value, str):
        raise ReportError(f"{label} must be an ISO date (YYYY-MM-DD)")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ReportError(f"{label} must be an ISO date (YYYY-MM-DD)") from None
    if parsed.isoformat() != value:
        raise ReportError(f"{label} must be an ISO date (YYYY-MM-DD)")
    return value


@dataclass(frozen=True)
class Split:
    split_id: str
    transaction_id: str
    date: str  # ISO YYYY-MM-DD
    account: str
    amount: Decimal  # debit positive, credit negative
    dimensions: dict = field(default_factory=dict, compare=False)  # e.g. customer, project, class

    def __post_init__(self):
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise ReportError("split amount must be a finite Decimal")


def apply_dimension_filters(splits, filters):
    """Keep splits whose dimension values match every filter; missing values match UNASSIGNED only."""
    if not filters:
        return splits
    for name, value in filters.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(value, str) or not value:
            raise ReportError("dimension filters need non-blank string names and values")
    return [s for s in splits
            if all((s.dimensions.get(name) or UNASSIGNED) == value for name, value in filters.items())]


@dataclass(frozen=True)
class Figure:
    amount: Decimal
    split_ids: tuple


@dataclass(frozen=True)
class TrialBalance:
    as_of: str
    source_revision: int
    balances: dict  # account -> Figure


def trial_balance(splits, as_of, source_revision, filters=None):
    by_transaction = {}
    for s in splits:
        by_transaction[s.transaction_id] = by_transaction.get(s.transaction_id, Decimal("0")) + s.amount
    unbalanced = sorted(t for t, total in by_transaction.items() if total != 0)
    if unbalanced:
        raise ReportError(f"unbalanced transactions: {', '.join(unbalanced)}")
    splits = apply_dimension_filters(splits, filters)
    totals, ids = {}, {}
    for s in splits:
        if s.date > as_of:
            continue
        totals[s.account] = totals.get(s.account, Decimal("0")) + s.amount
        ids.setdefault(s.account, []).append(s.split_id)
    return TrialBalance(as_of, source_revision,
                        {a: Figure(totals[a], tuple(ids[a])) for a in totals})


@dataclass(frozen=True)
class ProfitAndLoss:
    start: str
    end: str
    source_revision: int
    income: dict    # account -> Figure, shown as positive income
    expenses: dict  # account -> Figure, shown as positive expense
    net_income: Decimal


def profit_and_loss(splits, account_types, start, end, source_revision, filters=None):
    """Period P&L. Account types must be supplied explicitly; unclassified accounts are rejected."""
    splits = apply_dimension_filters(splits, filters)
    in_period = [s for s in splits if start <= s.date <= end]
    missing = sorted({s.account for s in in_period} - set(account_types))
    if missing:
        raise ReportError(f"accounts without a type: {', '.join(missing)}")
    totals, ids = {}, {}
    for s in in_period:
        if account_types[s.account] in ("INCOME", "EXPENSE"):
            totals[s.account] = totals.get(s.account, Decimal("0")) + s.amount
            ids.setdefault(s.account, []).append(s.split_id)
    income = {a: Figure(-t, tuple(ids[a])) for a, t in totals.items() if account_types[a] == "INCOME"}
    expenses = {a: Figure(t, tuple(ids[a])) for a, t in totals.items() if account_types[a] == "EXPENSE"}
    net = sum((f.amount for f in income.values()), Decimal("0")) - sum((f.amount for f in expenses.values()), Decimal("0"))
    return ProfitAndLoss(start, end, source_revision, income, expenses, net)


@dataclass(frozen=True)
class BalanceSheet:
    as_of: str
    source_revision: int
    assets: dict
    liabilities: dict
    equity: dict
    current_earnings: Decimal  # income minus expenses not yet closed to equity
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal


# Balance-sheet section for each account type. Real companies save native GnuCash types (BANK, CASH,
# RECEIVABLE, CREDIT, PAYABLE) as well as the generic ones; every type must map or the report refuses.
BALANCE_SHEET_SECTION = {
    "ASSET": "ASSET", "BANK": "ASSET", "CASH": "ASSET", "RECEIVABLE": "ASSET",
    "LIABILITY": "LIABILITY", "CREDIT": "LIABILITY", "PAYABLE": "LIABILITY",
    "EQUITY": "EQUITY",
    "INCOME": "INCOME", "EXPENSE": "EXPENSE",
}


def balance_sheet(splits, account_types, as_of, source_revision, filters=None):
    splits = apply_dimension_filters(splits, filters)
    included = [s for s in splits if s.date <= as_of]
    missing = sorted({s.account for s in included} - set(account_types))
    if missing:
        raise ReportError(f"accounts without a type: {', '.join(missing)}")
    unknown = sorted({s.account for s in included
                      if account_types[s.account] not in BALANCE_SHEET_SECTION})
    if unknown:
        raise ReportError(f"accounts with an unsupported type: {', '.join(unknown)}")
    totals, ids = {}, {}
    for s in included:
        totals[s.account] = totals.get(s.account, Decimal("0")) + s.amount
        ids.setdefault(s.account, []).append(s.split_id)

    def section(kind, sign):
        return {a: Figure(sign * t, tuple(ids[a])) for a, t in totals.items()
                if BALANCE_SHEET_SECTION[account_types[a]] == kind}

    assets, liabilities, equity = section("ASSET", 1), section("LIABILITY", -1), section("EQUITY", -1)
    earnings = -sum((t for a, t in totals.items()
                     if BALANCE_SHEET_SECTION[account_types[a]] in ("INCOME", "EXPENSE")), Decimal("0"))
    total = lambda d: sum((f.amount for f in d.values()), Decimal("0"))
    return BalanceSheet(as_of, source_revision, assets, liabilities, equity, earnings,
                        total(assets), total(liabilities), total(equity))


@dataclass(frozen=True)
class LedgerLine:
    split_id: str
    transaction_id: str
    date: str
    amount: Decimal
    running_balance: Decimal


@dataclass(frozen=True)
class GeneralLedger:
    account: str
    start: str
    end: str
    source_revision: int
    opening_balance: Decimal
    lines: tuple
    closing_balance: Decimal


def general_ledger(splits, account, start, end, source_revision, filters=None):
    splits = apply_dimension_filters(splits, filters)
    if start > end:
        raise ReportError("period start is after period end")
    mine = sorted((s for s in splits if s.account == account), key=lambda s: (s.date, s.split_id))
    opening = sum((s.amount for s in mine if s.date < start), Decimal("0"))
    running, lines = opening, []
    for s in mine:
        if start <= s.date <= end:
            running += s.amount
            lines.append(LedgerLine(s.split_id, s.transaction_id, s.date, s.amount, running))
    return GeneralLedger(account, start, end, source_revision, opening, tuple(lines), running)


@dataclass(frozen=True)
class YearColumn:
    year: int
    report: ProfitAndLoss


@dataclass(frozen=True)
class AnnualProfitAndLoss:
    columns: tuple
    income_rows: tuple
    expense_rows: tuple


def annual_profit_and_loss(splits, account_types, years, source_revision, filters=None):
    """One P&L column per calendar year, in the order requested; rows are the union across years."""
    years = list(years)
    if not years or len(set(years)) != len(years):
        raise ReportError("years must be a non-empty list without duplicates")
    if any(not isinstance(y, int) or isinstance(y, bool) or not 1900 <= y <= 2200 for y in years):
        raise ReportError("years must be integers between 1900 and 2200")
    splits = apply_dimension_filters(splits, filters)
    columns = tuple(YearColumn(y, profit_and_loss(splits, account_types, f"{y}-01-01", f"{y}-12-31", source_revision))
                    for y in years)
    income_rows = tuple(sorted({a for c in columns for a in c.report.income}))
    expense_rows = tuple(sorted({a for c in columns for a in c.report.expenses}))
    return AnnualProfitAndLoss(columns, income_rows, expense_rows)


UNASSIGNED = "(unassigned)"


@dataclass(frozen=True)
class GroupedProfitAndLoss:
    dimension: str
    groups: dict  # dimension value (or UNASSIGNED) -> ProfitAndLoss


def profit_and_loss_by_dimension(splits, account_types, dimension, start, end, source_revision, filters=None):
    """P&L per value of a split-level dimension. Missing values are grouped explicitly, never dropped."""
    splits = apply_dimension_filters(splits, filters)
    if not dimension or not dimension.strip():
        raise ReportError("dimension name is required")
    buckets = {}
    for s in splits:
        buckets.setdefault(s.dimensions.get(dimension) or UNASSIGNED, []).append(s)
    groups = {value: profit_and_loss(bucket, account_types, start, end, source_revision)
              for value, bucket in buckets.items()}
    return GroupedProfitAndLoss(dimension, groups)


@dataclass(frozen=True)
class ActivityFigure:
    amount: Decimal
    transaction_ids: tuple
    account_ids: tuple = ()


@dataclass(frozen=True)
class CashFlowStatement:
    start: str
    end: str
    source_revision: int
    operating: ActivityFigure
    investing: ActivityFigure
    financing: ActivityFigure
    opening_cash: Decimal
    net_change: Decimal
    closing_cash: Decimal


# Default direct-method cash-flow category for each account type. A caller can pass its own
# categories mapping instead; an account with no category is still refused, never guessed.
CASH_FLOW_DEFAULT = {
    "INCOME": "operating", "EXPENSE": "operating",
    "RECEIVABLE": "operating", "PAYABLE": "operating", "CREDIT": "operating",
    "BANK": "operating", "CASH": "operating",
    "ASSET": "investing",
    "LIABILITY": "financing", "EQUITY": "financing",
}


def default_cash_flow_categories(account_types):
    """Cash-flow category for every account from its type. Equity and liability movements are
    financing; non-cash asset movements are investing; income, expense, receivable, payable, credit
    card, bank and cash accounts are operating. An unknown type is refused."""
    unknown = sorted({t for t in account_types.values() if t not in CASH_FLOW_DEFAULT})
    if unknown:
        raise ReportError(f"accounts with an unsupported type for cash flow: {', '.join(unknown)}")
    return {account: CASH_FLOW_DEFAULT[kind] for account, kind in account_types.items()}


def cash_flow_statement(splits, cash_accounts, categories, start, end, source_revision, filters=None):
    """Direct-method cash flow. Each non-cash split of a cash-touching transaction contributes its
    negated amount to the category of its account; cash-to-cash transfers contribute nothing."""
    splits = apply_dimension_filters(splits, filters)
    if any(c not in ("operating", "investing", "financing") for c in categories.values()):
        raise ReportError("categories must be operating, investing or financing")
    by_transaction = {}
    for s in splits:
        by_transaction.setdefault(s.transaction_id, []).append(s)
    totals = {"operating": Decimal("0"), "investing": Decimal("0"), "financing": Decimal("0")}
    ids = {k: [] for k in totals}
    account_sets = {k: set() for k in totals}
    opening = Decimal("0")
    for transaction_id, items in by_transaction.items():
        cash_items = [s for s in items if s.account in cash_accounts]
        if not cash_items:
            continue
        if items[0].date < start:
            opening += sum((s.amount for s in cash_items), Decimal("0"))
            continue
        if items[0].date > end:
            continue
        touched = set()
        for s in items:
            if s.account in cash_accounts:
                continue
            if s.account not in categories:
                raise ReportError(f"account {s.account!r} has no cash-flow category")
            category = categories[s.account]
            totals[category] += -s.amount
            touched.add(category)
            account_sets[category].add(s.account)
        for category in touched:
            ids[category].append(transaction_id)
    net = sum(totals.values(), Decimal("0"))
    figure = lambda k: ActivityFigure(totals[k], tuple(ids[k]), tuple(sorted(account_sets[k])))
    return CashFlowStatement(start, end, source_revision, figure("operating"), figure("investing"),
                             figure("financing"), opening, net, opening + net)


@dataclass(frozen=True)
class PeriodColumn:
    period: object
    report: ProfitAndLoss


@dataclass(frozen=True)
class PeriodProfitAndLoss:
    columns: tuple
    income_rows: tuple
    expense_rows: tuple


def _period_list(periods):
    periods = list(periods)
    if not periods:
        raise ReportError("at least one period is required")
    labels = [p.label for p in periods]
    if len(set(labels)) != len(labels):
        raise ReportError("period labels must be unique")
    for p in periods:
        _iso(p.start, "period start")
        _iso(p.end, "period end")
        if p.start > p.end:
            raise ReportError(f"period {p.label!r} starts after it ends")
    return periods


def period_profit_and_loss(splits, account_types, periods, source_revision, filters=None):
    """One P&L column per period in the requested order. Periods may overlap (e.g. month and YTD)."""
    periods = _period_list(periods)
    splits = apply_dimension_filters(splits, filters)
    columns = tuple(PeriodColumn(p, profit_and_loss(splits, account_types, p.start, p.end, source_revision))
                    for p in periods)
    return PeriodProfitAndLoss(columns,
                               tuple(sorted({a for c in columns for a in c.report.income})),
                               tuple(sorted({a for c in columns for a in c.report.expenses})))


@dataclass(frozen=True)
class BalanceSheetColumn:
    as_of: str
    report: BalanceSheet


@dataclass(frozen=True)
class BalanceSheetColumns:
    columns: tuple
    asset_rows: tuple
    liability_rows: tuple
    equity_rows: tuple


def balance_sheet_columns(splits, account_types, dates, source_revision, filters=None):
    """One balance sheet per as-of date; account rows are the union across all columns."""
    dates = list(dates)
    if not dates or len(set(dates)) != len(dates):
        raise ReportError("dates must be a non-empty list without duplicates")
    for day in dates:
        _iso(day, "as-of date")
    splits = apply_dimension_filters(splits, filters)
    columns = tuple(BalanceSheetColumn(d, balance_sheet(splits, account_types, d, source_revision))
                    for d in dates)
    return BalanceSheetColumns(columns,
                               tuple(sorted({a for c in columns for a in c.report.assets})),
                               tuple(sorted({a for c in columns for a in c.report.liabilities})),
                               tuple(sorted({a for c in columns for a in c.report.equity})))


@dataclass(frozen=True)
class TrialBalanceColumn:
    as_of: str
    report: TrialBalance


@dataclass(frozen=True)
class TrialBalanceColumns:
    columns: tuple
    account_rows: tuple


def trial_balance_columns(splits, dates, source_revision, filters=None):
    dates = list(dates)
    if not dates or len(set(dates)) != len(dates):
        raise ReportError("dates must be a non-empty list without duplicates")
    for day in dates:
        _iso(day, "as-of date")
    splits = apply_dimension_filters(splits, filters)
    columns = tuple(TrialBalanceColumn(d, trial_balance(splits, d, source_revision)) for d in dates)
    return TrialBalanceColumns(columns,
                               tuple(sorted({a for c in columns for a in c.report.balances})))


@dataclass(frozen=True)
class GeneralLedgerColumn:
    period: object
    report: GeneralLedger


@dataclass(frozen=True)
class GeneralLedgerColumns:
    account: str
    columns: tuple


def general_ledger_periods(splits, account, periods, source_revision, filters=None):
    periods = _period_list(periods)
    splits = apply_dimension_filters(splits, filters)
    columns = tuple(GeneralLedgerColumn(p, general_ledger(splits, account, p.start, p.end, source_revision))
                    for p in periods)
    return GeneralLedgerColumns(account, columns)


@dataclass(frozen=True)
class CashFlowColumn:
    period: object
    report: CashFlowStatement


@dataclass(frozen=True)
class CashFlowColumns:
    columns: tuple


def cash_flow_periods(splits, cash_accounts, categories, periods, source_revision, filters=None):
    periods = _period_list(periods)
    splits = apply_dimension_filters(splits, filters)
    columns = tuple(CashFlowColumn(p, cash_flow_statement(splits, cash_accounts, categories,
                                                          p.start, p.end, source_revision))
                    for p in periods)
    return CashFlowColumns(columns)


def period_end_dates(periods):
    """One as-of date per period (its end date), in order."""
    return tuple(p.end for p in _period_list(periods))

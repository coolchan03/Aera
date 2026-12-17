"""Deterministic source-backed accounting summaries with explicit basis."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from collections.abc import Mapping
import re
from types import MappingProxyType


class ReportError(ValueError):
    pass


def _money(value):
    if not isinstance(value, str):
        raise ReportError("Report amounts must be exact decimal strings.")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ReportError("Report amount is invalid.") from error
    if not result.is_finite():
        raise ReportError("Report amount must be finite.")
    return result


def _fmt(value):
    return format(value, "f")


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def safe_ratio(numerator, denominator):
    """Calculate a finite exact-decimal ratio for report formulas."""
    top = _money(numerator)
    bottom = _money(denominator)
    if bottom == 0:
        raise ReportError("Ratio denominator cannot be zero.")
    return _fmt(top / bottom)


@dataclass(frozen=True)
class SourcePosting:
    account_id: str
    account_type: str
    amount: str
    posted_on: date
    source_id: str
    basis: str
    cash_flow_class: str | None = None
    dimensions: dict = field(default_factory=dict)

    def __post_init__(self):
        account_type = self.account_type.strip().upper() if isinstance(self.account_type, str) else self.account_type
        basis = self.basis.strip().lower() if isinstance(self.basis, str) else self.basis
        cash_flow_class = (self.cash_flow_class.strip().lower()
                           if isinstance(self.cash_flow_class, str) else self.cash_flow_class)
        object.__setattr__(self, "account_type", account_type)
        object.__setattr__(self, "basis", basis)
        object.__setattr__(self, "cash_flow_class", cash_flow_class)
        if not isinstance(self.account_id, str) or not self.account_id.strip():
            raise ReportError("Account ID is required.")
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ReportError("Source ID is required.")
        if self.account_type not in {"ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE"}:
            raise ReportError("Account type is unsupported.")
        if not isinstance(self.posted_on, date):
            raise ReportError("Posted date is required.")
        if self.basis not in {"cash", "accrual", "tax"}:
            raise ReportError("Reporting basis is unsupported.")
        object.__setattr__(self, "account_id", self.account_id.strip())
        object.__setattr__(self, "source_id", self.source_id.strip())
        object.__setattr__(self, "amount", _fmt(_money(self.amount)))
        if not isinstance(self.dimensions, dict) or any(
                not isinstance(key, str) or not key.strip() or not isinstance(value, str)
                for key, value in self.dimensions.items()):
            raise ReportError("Posting dimensions must be a string mapping.")
        object.__setattr__(self, "dimensions", _freeze(dict(self.dimensions)))


@dataclass(frozen=True)
class ReportSnapshot:
    basis: str
    generation: int
    book_hash: str
    trial_balance: dict
    income_summary: dict
    cash_flow_summary: dict
    balance_sheet: dict
    general_ledger: tuple
    annual_columns: dict
    monthly_columns: dict
    quarterly_columns: dict
    period_start: date | None = None
    period_end: date | None = None
    grouped_columns: dict = field(default_factory=dict)
    filters: dict = field(default_factory=dict)
    group_by: tuple = ()

    def __post_init__(self):
        if self.basis not in {"cash", "accrual", "tax"}:
            raise ReportError("Reporting basis is unsupported.")
        if type(self.generation) is not int or self.generation < 0:
            raise ReportError("Generation must be nonnegative.")
        if not isinstance(self.book_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", self.book_hash):
            raise ReportError("Book hash must be lowercase SHA-256.")
        for field_name in ("trial_balance", "income_summary", "cash_flow_summary",
                           "balance_sheet", "annual_columns", "monthly_columns",
                           "quarterly_columns", "grouped_columns", "filters"):
            value = getattr(self, field_name)
            if not isinstance(value, Mapping):
                raise ReportError(f"{field_name} must be a mapping.")
            object.__setattr__(self, field_name, _freeze(dict(value)))
        if not isinstance(self.general_ledger, (tuple, list)):
            raise ReportError("general_ledger must be a sequence.")
        object.__setattr__(self, "general_ledger",
                           tuple(_freeze(row) for row in self.general_ledger))
        if not isinstance(self.group_by, (tuple, list)) or any(
                not isinstance(value, str) for value in self.group_by):
            raise ReportError("group_by must be a sequence of strings.")
        object.__setattr__(self, "group_by", tuple(self.group_by))


def _cents(value):
    """Show at least two decimal places without rounding away any precision."""
    if value.as_tuple().exponent > -2:
        value = value.quantize(Decimal("0.01"))
    return _fmt(value)


class ReportEngine:
    @staticmethod
    def validate_freshness(report, *, generation, book_hash):
        """Reject a valid report snapshot that no longer matches the source book."""
        if not isinstance(report, ReportSnapshot):
            raise ReportError("Report snapshot is required.")
        if type(generation) is not int or generation < 0:
            raise ReportError("Generation must be nonnegative.")
        if not isinstance(book_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", book_hash):
            raise ReportError("Book hash must be lowercase SHA-256.")
        if report.generation != generation or report.book_hash != book_hash:
            raise ReportError("Report snapshot is stale for the current book.")
        return True

    @staticmethod
    def ratio(report, numerator_account, denominator_account):
        if not isinstance(numerator_account, str) or not numerator_account.strip() or not isinstance(
                denominator_account, str) or not denominator_account.strip():
            raise ReportError("Ratio account IDs are required.")
        numerator = report.trial_balance.get(numerator_account.strip(), "0")
        denominator = report.trial_balance.get(denominator_account.strip(), "0")
        return safe_ratio(numerator, denominator)

    @staticmethod
    def compare(report, baseline):
        if not isinstance(report, ReportSnapshot) or not isinstance(baseline, ReportSnapshot):
            raise ReportError("Report snapshots are required.")
        if (report.basis, report.period_start, report.period_end) != (
                baseline.basis, baseline.period_start, baseline.period_end):
            raise ReportError("Report snapshots must share basis and period identity.")
        accounts = sorted(set(report.trial_balance) | set(baseline.trial_balance))
        return _freeze({account: {"current": _fmt(_money(report.trial_balance.get(account, "0"))),
                                  "baseline": _fmt(_money(baseline.trial_balance.get(account, "0"))),
                                  "change": _fmt(_money(report.trial_balance.get(account, "0")) -
                                                 _money(baseline.trial_balance.get(account, "0")))}
                       for account in accounts})

    @staticmethod
    def reconcile_bases(accrual, cash):
        """Explain the gap between accrual and cash profit for one book and period.

        Both reports must come from the same native generation, book hash and
        period. Profit is income less expenses (credits are negative in the
        trial balance). Each income or expense account shows its accrual and
        cash amounts; each balance account shows how much more the accrual
        basis leaves in it, which is where the profit difference sits (for
        example receivables not yet collected or inventory not yet sold).
        """
        if not isinstance(accrual, ReportSnapshot) or not isinstance(cash, ReportSnapshot):
            raise ReportError("Report snapshots are required.")
        if (accrual.basis, cash.basis) != ("accrual", "cash"):
            raise ReportError("Give the accrual report first and the cash report second.")
        if (accrual.generation, accrual.book_hash) != (cash.generation, cash.book_hash):
            raise ReportError("Both reports must come from the same book generation.")
        if accrual.period_start is None or (accrual.period_start, accrual.period_end) != (
                cash.period_start, cash.period_end):
            raise ReportError("Both reports must cover the same dated period.")
        if (dict(accrual.filters), accrual.group_by) != (dict(cash.filters), cash.group_by):
            raise ReportError("Both reports must use the same filters and grouping.")
        income_types = {"INCOME", "EXPENSE"}
        kinds = {}
        for report in (accrual, cash):
            for row in report.general_ledger:
                kind = "income" if row["account_type"] in income_types else "balance"
                if kinds.setdefault(row["account_id"], kind) != kind:
                    raise ReportError("An account changed type between the two reports.")
            if sum((_money(value) for value in report.trial_balance.values()), Decimal("0")) != 0:
                raise ReportError(f"The {report.basis} trial balance does not balance.")

        def profit(report):
            return -sum((_money(report.income_summary.get(account, "0"))
                         for account in report.income_summary), Decimal("0"))

        income_rows, balance_rows = {}, {}
        explained = Decimal("0")
        for account in sorted(kinds):
            accrual_amount = _money(accrual.trial_balance.get(account, "0"))
            cash_amount = _money(cash.trial_balance.get(account, "0"))
            if accrual_amount == cash_amount:
                continue
            target = income_rows if kinds[account] == "income" else balance_rows
            if kinds[account] == "balance":
                explained += accrual_amount - cash_amount
            target[account] = {"accrual": _cents(accrual_amount), "cash": _cents(cash_amount),
                               "difference": _cents(accrual_amount - cash_amount)}
        accrual_profit, cash_profit = profit(accrual), profit(cash)
        difference = accrual_profit - cash_profit
        if explained != difference:
            raise ReportError("Balance differences do not explain the profit difference.")
        return _freeze({"period_start": accrual.period_start.isoformat(),
                        "period_end": accrual.period_end.isoformat(),
                        "generation": accrual.generation, "book_hash": accrual.book_hash,
                        "accrual_profit": _cents(accrual_profit), "cash_profit": _cents(cash_profit),
                        "difference": _cents(difference), "income_accounts": income_rows,
                        "balance_accounts": balance_rows})

    def build(self, rows, *, basis, generation, book_hash, period_start=None, period_end=None,
              filters=None, group_by=()):
        if basis not in {"cash", "accrual", "tax"}:
            raise ReportError("Unsupported reporting basis.")
        if type(generation) is not int or generation < 0:
            raise ReportError("Generation must be nonnegative.")
        if not isinstance(book_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", book_hash):
            raise ReportError("Book hash must be lowercase SHA-256.")
        if (period_start is None) != (period_end is None) or (period_start is not None and
                (not isinstance(period_start, date) or not isinstance(period_end, date) or period_start > period_end)):
            raise ReportError("Report period is invalid.")
        if filters is not None and (not isinstance(filters, dict) or any(
                not isinstance(key, str) or not key.strip() or not isinstance(value, str)
                for key, value in filters.items())):
            raise ReportError("Report filters must be a string mapping.")
        normalized_filters = {}
        for key, value in (filters or {}).items():
            normalized_key = key.strip()
            if normalized_key in normalized_filters:
                raise ReportError("Report filter dimensions collide after normalization.")
            normalized_filters[normalized_key] = value
        if not isinstance(group_by, (tuple, list)) or any(
                not isinstance(value, str) or not value.strip() for value in group_by):
            raise ReportError("Report grouping must be a sequence of strings.")
        normalized_group_by = tuple(value.strip() for value in group_by)
        if len(set(normalized_group_by)) != len(normalized_group_by):
            raise ReportError("Report grouping dimensions must be unique.")
        trial = {}
        income = {}
        cash_flow = {}
        balance_sheet = {account_type: {} for account_type in ("ASSET", "LIABILITY", "EQUITY")}
        general_ledger = []
        annual_columns = {}
        monthly_columns = {}
        quarterly_columns = {}
        grouped_columns = {}
        seen_sources = set()
        for row in rows:
            if not isinstance(row, SourcePosting) or not isinstance(row.posted_on, date):
                raise ReportError("Report rows must be source postings.")
            if any(row.dimensions.get(key) != value for key, value in normalized_filters.items()):
                continue
            if period_start is not None and not (period_start <= row.posted_on <= period_end):
                continue
            if normalized_group_by:
                group_key = tuple(row.dimensions.get(key, "") for key in normalized_group_by)
                group = grouped_columns.setdefault(group_key, {})
                amount = _money(row.amount)
                group[row.account_id] = _fmt(Decimal(group.get(row.account_id, "0")) + amount)
            if row.source_id in seen_sources:
                raise ReportError("Report source IDs must be unique.")
            seen_sources.add(row.source_id)
            if row.basis != basis:
                raise ReportError("Mixed reporting bases are not allowed.")
            if not row.account_id or not row.source_id:
                raise ReportError("Account and source IDs are required.")
            amount = _money(row.amount)
            general_ledger.append({"account_id": row.account_id, "account_type": row.account_type,
                                   "amount": _fmt(amount), "posted_on": row.posted_on.isoformat(),
                                   "source_id": row.source_id, "basis": row.basis})
            trial[row.account_id] = _fmt(Decimal(trial.get(row.account_id, "0")) + amount)
            year = str(row.posted_on.year)
            annual = annual_columns.setdefault(year, {})
            annual[row.account_id] = _fmt(Decimal(annual.get(row.account_id, "0")) + amount)
            month_key = row.posted_on.strftime("%Y-%m")
            monthly = monthly_columns.setdefault(month_key, {})
            monthly[row.account_id] = _fmt(Decimal(monthly.get(row.account_id, "0")) + amount)
            quarter_key = f"{row.posted_on.year}-Q{((row.posted_on.month - 1) // 3) + 1}"
            quarterly = quarterly_columns.setdefault(quarter_key, {})
            quarterly[row.account_id] = _fmt(Decimal(quarterly.get(row.account_id, "0")) + amount)
            if row.account_type in {"INCOME", "EXPENSE"}:
                income[row.account_id] = _fmt(Decimal(income.get(row.account_id, "0")) + amount)
            if row.account_type in balance_sheet:
                group = balance_sheet[row.account_type]
                group[row.account_id] = _fmt(Decimal(group.get(row.account_id, "0")) + amount)
            if row.cash_flow_class is not None:
                if row.cash_flow_class not in {"operating", "investing", "financing"}:
                    raise ReportError("Unsupported cash-flow classification.")
                cash_flow[row.cash_flow_class] = _fmt(
                    Decimal(cash_flow.get(row.cash_flow_class, "0")) + amount)
        return ReportSnapshot(basis, generation, book_hash, _freeze(trial), _freeze(income),
                               _freeze(cash_flow), _freeze(balance_sheet),
                               tuple(_freeze(row) for row in general_ledger), _freeze(annual_columns),
                               _freeze(monthly_columns), _freeze(quarterly_columns),
                               period_start, period_end, _freeze(grouped_columns),
                               _freeze(normalized_filters), normalized_group_by)

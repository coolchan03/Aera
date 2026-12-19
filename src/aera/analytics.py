"""Analytics over saved postings and open receivables/payables: pure functions.

Splits are aera.reports.Split objects (see aera.dashboard.postings_to_splits). Sign conventions
match the reports: income is shown positive, expenses positive, net = income - expenses. With no
splits and no open invoices or bills the snapshot says has_data False and every list is empty; no
figure is invented. Customer revenue by customer is not computed here because saved postings carry
no customer dimension, and aging uses the document date like the existing aging summaries.
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal

from aera import reports


class AnalyticsError(ValueError):
    """Refused with a reason. Nothing was changed when this is raised."""


PERIODS = ("last_12_months", "this_year", "this_quarter")


def _parse_date(text, label="as_of"):
    if not isinstance(text, str):
        raise AnalyticsError(f"{label} must be an ISO date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise AnalyticsError(f"{label} must be an ISO date (YYYY-MM-DD)") from None


def _add_months(value, delta):
    index = value.year * 12 + (value.month - 1) + delta
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(value.day, monthrange(year, month)[1]))


def period_bounds(period, as_of):
    """(start, end) ISO dates for a named analytics period ending on as_of (inclusive)."""
    anchor = _parse_date(as_of)
    if period == "last_12_months":
        start = _add_months(anchor.replace(day=1), -11)
        return start.isoformat(), anchor.isoformat()
    if period == "this_year":
        return f"{anchor.year}-01-01", anchor.isoformat()
    if period == "this_quarter":
        quarter_month = ((anchor.month - 1) // 3) * 3 + 1
        return f"{anchor.year}-{quarter_month:02d}-01", anchor.isoformat()
    raise AnalyticsError(f"period must be one of {', '.join(PERIODS)}")


def _check_account_types(splits, account_types):
    missing = sorted({s.account for s in splits} - set(account_types))
    if missing:
        raise AnalyticsError(f"accounts without a type: {', '.join(missing)}")


def _pnl_totals(splits, account_types, start, end):
    try:
        pnl = reports.profit_and_loss(splits, account_types, start, end, source_revision=0)
    except reports.ReportError as error:
        raise AnalyticsError(str(error)) from error
    income = sum((f.amount for f in pnl.income.values()), Decimal("0"))
    expenses = sum((f.amount for f in pnl.expenses.values()), Decimal("0"))
    return pnl, income, expenses, income - expenses


def period_summary(splits, account_types, period, as_of):
    """Income, expenses and net for one named period up to as_of. Raises AnalyticsError."""
    start, end = period_bounds(period, as_of)
    in_scope = [s for s in splits if s.date <= as_of]
    _check_account_types(in_scope, account_types)
    _pnl, income, expenses, net = _pnl_totals(in_scope, account_types, start, end)
    return {"period": period, "start": start, "end": end, "income": income, "expenses": expenses, "net": net}


def _month_keys(anchor, months):
    first = anchor.replace(day=1)
    keys = []
    for offset in range(-(months - 1), 1):
        value = _add_months(first, offset)
        keys.append((value.year, value.month))
    return keys


def _aging_rows(book, kind, as_of):
    """Open documents per party in aging buckets, by document date like the existing aging summaries.
    Bucket edges are (0, 30, 60, 90): the first bucket label '0-0' holds documents dated on as_of
    (current), '0-30' holds 1-30 days, then 31-60, 61-90 and 91+ (over 90)."""
    if book is None:
        return []
    summary = book.summary(kind, as_of, buckets=(0, 30, 60, 90))
    rows = []
    for party in sorted(summary):
        center = summary[party]
        buckets = center["buckets"]
        rows.append({
            "party": party,
            "total": center["total"],
            "current": buckets.get("0-0", Decimal("0")),
            "days_1_30": buckets.get("0-30", Decimal("0")),
            "days_31_60": buckets.get("31-60", Decimal("0")),
            "days_61_90": buckets.get("61-90", Decimal("0")),
            "over_90": buckets.get("91+", Decimal("0")),
        })
    return rows


def analytics_snapshot(splits, account_types, as_of, receivables_book=None, months=12):
    """Trend, expense categories, aging and open totals as of an ISO date.

    splits are aera.reports.Split objects. account_types maps account id to type. months is the
    number of calendar months in revenue_trend (1 to 60), oldest first, ending with the as_of month.
    receivables_book is an aera.ar_ap.ReceivablesBook or None; without it aging lists are empty and
    cash_forecast is None (not zero)."""
    anchor = _parse_date(as_of)
    if type(months) is not int or not 1 <= months <= 60:
        raise AnalyticsError("months must be a whole number from 1 to 60")
    in_scope = [s for s in splits if s.date <= as_of]
    _check_account_types(in_scope, account_types)

    trend = []
    for year, month in _month_keys(anchor, months):
        start = date(year, month, 1).isoformat()
        end = date(year, month, monthrange(year, month)[1]).isoformat()
        _pnl, income, expenses, net = _pnl_totals(in_scope, account_types, start, end)
        trend.append({"month": f"{year}-{month:02d}", "income": income, "expenses": expenses, "net": net})

    year_start = f"{anchor.year}-01-01"
    pnl_year, _income, _expenses, _net = _pnl_totals(in_scope, account_types, year_start, as_of)
    expenses_by_category = sorted(
        ({"account": account, "amount": figure.amount}
         for account, figure in pnl_year.expenses.items() if figure.amount != 0),
        key=lambda row: (-row["amount"], row["account"]))

    ar_aging = _aging_rows(receivables_book, "AR", as_of)
    ap_aging = _aging_rows(receivables_book, "AP", as_of)
    if receivables_book is None:
        cash_forecast = None
    else:
        cash_forecast = {
            "ar_open": sum((row["total"] for row in ar_aging), Decimal("0")),
            "ap_open": sum((row["total"] for row in ap_aging), Decimal("0")),
        }

    return {
        "as_of": as_of,
        "months": months,
        "has_data": bool(in_scope) or bool(ar_aging) or bool(ap_aging),
        "revenue_trend": trend,
        "expenses_by_category": expenses_by_category,
        "ar_aging": ar_aging,
        "ap_aging": ap_aging,
        "cash_forecast": cash_forecast,
    }

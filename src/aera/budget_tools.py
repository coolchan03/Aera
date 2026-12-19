"""Budget tools: CSV export and version-to-version comparison over a saved BudgetBook.

Read-only. Amounts are exact Decimals from the saved versions; CSV amounts are formatted with
two decimal places (rounded half-up when a saved amount has more decimals). No posting and no
ledger arithmetic happens here.
"""
import csv
import io
from decimal import Decimal, ROUND_HALF_UP

from aera.budgets import BudgetBook, BudgetError

CENT = Decimal("0.01")


class BudgetToolsError(ValueError):
    """Refused with a reason. Nothing was changed when this is raised."""


def _version_number(version):
    if isinstance(version, bool) or version is None:
        raise BudgetToolsError("A budget version number is required.")
    if isinstance(version, int):
        number = version
    elif isinstance(version, str) and version.strip().isdigit():
        number = int(version.strip())
    else:
        raise BudgetToolsError("A budget version number must be a whole number like 1 or 2.")
    if number < 1:
        raise BudgetToolsError("A budget version number must be 1 or higher.")
    return number


def resolve_version(book, name, version=None):
    """The named version of a budget, or the latest version when version is None."""
    if not isinstance(book, BudgetBook) or not book.versions:
        raise BudgetToolsError("No budgets are saved in this company.")
    budget_name = str(name or "").strip()
    if not budget_name:
        raise BudgetToolsError("Choose a budget name first.")
    try:
        if version is None:
            return book.latest(budget_name)
        return book.get(budget_name, _version_number(version))
    except BudgetError as error:
        raise BudgetToolsError(f"No such budget or version: {error}.") from None


def _money_text(value):
    """Two decimal places, rounded half-up, for readable CSV amounts."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise BudgetToolsError("A budget amount is not a finite decimal.")
    rounded = value.quantize(CENT, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = Decimal("0.00")
    return f"{rounded:.2f}"


def budget_csv(book, name, version=None):
    """CSV text of one saved budget version: Account, Period, Amount; sorted by account then period."""
    chosen = resolve_version(book, name, version)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Account", "Period", "Amount"])
    for (account, period), amount in sorted(chosen.lines.items()):
        writer.writerow([account, period, _money_text(amount)])
    return out.getvalue()


def compare_versions(book, name, version_a, version_b):
    """Compare two saved versions of one budget on the union of their account and period lines.
    difference is version B minus version A; a missing line counts as zero. Exact Decimals."""
    first = resolve_version(book, name, version_a)
    second = resolve_version(book, name, version_b)
    keys = sorted(set(first.lines) | set(second.lines))
    rows = []
    total_a = Decimal("0.00")
    total_b = Decimal("0.00")
    for account, period in keys:
        amount_a = first.lines.get((account, period), Decimal("0.00"))
        amount_b = second.lines.get((account, period), Decimal("0.00"))
        total_a += amount_a
        total_b += amount_b
        rows.append({"account": account, "period": period, "amount_a": amount_a, "amount_b": amount_b,
                     "difference": amount_b - amount_a})
    return {"name": first.name, "version_a": first.version, "version_b": second.version, "rows": rows,
            "total_a": total_a, "total_b": total_b, "total_difference": total_b - total_a}

"""DRAFT (M17.02): withholding and unemployment wage/contribution reports by
jurisdiction and quarter, reconciled to the liabilities recorded in the books.

Amounts are the company's own pay records; no rate or wage base is applied here.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

KINDS = ("withholding", "unemployment_wages", "unemployment_contribution")


def quarter_of(d: date) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def report(records: list[dict], year: int) -> dict:
    out: dict[tuple, Decimal] = defaultdict(lambda: Decimal("0"))
    for r in records:
        if r["pay_date"].year != year:
            continue
        if r["kind"] not in KINDS:
            raise ValueError("Unknown report kind")
        out[(r["jurisdiction"], quarter_of(r["pay_date"]), r["kind"])] += Decimal(r["amount"])
    return dict(sorted(out.items()))


def reconcile(rep: dict, recorded: dict) -> dict:
    """recorded: {(jurisdiction, quarter, kind): amount} from the books. Any difference is shown."""
    keys = set(rep) | set(recorded)
    diffs = {}
    for k in sorted(keys):
        diff = Decimal(recorded.get(k, 0)) - rep.get(k, Decimal("0"))
        if diff != 0:
            diffs[k] = diff
    return {"matches": not diffs, "differences": diffs}

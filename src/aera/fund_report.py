"""Nonprofit fund summary report from saved donation gifts (read-only).

Reads saved gifts from the company file's "nonprofit" record group through aera.nonprofit_store
and adds gift amounts by fund and restriction class, plus counts and amounts of gifts that are
marked posted to the ledger. Nothing is written. No tax claim and no Form 990 is produced.
"""
import csv
from decimal import Decimal
from io import StringIO

from aera import nonprofit_store
from aera.nonprofit_store import NonprofitError

CENT = Decimal("0.01")
MONEY_KEYS = ("unrestricted", "temporarily restricted", "permanently restricted", "total",
              "posted_total", "unposted_total")
COLUMNS = ("Fund", "Unrestricted", "Temporarily restricted", "Permanently restricted", "Total",
           "Gifts", "Posted gifts", "Posted total")
LIMITS = ("Reads saved donation gifts only. Nothing is written to the company file.",
          "Posted totals show gifts that are marked posted to the ledger.",
          "No tax claim, receipt or Form 990 is produced.")


class FundReportError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _year(value):
    """Year filter as a whole number 1900..2200, or None for all years."""
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise FundReportError("Year must be four digits from 1900 to 2200.")
    text = str(value).strip()
    if not text:
        return None
    if len(text) != 4 or not text.isdigit():
        raise FundReportError("Year must be four digits from 1900 to 2200.")
    number = int(text)
    if not 1900 <= number <= 2200:
        raise FundReportError("Year must be four digits from 1900 to 2200.")
    return number


def _money(value):
    return format(Decimal(value).quantize(CENT), "f")


def fund_summary(store, year=None):
    """Fund totals for saved gifts, optionally only gifts dated in one calendar year."""
    chosen = _year(year)
    try:
        gifts = nonprofit_store.list_gifts(store)
    except NonprofitError as error:
        raise FundReportError(str(error)) from None
    if chosen is not None:
        prefix = f"{chosen:04d}-"
        gifts = [gift for gift in gifts if gift["date"].startswith(prefix)]
    funds = {}
    for gift in gifts:
        row = funds.setdefault(gift["fund"], {
            "unrestricted": Decimal("0.00"), "temporarily restricted": Decimal("0.00"),
            "permanently restricted": Decimal("0.00"), "total": Decimal("0.00"),
            "gift_count": 0, "posted_count": 0, "posted_total": Decimal("0.00")})
        amount = Decimal(str(gift["amount"])).quantize(CENT)
        if gift["restriction"] not in nonprofit_store.RESTRICTIONS:
            raise FundReportError("A saved gift has an unknown restriction class.")
        row[gift["restriction"]] += amount
        row["total"] += amount
        row["gift_count"] += 1
        if gift.get("posted"):
            row["posted_count"] += 1
            row["posted_total"] += amount
    rows = []
    for name in sorted(funds, key=str.casefold):
        row = funds[name]
        rows.append({
            "fund": name,
            "unrestricted": row["unrestricted"].quantize(CENT),
            "temporarily restricted": row["temporarily restricted"].quantize(CENT),
            "permanently restricted": row["permanently restricted"].quantize(CENT),
            "total": row["total"].quantize(CENT),
            "gift_count": row["gift_count"],
            "posted_count": row["posted_count"],
            "posted_total": row["posted_total"].quantize(CENT),
        })
    totals = {"unrestricted": Decimal("0.00"), "temporarily restricted": Decimal("0.00"),
              "permanently restricted": Decimal("0.00"), "total": Decimal("0.00"),
              "gift_count": 0, "posted_count": 0, "posted_total": Decimal("0.00")}
    for row in rows:
        for key in ("unrestricted", "temporarily restricted", "permanently restricted", "total",
                    "posted_total"):
            totals[key] += row[key]
        totals["gift_count"] += row["gift_count"]
        totals["posted_count"] += row["posted_count"]
    totals = {key: (value.quantize(CENT) if isinstance(value, Decimal) else value)
              for key, value in totals.items()}
    totals["unposted_total"] = (totals["total"] - totals["posted_total"]).quantize(CENT)
    return {"year": chosen, "rows": rows, "totals": totals, "limits": LIMITS}


def summary_csv(summary):
    """CSV text of one fund summary: one row per fund plus a TOTAL row."""
    out = StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in summary["rows"]:
        writer.writerow([row["fund"], _money(row["unrestricted"]), _money(row["temporarily restricted"]),
                         _money(row["permanently restricted"]), _money(row["total"]), row["gift_count"],
                         row["posted_count"], _money(row["posted_total"])])
    totals = summary["totals"]
    writer.writerow(["TOTAL", _money(totals["unrestricted"]), _money(totals["temporarily restricted"]),
                     _money(totals["permanently restricted"]), _money(totals["total"]),
                     totals["gift_count"], totals["posted_count"], _money(totals["posted_total"])])
    return out.getvalue()

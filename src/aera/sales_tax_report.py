"""Sales tax period report worksheet: read-only report of tax charged on saved invoices in a period
compared with credits already posted to each rate's payable account.

No tax return or form is produced and no rate is guessed: rates, names, percents and payable
accounts come from the saved sales tax records (aera.sales_tax_store). The report is accrual tax
charged versus ledger postings to the rate's payable account. Credits and refunds are NOT netted
out of tax collected. Nothing here writes to the company file.
"""
import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation

from aera import party_book, sales_tax_store
from aera.postings import read_postings

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
LIMITS = (
    "Read-only worksheet: no tax return or form is produced.",
    "Credits, refunds and credit memos are not netted out of tax collected.",
    "Tax collected comes from saved invoices dated in the period; posted to account comes from "
    "saved ledger postings to the rate's payable account dated in the period.",
)


class SalesTaxReportError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _iso(value, label):
    if not isinstance(value, str):
        raise SalesTaxReportError(f"{label} must be an ISO date (YYYY-MM-DD).")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise SalesTaxReportError(f"{label} must be an ISO date (YYYY-MM-DD).") from None


def check_period(start, end):
    """(start, end) ISO dates with start on or before end, or SalesTaxReportError."""
    first = _iso(start, "Start date")
    last = _iso(end, "End date")
    if first > last:
        raise SalesTaxReportError("Start date must be on or before the end date.")
    return first, last


def _money(value, label):
    if isinstance(value, bool):
        raise SalesTaxReportError(f"{label} is not a money value.")
    try:
        number = Decimal(str(value).strip() or "0")
    except (InvalidOperation, ValueError):
        raise SalesTaxReportError(f"{label} is not a money value.") from None
    if not number.is_finite():
        raise SalesTaxReportError(f"{label} is not a money value.")
    return number.quantize(CENT)


def period_summary(store, start, end):
    """Tax charged on saved invoices in the period by rate, compared with ledger postings.

    Returns a dict:
      period: {start, end}
      rows: sorted by rate name then rate id; each row has rate_id, rate_name, rate_percent,
        invoice_count, taxable_sales, tax_collected, posted_to_account, difference,
        exempt_invoice_count (invoices in the period with no tax rate; the same total on each row)
      totals: {taxable_sales, tax_collected, posted_to_account, difference}
      exempt_invoice_count: invoices in the period with no tax rate
      limits: tuple of text notes
    Exact Decimals. Rows appear for rates with at least one invoice in the period or postings to
    their payable account in the period. Only negative split values (credits) to the payable
    account count as posted tax.
    """
    first, last = check_period(start, end)
    try:
        rates = sales_tax_store.list_rates(store)
        documents = party_book.list_documents(store, "AR")
        postings = read_postings(store)
    except SalesTaxReportError:
        raise
    except Exception as error:  # damaged saved records: report plainly, never crash or write
        raise SalesTaxReportError(f"Sales tax report could not read saved data: {error}") from None

    by_id = {rate["rate_id"]: rate for rate in rates}
    rows = {}
    untaxed = 0
    for doc in documents:
        day = str(doc.get("posted_on", ""))
        if not (first <= day <= last):
            continue
        rate_id = str(doc.get("tax_rate_id", "") or "")
        try:
            tax = _money(doc.get("tax_amount", "0.00") or "0.00", "Saved tax amount")
            subtotal = _money(doc.get("subtotal", doc.get("total", "0.00")) or "0.00", "Saved subtotal")
        except SalesTaxReportError as error:
            raise SalesTaxReportError(f"Invoice {doc.get('id', '?')}: {error}") from None
        if not rate_id or tax <= 0:
            untaxed += 1
            continue
        rate = by_id.get(rate_id)
        key = rate_id
        row = rows.setdefault(key, {
            "rate_id": rate_id,
            "rate_name": rate["name"] if rate else str(doc.get("tax_rate_name", "") or "Sales tax"),
            "rate_percent": str(rate["rate_percent"]) if rate else str(doc.get("tax_rate_percent", "") or ""),
            "payable_account_id": rate["payable_account_id"] if rate else "",
            "invoice_count": 0,
            "taxable_sales": ZERO,
            "tax_collected": ZERO,
            "posted_to_account": ZERO,
        })
        row["invoice_count"] += 1
        row["taxable_sales"] += subtotal
        row["tax_collected"] += tax

    # Ledger credits to each rate's payable account in the period, grouped by payable account.
    credits_by_account = {}
    for entry in postings:
        if not isinstance(entry, dict):
            continue
        day = str(entry.get("posted_on", ""))
        if not (first <= day <= last):
            continue
        splits = entry.get("splits", ())
        if not isinstance(splits, (list, tuple)):
            raise SalesTaxReportError("Saved ledger postings are damaged: splits are not a list.")
        for split in splits:
            try:
                account_id, value = split[0], _money(split[1], "Saved ledger split")
            except (TypeError, IndexError):
                raise SalesTaxReportError("Saved ledger postings are damaged: a split is incomplete.") from None
            if value < 0:
                credits_by_account[account_id] = credits_by_account.get(account_id, ZERO) - value

    rate_by_account = {}
    for rate in rates:
        account = rate["payable_account_id"]
        if account and account not in rate_by_account:
            rate_by_account[account] = rate
    for account, credit in credits_by_account.items():
        if credit <= 0:
            continue
        rate = rate_by_account.get(account)
        if rate is None:
            continue
        row = rows.setdefault(rate["rate_id"], {
            "rate_id": rate["rate_id"], "rate_name": rate["name"], "rate_percent": str(rate["rate_percent"]),
            "payable_account_id": account, "invoice_count": 0, "taxable_sales": ZERO,
            "tax_collected": ZERO, "posted_to_account": ZERO,
        })
        row["posted_to_account"] += credit

    out_rows = []
    totals = {"taxable_sales": ZERO, "tax_collected": ZERO, "posted_to_account": ZERO, "difference": ZERO}
    for row in rows.values():
        row["difference"] = row["tax_collected"] - row["posted_to_account"]
        row["exempt_invoice_count"] = untaxed
        out_rows.append(row)
        totals["taxable_sales"] += row["taxable_sales"]
        totals["tax_collected"] += row["tax_collected"]
        totals["posted_to_account"] += row["posted_to_account"]
    totals["difference"] = totals["tax_collected"] - totals["posted_to_account"]
    out_rows.sort(key=lambda r: (r["rate_name"].casefold(), r["rate_id"]))
    for row in out_rows:
        row.pop("payable_account_id", None)
    return {"period": {"start": first, "end": last}, "rows": out_rows, "totals": totals,
            "exempt_invoice_count": untaxed, "limits": LIMITS}


def rows_csv(rows):
    """CSV text of report rows with header Rate, Percent, Invoice count, Taxable sales, Tax collected,
    Posted to account, Difference. Money has two decimals."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["Rate", "Percent", "Invoice count", "Taxable sales", "Tax collected",
                     "Posted to account", "Difference"])
    for row in rows:
        writer.writerow([row["rate_name"], str(row["rate_percent"]), str(row["invoice_count"]),
                         f"{Decimal(str(row['taxable_sales'])):.2f}", f"{Decimal(str(row['tax_collected'])):.2f}",
                         f"{Decimal(str(row['posted_to_account'])):.2f}",
                         f"{Decimal(str(row['difference'])):.2f}"])
    return buffer.getvalue()

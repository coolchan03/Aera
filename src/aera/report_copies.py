"""Kept copies of reports: what a report showed on the day, and whether the books still give the same figures.

A copy is the rows as shown, with the ledger revision and a hash, so a copy altered in the file is refused. Payroll
reports cannot be kept: a copy can be read by anyone who may read reports."""
from aera import security
from aera.company_records import load_state, update_group
from aera.snapshots import _hash
from aera.storage import CompanyStore

GROUP = "report_copies"
KINDS = ("profit_and_loss", "profit_and_loss_vs_last_year", "cash_basis_profit_and_loss", "balance_sheet",
         "balance_sheet_vs_last_year", "trial_balance", "cash_flow", "general_ledger", "general_ledger_all", "journal",
         "ar_aging", "ap_aging", "open_invoices", "open_bills", "by_customer", "by_vendor", "sales_by_item",
         "purchases_by_item", "inventory_valuation", "reconciliation_report", "sales_tax_figures", "account_list",
         "by_job", "by_project", "by_class", "by_department", "by_location", "by_fund", "by_custom")


class CopyError(ValueError):
    pass


def _digest(copy):
    return _hash(copy["kind"], copy["number"], f"{copy['start']}:{copy['end']}:{copy['account'] or ''}:"
                 f"{copy['columns']}:{copy['title']}:{copy['saved_at']}:{copy['saved_by']}:{copy['note']}",
                 copy["revision"], copy["rows"])


def saved(store):
    """Every kept copy, newest first."""
    return list(reversed(load_state(store).get(GROUP) or []))


def keep(store, result, *, start, end, account, columns, note, actor, when):
    security.permit(store.path, "records")
    if result.kind not in KINDS and not result.kind.startswith("by_tag"):  # by_tag1: a kind of tag of the company's own
        raise CopyError("A copy of this report cannot be kept: payroll reports and printed documents are left out.")
    if not result.exportable:
        raise CopyError(result.reason or "The report has no rows to keep.")
    copy = {"kind": result.kind, "title": result.title, "start": start, "end": end, "account": account or "",
            "columns": columns, "note": str(note or "").strip()[:300], "saved_by": actor, "saved_at": when,
            "revision": store.read().generation, "amount_columns": result.amount_columns,
            "rows": [["" if c is None else str(c) for c in row] for row in result.rows]}

    def add(copies):
        made = {"number": max((c["number"] for c in copies), default=0) + 1, **copy}
        made["hash"] = _digest(made)
        return copies + [made], made

    return update_group(store, GROUP, list, add)


def get(store, number):
    copy = next((c for c in saved(store) if str(c["number"]) == str(number).strip()), None)
    if copy is None:
        raise CopyError(f"There is no kept report numbered {number!r}.")
    if copy.get("hash") != _digest(copy):
        raise CopyError(f"Kept report {number} was altered after it was saved and cannot be relied on.")
    return copy


def differences(copy, rows):
    """Rows that are only in the copy, and rows that are only in the report as it stands now."""
    now = [["" if c is None else str(c) for c in row] for row in rows]
    left = list(now)
    gone = []
    for row in copy["rows"]:
        if row in left:
            left.remove(row)
        else:
            gone.append(row)
    return gone, left

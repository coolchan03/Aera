"""IIF export (QuickBooks Desktop interchange text) from the saved company file.

The output is plain tab-separated text with these block shapes (one line each, END lines close a block):

    !HDR\tPROD\tAera\tVER\t1\tREV\t1\tUNIQID\t<company id>
    !ACCN\tNAME\tACCTTYPE\tACCNUM
    ACCN\t<account name>\t<QuickBooks account type>\t<code>
    ...
    ENDACCN
    !CUST\tNAME\tADDR1\tPHONE1\tEMAIL\tTERMS
    CUST\t<name>\t<address>\t<phone>\t<email>\t<terms>
    ...
    ENDCUST
    !VEND\tNAME\tADDR1\tPHONE1\tEMAIL\tTERMS
    VEND\t<name>\t<address>\t<phone>\t<email>\t<terms>
    ...
    ENDVEND
    !TRNS\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tNAME\tMEMO
    !SPL\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tMEMO
    TRNS\tGENERAL JOURNAL\tMM/DD/YYYY\t<account>\t<first split amount>\t<description>\t
    SPL\tGENERAL JOURNAL\tMM/DD/YYYY\t<account>\t<amount>\t
    ...
    ENDTRNS

Transactions come from the saved postings (the first split on the TRNS row, the rest on SPL rows) and
use the same header columns, date order and block ends that aera.imports.parse_iif reads, so an
export can be imported back with the existing IIF import. Account types are mapped from Aera's types
to QuickBooks names; an unknown saved type is written as it is. Tabs and line breaks in text fields
become spaces. Nothing is uploaded and no ledger is changed.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from aera import postings
from aera.chart_records import read_chart
from aera.party_book import list_parties
from aera.storage import CompanyStore


class TransferError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


ACCOUNT_TYPE_MAP = {
    "BANK": "Bank",
    "CASH": "Cash",
    "CREDIT": "Credit Card",
    "ASSET": "Other Asset",
    "LIABILITY": "Other Liability",
    "EQUITY": "Equity",
    "INCOME": "Income",
    "EXPENSE": "Expense",
    "RECEIVABLE": "Accounts Receivable",
    "PAYABLE": "Accounts Payable",
}

PARTY_COLUMNS = ("NAME", "ADDR1", "PHONE1", "EMAIL", "TERMS")


def _clean(value):
    """One IIF field: text without tabs or line breaks."""
    return " ".join(str(value or "").replace("\t", " ").splitlines()).strip()


def _date(text):
    """ISO date to the IIF MM/DD/YYYY form."""
    value = str(text or "").strip()
    try:
        if len(value) != 10 or value[4] != "-" or value[7] != "-":
            raise ValueError(value)
        parsed = date.fromisoformat(value)
    except ValueError:
        raise TransferError(f"posting date {value!r} is not a valid YYYY-MM-DD date. Nothing was exported.") from None
    return f"{parsed.month:02d}/{parsed.day:02d}/{parsed.year:04d}"


def _amount(text):
    try:
        value = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise TransferError(f"posting split amount {text!r} is not a number. Nothing was exported.") from None
    if not value.is_finite():
        raise TransferError("posting split amount is not finite. Nothing was exported.")
    return format(value, "f")


def _account_names(store):
    chart = read_chart(store)
    if chart is None:
        return {}
    return {a["account_id"]: a["name"] for a in chart.get("accounts", [])}


def export_iif(store):
    """IIF text for the saved company file. Deterministic: the same saved data gives the same text."""
    metadata = CompanyStore(store.path).read().metadata
    company_id = _clean(metadata.get("company_id", ""))
    lines = [f"!HDR\tPROD\tAera\tVER\t1\tREV\t1\tUNIQID\t{company_id}"]

    chart = read_chart(store)
    if chart is not None:
        lines.append("!ACCN\tNAME\tACCTTYPE\tACCNUM")
        for account in chart.get("accounts", []):
            kind = account.get("account_type", "")
            mapped = ACCOUNT_TYPE_MAP.get(kind, kind)
            lines.append("\t".join(("ACCN", _clean(account.get("name", "")), _clean(mapped),
                                    _clean(account.get("code", "")))))
        lines.append("ENDACCN")

    parties = list_parties(store)
    customers = [p for p in parties if p["kind"] == "customer"]
    vendors = [p for p in parties if p["kind"] == "vendor"]
    for prefix, end, rows in (("CUST", "ENDCUST", customers), ("VEND", "ENDVEND", vendors)):
        lines.append("!" + prefix + "\t" + "\t".join(PARTY_COLUMNS))
        for party in rows:
            lines.append("\t".join((prefix, _clean(party.get("name", "")), _clean(party.get("address", "")),
                                    _clean(party.get("phone", "")), _clean(party.get("email", "")),
                                    _clean(party.get("default_terms", "")))))
        lines.append(end)

    names = _account_names(store)
    saved = postings.read_postings(store)
    if saved:
        lines.append("!TRNS\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tNAME\tMEMO")
        lines.append("!SPL\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tMEMO")
        for entry in saved:
            splits = entry.get("splits") or []
            if not splits:
                raise TransferError("a saved posting has no splits. Nothing was exported.")
            when = _date(entry.get("posted_on", ""))
            description = _clean(entry.get("description", ""))
            rows = []
            for account_id, value in splits:
                rows.append((_clean(names.get(account_id, account_id)), _amount(value)))
            lines.append("\t".join(("TRNS", "GENERAL JOURNAL", when, rows[0][0], rows[0][1], description, "")))
            for account, amount in rows[1:]:
                lines.append("\t".join(("SPL", "GENERAL JOURNAL", when, account, amount, "")))
            lines.append("ENDTRNS")
    return "\n".join(lines) + "\n"


def write_iif(store, path):
    """Write the IIF text to path as UTF-8. Returns the path."""
    text = export_iif(store)
    try:
        Path(path).write_text(text, encoding="utf-8", newline="\n")
    except OSError as error:
        raise TransferError(f"could not write the file: {error}. Nothing was exported.") from None
    return Path(path)

"""Versioned JSON codec for in-memory records persisted inside the .aera envelope.

Schema version 1. Unknown schema versions and unknown top-level keys are rejected. Amounts are
exact decimal strings. Encoding is deterministic, so equal records produce equal hashes.

Every record group is registered once in GROUP_CODECS with an encoder (value -> JSON value) and a
decoder (JSON value -> value). Adding a group means adding one entry to that table.
"""
import json
from decimal import Decimal

from aera.audit_log import AuditError, verify_chain
from aera.ar_ap import ReceivablesBook
from aera.budgets import BudgetBook, BudgetVersion
from aera.bank_lines import BankLineBook
from aera.controls import AdjustingProposal, Line
from aera.definitions import DefinitionStore
from aera.payroll_flow import PayrollEntry
from aera.payroll_v1 import pay_run_from_dict, pay_run_to_dict
from aera.reconciliation import ReconciliationHistory
from aera.snapshots import ReportSnapshot

SCHEMA_VERSION = 1


class RecordsError(ValueError):
    pass


def _dec(text):
    return Decimal(text)


def _identity(value):
    return value


def _dec_audit(data):
    try:
        return verify_chain(data)
    except AuditError as error:
        raise RecordsError(f"audit log failed verification: {error}") from None


def _enc_budgets(book):
    return [
        {"name": v.name, "version": v.version, "created_by": v.created_by, "reason": v.reason,
         "lines": [[account, period, str(amount)] for (account, period), amount in sorted(v.lines.items())]}
        for v in book.versions]


def _dec_budgets(data):
    versions = tuple(
        BudgetVersion(v["name"], v["version"],
                      {(a, p): _dec(amt) for a, p, amt in v["lines"]},
                      v["created_by"], v["reason"])
        for v in data)
    return BudgetBook(versions)


def _enc_snapshots(snapshots):
    return [
        {"definition_id": s.definition_id, "definition_version": s.definition_version,
         "definition_hash": s.definition_hash, "source_revision": s.source_revision,
         "rows": [list(r) for r in s.rows], "snapshot_hash": s.snapshot_hash}
        for s in snapshots]


def _dec_snapshots(data):
    return [
        ReportSnapshot(s["definition_id"], s["definition_version"], s["definition_hash"],
                       s["source_revision"], tuple(tuple(r) for r in s["rows"]), s["snapshot_hash"])
        for s in data]


def _enc_adjustments(proposals):
    return [
        {"proposal_id": p.proposal_id, "lines": [[l.account, str(l.amount)] for l in p.lines],
         "reason": p.reason, "proposed_by": p.proposed_by, "status": p.status,
         "approved_by": p.approved_by, "native_status": p.native_status}
        for p in proposals]


def _dec_adjustments(data):
    return [
        AdjustingProposal(p["proposal_id"], tuple(Line(a, _dec(amt)) for a, amt in p["lines"]),
                          p["reason"], p["proposed_by"], p["status"], p["approved_by"],
                          p["native_status"])
        for p in data]


def _enc_templates(store):
    return json.loads(store.to_json())


def _dec_templates(data):
    return DefinitionStore.from_json(json.dumps(data))


# group name -> (encoder, decoder). Order is irrelevant because JSON is written with sorted keys.
GROUP_CODECS = {
    "reconciliation": (lambda v: v.to_dict(), ReconciliationHistory.from_dict),
    "templates": (_enc_templates, _dec_templates),
    "budgets": (_enc_budgets, _dec_budgets),
    "snapshots": (_enc_snapshots, _dec_snapshots),
    "feeds": (_identity, _identity),
    "collections": (_identity, _identity),
    "adjustments": (_enc_adjustments, _dec_adjustments),
    "receivables": (lambda v: v.to_dict(), ReceivablesBook.from_dict),
    "payroll": (lambda rows: [e.to_dict() for e in rows],
                lambda data: tuple(PayrollEntry.from_dict(item) for item in data)),
    "pay_runs": (lambda rows: [pay_run_to_dict(r) for r in rows],
                 lambda data: tuple(pay_run_from_dict(item) for item in data)),
    "postings": (_identity, _identity),
    "bank_lines": (lambda v: v.to_dict(), BankLineBook.from_dict),
    "parties": (_identity, _identity),
    "chart": (_identity, _identity),
    "arap_links": (_identity, _identity),
    "audit": (verify_chain, _dec_audit),
    "import_mappings": (_identity, _identity),
    "payroll_accounts": (_identity, _identity),
    "deposit_corrections": (_identity, _identity),
    "assets": (_identity, _identity),
    "loans": (_identity, _identity),
    "users": (_identity, _identity),
    "tax_mapping": (_identity, _identity),
    "tax_profile": (_identity, _identity),
    "inventory": (_identity, _identity),
    "bank_rules": (_identity, _identity),
    **{group: (_identity, _identity) for group in
       ("list_status", "direct_deposit", "document_accounts", "employee_history", "worksheet_posted", "worksheet_posted_ids", "bank_line_releases", "reconciliation_undone", "bill_references", "ai_proposals", "ai_settings", "loan_rates", "accruals", "forecasts", "workpapers", "employees_pay", "check_book", "orders", "mileage", "funds", "job_costs", "group_companies", "close_checklist", "tax_depreciation", "leases", "asset_market_values", "loan_split_rules", "loan_statements", "bank_imports", "entry_tags", "entry_line_tags", "tag_kinds", "check_layout", "report_designs", "screen_requests", "owners", "salesreceipt", "financecharge", "finance_charges", "receipt_deposit_accounts", "write_off_accounts", "products", "pricelevels", "logo", "creditlimits", "discount", "receivepayments", "search", "businessinfo", "openingbalances", "copydoc", "writeoff", "memorized", "list_history", "report_copies", "statementreconcile", "partycredits", "paybills", "paysalestax", "cancelreceipt", "bookdepreciation", "assetdisposal", "book_depreciation", "deposits", "made_deposits",
        "employer_rates", "opening_payroll", "delaware_withholding", "backup_withholding", "payoff_quotes",
        "period_lock", "exchange", "loan_approvals", "taxora_imports", "taxora_settings")},
    "attachments": (_identity, _identity),
    "benchmarks": (_identity, _identity),
    "backup_schedule": (_identity, _identity),
}
_KEYS = tuple(GROUP_CODECS)


def encode_records(records):
    unknown = set(records) - set(_KEYS)
    if unknown:
        raise RecordsError(f"unknown record groups: {', '.join(sorted(unknown))}")
    out = {"schema_version": SCHEMA_VERSION}
    for group, (encode, _decode) in GROUP_CODECS.items():
        if group in records:
            out[group] = encode(records[group])
    return json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def decode_records(text):
    try:
        data = json.loads(text)
    except ValueError:
        raise RecordsError("records are not valid JSON") from None
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise RecordsError("unsupported records schema version")
    unknown = set(data) - set(_KEYS) - {"schema_version"}
    if unknown:
        raise RecordsError("This company file was saved by a newer version of Aera. Install that version, or restore "
                           "the backup made before the upgrade. Nothing was changed. "
                           f"(unknown record groups: {', '.join(sorted(unknown))})")
    out = {}
    for group, (_encode, decode) in GROUP_CODECS.items():
        if group in data:
            out[group] = decode(data[group])
    return out

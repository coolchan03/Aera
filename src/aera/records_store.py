"""Versioned JSON codec for in-memory records persisted inside the .aera envelope.

Schema version 1. Unknown schema versions and unknown top-level keys are rejected. Amounts are
exact decimal strings. Encoding is deterministic, so equal records produce equal hashes.
"""
import json
from decimal import Decimal

from aera.audit_log import AuditError, verify_chain
from aera.ar_ap import ReceivablesBook
from aera.budgets import BudgetBook, BudgetVersion
from aera.bank_lines import BankLineBook
from aera.controls import AdjustingProposal, Line
from aera.definitions import DefinitionStore
from aera.forecast_versions import ForecastBook
from aera.payroll_flow import PayrollEntry
from aera.payroll_v1 import pay_run_from_dict, pay_run_to_dict
from aera.reconciliation import ReconciliationHistory
from aera.snapshots import ReportSnapshot

SCHEMA_VERSION = 1
_KEYS = ("reconciliation", "templates", "budgets", "snapshots", "feeds", "collections",
"adjustments", "receivables", "payroll", "postings", "pay_runs", "bank_lines", "parties",
"chart", "arap_links", "audit", "import_mappings", "payroll_accounts", "deposit_corrections",
"attachments", "assets", "loans", "bank_rules", "recurring", "purchases", "inventory", "nonprofit",
"time_tracking", "sales_tax", "vehicles", "prepaid", "jobs", "leases", "vendor_tax",
"estimates", "functional_expenses", "hr", "recurring_docs", "expense_reports", "state_tax_pay",
"report_footnotes", "state_sales_tax", "mobile_sync", "tax_form_info", "report_designer",
"forecast_versions", "control_records", "tax_filings", "payroll_setup", "asset_tax",
"check_books", "group_records", "printer_alignment")
_RAW_KEYS = ("control_records", "tax_filings", "payroll_setup", "asset_tax", "check_books", "group_records",
             "printer_alignment")


class RecordsError(ValueError):
    pass


def _dec(text):
    return Decimal(text)


def encode_records(records):
    unknown = set(records) - set(_KEYS)
    if unknown:
        raise RecordsError(f"unknown record groups: {', '.join(sorted(unknown))}")
    out = {"schema_version": SCHEMA_VERSION}
    if "reconciliation" in records:
        out["reconciliation"] = records["reconciliation"].to_dict()
    if "templates" in records:
        out["templates"] = json.loads(records["templates"].to_json())
    if "budgets" in records:
        out["budgets"] = [
            {"name": v.name, "version": v.version, "created_by": v.created_by, "reason": v.reason,
             "lines": [[account, period, str(amount)] for (account, period), amount in sorted(v.lines.items())]}
            for v in records["budgets"].versions]
    if "snapshots" in records:
        out["snapshots"] = [s.to_dict() for s in records["snapshots"]]
    if "forecast_versions" in records:
        out["forecast_versions"] = records["forecast_versions"].to_payload()
    if "feeds" in records:
        out["feeds"] = records["feeds"]
    if "collections" in records:
        out["collections"] = records["collections"]
    if "adjustments" in records:
        out["adjustments"] = [
            {"proposal_id": p.proposal_id, "lines": [[l.account, str(l.amount)] for l in p.lines],
             "reason": p.reason, "proposed_by": p.proposed_by, "status": p.status,
             "approved_by": p.approved_by, "native_status": p.native_status}
            for p in records["adjustments"]]
    if "receivables" in records:
        out["receivables"] = records["receivables"].to_dict()
    if "payroll" in records:
        out["payroll"] = [e.to_dict() for e in records["payroll"]]
    if "pay_runs" in records:
        out["pay_runs"] = [pay_run_to_dict(r) for r in records["pay_runs"]]
    if "postings" in records:
        out["postings"] = records["postings"]
    if "bank_lines" in records:
        out["bank_lines"] = records["bank_lines"].to_dict()
    if "parties" in records:
        out["parties"] = records["parties"]
    if "chart" in records:
        out["chart"] = records["chart"]
    if "arap_links" in records:
        out["arap_links"] = records["arap_links"]
    if "audit" in records:
        out["audit"] = verify_chain(records["audit"])
    if "import_mappings" in records:
        out["import_mappings"] = records["import_mappings"]
    if "payroll_accounts" in records:
        out["payroll_accounts"] = records["payroll_accounts"]
    if "deposit_corrections" in records:
        out["deposit_corrections"] = records["deposit_corrections"]
    if "attachments" in records:
        out["attachments"] = records["attachments"]
    if "assets" in records:
        out["assets"] = records["assets"]
    if "loans" in records:
        out["loans"] = records["loans"]
    if "bank_rules" in records:
        out["bank_rules"] = records["bank_rules"]
    if "recurring" in records:
        out["recurring"] = records["recurring"]
    if "purchases" in records:
        out["purchases"] = records["purchases"]
    if "inventory" in records:
        out["inventory"] = records["inventory"]
    if "nonprofit" in records:
        out["nonprofit"] = records["nonprofit"]
    if "time_tracking" in records:
        out["time_tracking"] = records["time_tracking"]
    if "sales_tax" in records:
        out["sales_tax"] = records["sales_tax"]
    if "vehicles" in records:
        out["vehicles"] = records["vehicles"]
    if "prepaid" in records:
        out["prepaid"] = records["prepaid"]
    if "jobs" in records:
        out["jobs"] = records["jobs"]
    if "leases" in records:
        out["leases"] = records["leases"]
    if "vendor_tax" in records:
        out["vendor_tax"] = records["vendor_tax"]
    if "estimates" in records:
        out["estimates"] = records["estimates"]
    if "functional_expenses" in records:
        out["functional_expenses"] = records["functional_expenses"]
    if "hr" in records:
        out["hr"] = records["hr"]
    if "recurring_docs" in records:
        out["recurring_docs"] = records["recurring_docs"]
    if "expense_reports" in records:
        out["expense_reports"] = records["expense_reports"]
    if "state_tax_pay" in records:
        out["state_tax_pay"] = records["state_tax_pay"]
    if "report_footnotes" in records:
        out["report_footnotes"] = records["report_footnotes"]
    if "state_sales_tax" in records:
        out["state_sales_tax"] = records["state_sales_tax"]
    if "mobile_sync" in records:
        out["mobile_sync"] = records["mobile_sync"]
    if "report_designer" in records:
        out["report_designer"] = records["report_designer"]
    if "tax_form_info" in records:
        out["tax_form_info"] = records["tax_form_info"]
    for key in _RAW_KEYS:
        if key in records:
            out[key] = records[key]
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
        raise RecordsError(f"unknown record groups: {', '.join(sorted(unknown))}")
    out = {}
    if "reconciliation" in data:
        out["reconciliation"] = ReconciliationHistory.from_dict(data["reconciliation"])
    if "templates" in data:
        out["templates"] = DefinitionStore.from_json(json.dumps(data["templates"]))
    if "budgets" in data:
        versions = tuple(
            BudgetVersion(v["name"], v["version"],
                          {(a, p): _dec(amt) for a, p, amt in v["lines"]},
                          v["created_by"], v["reason"])
            for v in data["budgets"])
        out["budgets"] = BudgetBook(versions)
    if "snapshots" in data:
        out["snapshots"] = [ReportSnapshot.from_dict(s) for s in data["snapshots"]]
    if "forecast_versions" in data:
        out["forecast_versions"] = ForecastBook.from_payload(data["forecast_versions"])
    if "feeds" in data:
        out["feeds"] = data["feeds"]
    if "collections" in data:
        out["collections"] = data["collections"]
    if "adjustments" in data:
        out["adjustments"] = [
            AdjustingProposal(p["proposal_id"], tuple(Line(a, _dec(amt)) for a, amt in p["lines"]),
                              p["reason"], p["proposed_by"], p["status"], p["approved_by"],
                              p["native_status"])
            for p in data["adjustments"]]
    if "receivables" in data:
        out["receivables"] = ReceivablesBook.from_dict(data["receivables"])
    if "payroll" in data:
        out["payroll"] = tuple(PayrollEntry.from_dict(item) for item in data["payroll"])
    if "pay_runs" in data:
        out["pay_runs"] = tuple(pay_run_from_dict(item) for item in data["pay_runs"])
    if "postings" in data:
        out["postings"] = data["postings"]
    if "bank_lines" in data:
        out["bank_lines"] = BankLineBook.from_dict(data["bank_lines"])
    if "parties" in data:
        out["parties"] = data["parties"]
    if "chart" in data:
        out["chart"] = data["chart"]
    if "arap_links" in data:
        out["arap_links"] = data["arap_links"]
    if "audit" in data:
        try:
            out["audit"] = verify_chain(data["audit"])
        except AuditError as error:
            raise RecordsError(f"audit log failed verification: {error}") from None
    if "import_mappings" in data:
        out["import_mappings"] = data["import_mappings"]
    if "payroll_accounts" in data:
        out["payroll_accounts"] = data["payroll_accounts"]
    if "deposit_corrections" in data:
        out["deposit_corrections"] = data["deposit_corrections"]
    if "attachments" in data:
        out["attachments"] = data["attachments"]
    if "assets" in data:
        out["assets"] = data["assets"]
    if "loans" in data:
        out["loans"] = data["loans"]
    if "bank_rules" in data:
        out["bank_rules"] = data["bank_rules"]
    if "recurring" in data:
        out["recurring"] = data["recurring"]
    if "purchases" in data:
        out["purchases"] = data["purchases"]
    if "inventory" in data:
        out["inventory"] = data["inventory"]
    if "nonprofit" in data:
        out["nonprofit"] = data["nonprofit"]
    if "time_tracking" in data:
        out["time_tracking"] = data["time_tracking"]
    if "sales_tax" in data:
        out["sales_tax"] = data["sales_tax"]
    if "vehicles" in data:
        out["vehicles"] = data["vehicles"]
    if "prepaid" in data:
        out["prepaid"] = data["prepaid"]
    if "jobs" in data:
        out["jobs"] = data["jobs"]
    if "leases" in data:
        out["leases"] = data["leases"]
    if "vendor_tax" in data:
        out["vendor_tax"] = data["vendor_tax"]
    if "estimates" in data:
        out["estimates"] = data["estimates"]
    if "functional_expenses" in data:
        out["functional_expenses"] = data["functional_expenses"]
    if "hr" in data:
        out["hr"] = data["hr"]
    if "recurring_docs" in data:
        out["recurring_docs"] = data["recurring_docs"]
    if "expense_reports" in data:
        out["expense_reports"] = data["expense_reports"]
    if "state_tax_pay" in data:
        out["state_tax_pay"] = data["state_tax_pay"]
    if "report_footnotes" in data:
        out["report_footnotes"] = data["report_footnotes"]
    if "state_sales_tax" in data:
        out["state_sales_tax"] = data["state_sales_tax"]
    if "mobile_sync" in data:
        out["mobile_sync"] = data["mobile_sync"]
    if "report_designer" in data:
        out["report_designer"] = data["report_designer"]
    if "tax_form_info" in data:
        out["tax_form_info"] = data["tax_form_info"]
    for key in _RAW_KEYS:
        if key in data:
            out[key] = data[key]
    return out

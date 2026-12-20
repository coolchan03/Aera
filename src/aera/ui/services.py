"""Service layer for the desktop shell: company create/open/switch and demo loading.

Widgets call these functions only. Posting and reading go through CompanyService and CompanyStore.
"""
import os
import sqlite3
from uuid import uuid4
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore

DEMO_NAME = "DEMO Synthetic Company"
ACCOUNT_ACTOR = "aera-desktop-ui"


class EngineUnavailable(RuntimeError):
    """Raised when a real company needs the native engine and none is configured."""


@dataclass(frozen=True)
class Workspace:
    path: Path
    name: str
    demo: bool
    service: object = None  # CompanyService or None when no engine is configured

    def summary(self):
        snapshot = CompanyStore(self.path).read()
        return {"name": snapshot.metadata.get("name", ""), "path": str(self.path),
                "generation": snapshot.generation, "demo": self.demo,
                "currency": snapshot.metadata.get("currency", "")}


def engine_from_environment(stage_root):
    """Build the native engine from AERA_GNUCASH_PYTHON, or from a bundled gnucash-runtime folder.

    AERA_GNUCASH_PYTHON is an explicit choice and wins. Without it, a validated folder named
    gnucash-runtime next to the app (or the project .runtime folder in development) is used.
    Returns None when neither is present: the app then runs without the native engine. A bundled
    folder that exists but is damaged raises aera.bundled_runtime.BundledRuntimeError.
    """
    python = os.environ.get("AERA_GNUCASH_PYTHON", "")
    if python:
        from aera.engine import GnuCashEngine
        return GnuCashEngine(Path(python), Path(stage_root))
    from aera.bundled_runtime import find_runtime
    bundle = find_runtime()
    if bundle is None:
        return None
    from aera.engine import GnuCashEngine
    return GnuCashEngine(bundle.python, Path(stage_root), module_paths=bundle.module_paths,
                         dll_paths=bundle.dll_paths, build_dir=bundle.build_dir)


def read_dashboard(workspace, as_of=None):
    """Dashboard summary from the saved postings. None when no company is open.

    as_of defaults to the latest saved posting date, so figures are not taken over an empty period.
    Raises ValueError when a company has postings whose accounts have no known type."""
    if workspace is None:
        return None
    from aera.dashboard import dashboard_summary
    from aera.postings import read_postings
    postings = read_postings(CompanyStore(workspace.path))
    if not postings:
        return dashboard_summary([], {}, as_of or "")
    if as_of is None:
        as_of = max(p["posted_on"] for p in postings)
    types, _names, _cash = company_types(workspace)
    return dashboard_summary(postings, types, as_of)


def company_types(workspace):
    """(types, names, cash accounts). Demo: labelled demo data only. Real company: the saved chart in the
    company file (records group "chart"); an empty result when the file has no saved chart."""
    from aera.chart_records import chart_types_and_names, read_chart
    from aera.ui.demo import DEMO_ACCOUNT_NAMES, DEMO_ACCOUNT_TYPES
    if workspace.demo:
        cash = [a for a, t in DEMO_ACCOUNT_TYPES.items() if t == "ASSET"]
        return dict(DEMO_ACCOUNT_TYPES), dict(DEMO_ACCOUNT_NAMES), cash
    return chart_types_and_names(read_chart(CompanyStore(workspace.path)))


def read_accounts(workspace):
    """Account types, names and saved postings for the chart of accounts. Demo types only for demo files;
    a real company has no account list in the UI yet, so it is empty and reported as such."""
    if workspace is None:
        return {"types": {}, "names": {}, "postings": []}
    from aera.chart_records import read_chart
    from aera.postings import read_postings
    postings = read_postings(CompanyStore(workspace.path))
    types, names, _cash = company_types(workspace)
    chart = None if workspace.demo else read_chart(CompanyStore(workspace.path))
    return {"types": types, "names": names, "postings": postings, "chart": chart}


def pay_runs(workspace):
    """Saved pay runs of the open company, in saved order. Empty when no company is open."""
    if workspace is None:
        return ()
    from aera.payroll_run_store import load_pay_runs
    return load_pay_runs(CompanyStore(workspace.path))


def payroll_accounts(workspace):
    """Role-to-account mapping saved in the company file (records group "payroll_accounts"). Only mapped
    roles appear; an unset role makes posting refuse with that role's name. Empty when no company is open."""
    if workspace is None:
        return {}
    from aera.payroll_accounts import partial_accounts
    return partial_accounts(CompanyStore(workspace.path))


def approve_pay_run(workspace, run_id, approver):
    """Approve a saved draft pay run. Raises PayrollV1Error for a refusal; nothing changes then."""
    from aera.payroll_posting import approve_saved_pay_run
    from aera.payroll_v1 import PayrollV1Error
    if workspace is None:
        raise PayrollV1Error("no company is open")
    return approve_saved_pay_run(CompanyStore(workspace.path), run_id, approver)


def post_pay_run_to_ledger(workspace, run_id, actor, accounts=None):
    """Post an approved saved pay run through the company's posting boundary. Returns the run with its
    journal status: "posted native" with a transaction id, or "pending native" when no native runtime
    is available. Refusals and native failures raise and leave the saved run unchanged."""
    from aera.payroll_posting import post_saved_pay_run
    from aera.payroll_v1 import PayrollV1Error
    if workspace is None:
        raise PayrollV1Error("no company is open")
    expected = CompanyStore(workspace.path).read().generation
    return post_saved_pay_run(workspace.service, workspace.path, run_id,
                              payroll_accounts(workspace) if accounts is None else accounts,
                              expected_generation=expected, actor=actor, approved=True)


def existing_recent(paths):
    """Recent company paths whose files still exist, in the saved order."""
    return [p for p in paths if Path(p).is_file()]


def _read_or_none(read):
    """(value, note). A read that fails gives (None, reason) so the UI shows 'not available', never zero."""
    try:
        return read(), ""
    except (ValueError, KeyError, TypeError) as error:
        return None, str(error)


def read_tasks(workspace, as_of):
    """Outstanding tasks from the saved company records. None for a value means it cannot be read here."""
    if workspace is None:
        return None
    from aera.company_records import aging_summaries, load_state
    from aera.payroll_run_store import load_pay_runs
    store = CompanyStore(workspace.path)

    def unapproved_runs():
        return sum(1 for run in load_pay_runs(store) if run.status == "draft")

    def overdue_receivables():
        if "receivables" not in load_state(store):
            return Decimal("0")  # no receivables recorded in this company
        ar, _ = aging_summaries(store, as_of)
        total = Decimal("0")
        for center in ar.values():
            youngest = next(iter(center["buckets"].values()))
            total += center["total"] - youngest
        return total

    def unmatched_lines():
        book = load_state(store).get("bank_lines")
        if book is None:
            return None  # no feed was synced into this company file: not available, not zero
        return book.unmatched_count()

    runs, runs_note = _read_or_none(unapproved_runs)
    overdue, overdue_note = _read_or_none(overdue_receivables)
    unmatched, unmatched_note = _read_or_none(unmatched_lines)
    if unmatched is None and not unmatched_note:
        unmatched_note = "No bank feed has been synced into this company file."
    return [
        {"label": "Unapproved pay runs", "value": runs, "note": runs_note or "Pay runs still in draft."},
        {"label": "Unmatched bank lines", "value": unmatched,
         "note": unmatched_note or "Saved feed lines not yet categorised, matched or posted."},
        {"label": "Receivables over 30 days old", "value": overdue,
         "note": overdue_note or "Open customer invoices older than 30 days from their date."},
    ]


def read_reconciliation(workspace):
    """Latest saved reconciliation (any account), or the reason none can be shown."""
    if workspace is None:
        return None

    def latest():
        from aera.company_records import load_state
        history = load_state(CompanyStore(workspace.path)).get("reconciliation")
        records = history.to_dict()["records"] if history is not None else []
        if not records:
            return {"status": "not reconciled yet"}
        last = max(records, key=lambda r: r["sequence"])
        return {"status": "reconciled", "statement_date": last["statement_date"],
                "difference": last["difference"], "account_id": last["account_id"]}

    value, note = _read_or_none(latest)
    return value if value is not None else {"status": "not available", "note": note}


def change_account(workspace, action, *, command_id=None, account_id=None, **fields):
    """Create or edit one account through the native engine. Refused (nothing written) when no company is
    open, for the demo company, when no native engine is configured, or for any other action."""
    from aera.account_view import AccountChangeRefused, check_account_change
    check_account_change(workspace, action)
    if command_id is None:
        command_id = str(uuid4())
    path = workspace.path
    expected = CompanyStore(path).read().generation
    if action == "create":
        return workspace.service.create_account(
            path, command_id=command_id, expected_generation=expected, actor=ACCOUNT_ACTOR,
            approved=True, **fields)
    if action == "edit":
        return workspace.service.update_account(
            path, command_id=command_id, account_id=account_id, changes=fields,
            expected_generation=expected, actor=ACCOUNT_ACTOR, approved=True)
    if action == "delete":
        return workspace.service.delete_account(
            path, command_id=command_id, account_id=account_id,
            expected_generation=expected, actor=ACCOUNT_ACTOR, approved=True)
    raise AccountChangeRefused(f"Account {action} is not available.")


def import_chart_csv(workspace, csv_text):
    """Import accounts from CSV text through the native account-create path. Refused for the demo,
    for a company without an engine, and for any invalid row before the first account is created."""
    from aera.account_view import AccountChangeRefused, check_account_change
    from aera.chart_import import ChartImportError, import_chart_csv as _import
    check_account_change(workspace, "create")
    try:
        return _import(workspace.service, workspace.path, csv_text, actor=ACCOUNT_ACTOR, approved=True)
    except ChartImportError:
        raise


def report_accounts(workspace):
    """(account id, display name) pairs from saved postings, for the General Ledger account picker."""
    if workspace is None:
        return []
    from aera.postings import read_postings
    _types, names, _cash = company_types(workspace)
    accounts = sorted({account for p in read_postings(CompanyStore(workspace.path)) for account, _ in p["splits"]})
    return [(a, names.get(a) or a) for a in accounts]


def run_report(workspace, kind, start, end, account=None, hide_zero=False, basis="accrual",
               filters=None, tax_adjustments=None):
    """One report over the saved company file. basis is accrual (default), cash or tax.
    Accrual uses saved postings; cash uses saved AR/AP, fee and prepaid records; tax is a draft
    presentation with caller-supplied adjustments. Demo types come only from the labelled demo file."""
    from aera.company_records import load_state
    from aera.postings import read_postings
    from aera.ui import report_view
    if workspace is None:
        return report_view.ReportResult(kind, kind, (), "unavailable", "No company is open.",
                                        (), 0, basis if basis in report_view.BASES else "accrual")
    store = CompanyStore(workspace.path)
    snapshot = store.read()
    postings = read_postings(store)
    types, names, cash = company_types(workspace)
    state = load_state(store)
    return report_view.build_report(kind, postings, start=start, end=end, types=types, names=names,
                                    demo=workspace.demo, account=account, cash_accounts=cash,
                                    hide_zero=hide_zero, receivables_book=state.get("receivables"),
                                    links=state.get("arap_links", []), basis=basis,
                                    source_revision=snapshot.generation, filters=filters,
                                    tax_adjustments=tax_adjustments, prepaids=state.get("prepaid", ()))


def run_cash_flow_reconciliation(workspace, start, end, *, filters=None, noncash_adjustments=None):
    """Direct and indirect cash flow with an explicit unforced difference. None when no company."""
    from aera.company_records import load_state
    from aera.postings import read_postings
    from aera.ui import report_view
    if workspace is None:
        return None
    store = CompanyStore(workspace.path)
    snapshot = store.read()
    types, _names, cash = company_types(workspace)
    if not types or not cash:
        return report_view._unavailable(
            "cash_flow", "Cash Flow reconciliation",
            "Account types or cash accounts are not available for this company.",
            source_revision=snapshot.generation)
    splits = report_view.splits_from_postings(read_postings(store))
    try:
        return report_view.cash_flow_reconciliation(splits, types, cash, start, end,
                                                    snapshot.generation, filters=filters,
                                                    noncash_adjustments=noncash_adjustments)
    except Exception as error:
        from aera import reports
        if isinstance(error, reports.ReportError):
            return report_view._unavailable("cash_flow", "Cash Flow reconciliation", str(error),
                                            source_revision=snapshot.generation)
        raise


def run_report_definition(workspace, definition_id, version=None, *, filters=None, account=None):
    """Run one saved definition version over saved postings. Returns a DefinitionResult or raises."""
    from aera.company_records import load_state
    from aera.definitions import run_definition
    from aera.postings import read_postings
    from aera.ui import report_view
    if workspace is None:
        raise ValueError("No company is open.")
    store = CompanyStore(workspace.path)
    snapshot = store.read()
    state = load_state(store)
    definitions = state.get("templates")
    if definitions is None:
        raise ValueError("No saved report definitions in this company.")
    definition = definitions.latest(definition_id) if version is None else definitions.get(definition_id, version)
    types, names, cash = company_types(workspace)
    splits = report_view.splits_from_postings(read_postings(store))
    return run_definition(definition, splits, types, names=names, source_revision=snapshot.generation,
                          filters=filters, account=account, cash_accounts=cash)


def create_company(path, name, engine):
    if engine is None:
        raise EngineUnavailable("No native GnuCash engine is configured. Set AERA_GNUCASH_PYTHON, "
                                 "or add a bundled runtime folder named gnucash-runtime next to the app.")
    path = Path(path)
    if path.exists():
        raise ValueError(f"{path.name} already exists; choose a new file name.")
    service = CompanyService(engine)
    service.create(path, name=name)
    return open_company(path, engine)


def open_company(path, engine=None):
    path = Path(path)
    try:
        snapshot = CompanyStore(path).read()
    except sqlite3.Error:
        raise ValueError("the file is not a readable Aera company") from None
    name = snapshot.metadata.get("name", path.stem)
    service = CompanyService(engine) if engine is not None else None
    return Workspace(path=path, name=name, demo=False, service=service)


def load_demo(folder):
    """Create or reopen the synthetic demo company in a separate folder. Demo data never enters a real file."""
    from aera.ui.demo import DemoEngine, DEMO_POSTINGS
    folder = Path(folder) / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "DEMO-Synthetic-v2.aera"
    engine = DemoEngine()
    service = CompanyService(engine)
    if not path.exists():
        service.create(path, name=DEMO_NAME)
        company_id = CompanyStore(path).read().metadata["company_id"]
        for index, (day, amount, memo) in enumerate(DEMO_POSTINGS, start=1):
            command = PostingCommand(str(uuid5(NAMESPACE_URL, f"aera-demo-{index}")), company_id, day, "USD",
                                     memo, (SplitInput(DemoEngine.BANK, amount),
                                            SplitInput(DemoEngine.INCOME, "-" + amount)))
            post_and_record(service, path, command, actor="demo-loader")
    return Workspace(path=path, name=DEMO_NAME, demo=True, service=service)


# --- customers, vendors, invoices, bills and payments (records only; not posted to any ledger) ---

def _records_store(workspace):
    from aera.party_book import RecordError
    if workspace is None:
        raise RecordError("No company is open. Nothing was saved.")
    return CompanyStore(workspace.path)


def list_parties(workspace):
    from aera import party_book
    if workspace is None:
        return []
    return party_book.list_parties(CompanyStore(workspace.path))


def save_party(workspace, fields, party_id=None):
    from aera import party_book
    return party_book.save_party(_records_store(workspace), fields, party_id)


def list_documents(workspace, kind=None):
    from aera import party_book
    if workspace is None:
        return []
    return party_book.list_documents(CompanyStore(workspace.path), kind)


def create_document(workspace, kind, party_id, amount, posted_on, terms=None, due_on=None, lines=None,
                    tax_rate_id=None, purchase_tax_percent=None, purchase_tax_account_id=None,
                    purchase_tax_source=None):
    """Create one invoice or bill with optional terms, due date, line items, an invoice sales tax rate
    or a bill's typed purchase tax percent, account and source. Refusals raise RecordError."""
    from aera import party_book
    return party_book.create_document(_records_store(workspace), kind, party_id, amount, posted_on,
                                      terms=terms, due_on=due_on, lines=lines, tax_rate_id=tax_rate_id,
                                      purchase_tax_percent=purchase_tax_percent,
                                      purchase_tax_account_id=purchase_tax_account_id,
                                      purchase_tax_source=purchase_tax_source)


def record_payment(workspace, doc_id, amount, posted_on):
    from aera import party_book
    return party_book.record_payment(_records_store(workspace), doc_id, amount, posted_on)


def record_credit(workspace, doc_id, amount, posted_on=None):
    """Apply a credit memo to one invoice or bill. Refusals raise RecordError and save nothing."""
    from aera import party_book
    return party_book.record_credit(_records_store(workspace), doc_id, amount, posted_on)


def record_deposit(workspace, party_id, gross, merchant_fee, posted_on):
    from aera import party_book
    return party_book.record_deposit(_records_store(workspace), party_id, gross, merchant_fee, posted_on)


def party_history(workspace, party_id):
    from aera import party_book
    return party_book.party_history(_records_store(workspace), party_id)


POST_ACTOR = "aera-ui"


def _post_refusal_guard(workspace):
    from aera.party_book import RecordError
    if workspace is None:
        raise RecordError("No company is open. Nothing was posted.")
    if workspace.demo:
        raise RecordError("Demo companies do not post to a ledger. Nothing was posted.")


def post_document(workspace, doc_id):
    """Post an invoice or bill to GnuCash. Refusals raise RecordError with nothing posted."""
    from aera import arap_posting
    from aera.party_book import RecordError
    _post_refusal_guard(workspace)
    try:
        return arap_posting.post_document(workspace.service, workspace.path, doc_id, actor=POST_ACTOR)
    except arap_posting.ArapPostingError as error:
        raise RecordError(str(error)) from None


def post_payment(workspace, doc_id, payment_id):
    """Post one payment on a posted invoice or bill to GnuCash."""
    from aera import arap_posting
    from aera.party_book import RecordError
    _post_refusal_guard(workspace)
    try:
        return arap_posting.post_payment(workspace.service, workspace.path, doc_id, payment_id,
                                         actor=POST_ACTOR)
    except arap_posting.ArapPostingError as error:
        raise RecordError(str(error)) from None


def post_deposit(workspace, deposit_id):
    """Post one customer deposit (bank, fee and receivable journal) to GnuCash. Refusals raise RecordError."""
    from aera import arap_posting
    from aera.party_book import RecordError
    _post_refusal_guard(workspace)
    try:
        return arap_posting.post_deposit(workspace.service, workspace.path, deposit_id, actor=POST_ACTOR)
    except arap_posting.ArapPostingError as error:
        raise RecordError(str(error)) from None


DEMO_CORRECTION_REFUSAL = "[DEMO] Demo companies do not post corrections to a ledger. Nothing was changed."


def preview_deposit_correction(workspace, deposit_id):
    """What correcting this needs-review deposit would do. Refusals raise RecordError; nothing is saved."""
    from aera import deposit_correction
    from aera.party_book import RecordError
    if workspace is None:
        raise RecordError("No company is open. Nothing was changed.")
    if workspace.demo:
        raise RecordError(DEMO_CORRECTION_REFUSAL)
    try:
        return deposit_correction.preview(CompanyStore(workspace.path), deposit_id)
    except deposit_correction.CorrectionRefused as error:
        raise RecordError(str(error)) from None


def correct_deposit(workspace, deposit_id, command_id, reason):
    """Reverse a needs-review deposit and record it on the gross basis. Refusals raise RecordError."""
    from aera import arap_posting as ap
    from aera import deposit_correction
    from aera.party_book import RecordError
    if workspace is None:
        raise RecordError("No company is open. Nothing was changed.")
    if workspace.demo:
        raise RecordError(DEMO_CORRECTION_REFUSAL)
    try:
        return deposit_correction.correct_legacy_deposit(
            workspace.path, deposit_id, command_id, reason, True, service=workspace.service, actor=POST_ACTOR)
    except (deposit_correction.CorrectionRefused, ap.ArapPostingError) as error:
        raise RecordError(str(error)) from None


# --- budgets (saved in the company file's records; actuals come from saved postings) ---

BUDGET_ACTOR = "aera-ui"


def budget_book(workspace):
    """Saved budget versions of the open company. Empty when none are saved or no company is open."""
    from aera.budgets import BudgetBook
    from aera.company_records import load_state
    if workspace is None:
        return BudgetBook()
    return load_state(CompanyStore(workspace.path)).get("budgets", BudgetBook())


def save_budget_rows(workspace, name, rows, reason=""):
    """Save a budget as a new version. rows are (account, "YYYY-MM", amount text) triples; amounts are
    parsed as exact decimals here. A revision needs a reason. Raises BudgetError on any refusal."""
    from decimal import Decimal, InvalidOperation
    from aera.budgets import BudgetBook, BudgetError
    from aera.company_records import update_group
    if workspace is None:
        raise BudgetError("No company is open. Nothing was saved.")
    lines = {}
    for account, period, amount in rows:
        try:
            value = Decimal(amount.strip())
        except (InvalidOperation, AttributeError):
            raise BudgetError(f"amount {amount!r} for {account} {period} is not a number") from None
        if (account, period) in lines:
            raise BudgetError(f"{account} {period} is listed twice")
        lines[(account.strip(), period.strip())] = value

    def mutate(book):
        return book.save(name, lines, created_by=BUDGET_ACTOR, reason=reason)

    return update_group(CompanyStore(workspace.path), "budgets", BudgetBook, mutate)


def period_actuals(workspace):
    """Actual amounts per (account, "YYYY-MM") from saved postings, in ledger sign (debit positive)."""
    from decimal import Decimal
    from aera.dashboard import postings_to_splits
    from aera.postings import read_postings
    if workspace is None:
        return {}
    totals = {}
    for split in postings_to_splits(read_postings(CompanyStore(workspace.path))):
        key = (split.account, split.date[:7])
        totals[key] = totals.get(key, Decimal("0")) + split.amount
    return totals


def budget_variance(workspace, name, version=None):
    """(BudgetVersion, variance rows) for a saved budget; the latest version unless one is named."""
    from aera.budgets import variance_report
    book = budget_book(workspace)
    budget = book.latest(name) if version is None else book.get(name, version)
    return budget, variance_report(budget, period_actuals(workspace))


# --- backup and restore (aera.backup; restores always write a new file) ---

def backup_root(config_folder, folder=""):
    """Folder that holds the timestamped backups: the configured folder, or <config folder>/backups."""
    return Path(folder) if folder else Path(config_folder) / "backups"


def create_backup(workspace, root, keep=None):
    """Copy the open company file into a new verified backup folder under root. When keep is given,
    old verified backups are pruned to at most keep."""
    from aera.backup import backup_company
    if workspace is None:
        raise ValueError("No company is open. Nothing was backed up.")
    return backup_company(workspace.path, root, keep=keep)


def list_backups(root):
    """Backup folders under root, newest first. Each entry says whether it verifies; a folder that fails
    verification is listed as not verified with the reason, never hidden."""
    from aera.backup import BackupError, MANIFEST_NAME, verify_backup
    root = Path(root)
    if not root.is_dir():
        return []
    entries = []
    for folder in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
        if not (folder / MANIFEST_NAME).exists() and not any(folder.iterdir()):
            continue
        try:
            manifest = verify_backup(folder)
            entries.append({"folder": str(folder), "verified": True, "created_at": manifest["created_at"],
                            "file": manifest["file"], "generation": manifest["generation"], "error": ""})
        except (BackupError, OSError, ValueError) as error:
            entries.append({"folder": str(folder), "verified": False, "created_at": "", "file": "",
                            "generation": None, "error": str(error)})
    return entries


def restore_backup_to(folder, destination):
    """Restore a verified backup to destination. Never overwrites: an existing file is refused."""
    from aera.backup import restore_backup
    return restore_backup(folder, destination, confirm_overwrite=False)


# --- attachments (saved in the company file's records group "attachments") ---

def list_attachments(workspace):
    """Saved attachments per transaction, verified: {transaction_id: (metadata, ...)}."""
    from aera.attachment_store import list_attachments as _list
    if workspace is None:
        return {}
    return _list(CompanyStore(workspace.path))


def add_attachment(workspace, transaction_id, file_name, data, attachment_id=None):
    """Save one file inside the company file under a saved transaction. Returns its metadata."""
    from aera.attachment_store import add_attachment as _add
    from aera.attachments import AttachmentError
    if workspace is None:
        raise AttachmentError("No company is open. Nothing was saved.")
    return _add(CompanyStore(workspace.path), transaction_id,
                attachment_id or uuid4().hex, file_name, data)


def attachment_data(workspace, transaction_id, attachment_id):
    """Verified bytes of one saved attachment."""
    from aera.attachment_store import get_attachment
    from aera.attachments import AttachmentError
    if workspace is None:
        raise AttachmentError("No company is open.")
    return get_attachment(CompanyStore(workspace.path), transaction_id, attachment_id)


def remove_attachment(workspace, transaction_id, attachment_id):
    """Remove one saved attachment from the company file."""
    from aera.attachment_store import remove_attachment as _remove
    from aera.attachments import AttachmentError
    if workspace is None:
        raise AttachmentError("No company is open. Nothing was removed.")
    return _remove(CompanyStore(workspace.path), transaction_id, attachment_id)


# --- fixed assets and loans (saved in the company file's records groups "assets" and "loans") ---

def list_assets(workspace):
    """Saved fixed assets with their straight-line book schedules. Empty when none are saved."""
    from aera.asset_loan_store import list_assets as _list
    return [] if workspace is None else _list(CompanyStore(workspace.path))


def add_asset(workspace, fields):
    """Save one fixed asset. Refusals raise AssetStoreError and save nothing."""
    from aera.asset_loan_store import add_asset as _add
    from aera.asset_loan_store import AssetStoreError
    if workspace is None:
        raise AssetStoreError("No company is open. Nothing was saved.")
    return _add(CompanyStore(workspace.path), fields)


def remove_asset(workspace, asset_id):
    from aera.asset_loan_store import remove_asset as _remove
    from aera.asset_loan_store import AssetStoreError
    if workspace is None:
        raise AssetStoreError("No company is open. Nothing was removed.")
    return _remove(CompanyStore(workspace.path), asset_id)


def list_loans(workspace):
    """Saved loans with their monthly amortization schedule. Empty when none are saved."""
    from aera.asset_loan_store import list_loans as _list
    return [] if workspace is None else _list(CompanyStore(workspace.path))


def add_loan(workspace, fields):
    """Save one loan. Refusals raise AssetStoreError and save nothing."""
    from aera.asset_loan_store import add_loan as _add
    from aera.asset_loan_store import AssetStoreError
    if workspace is None:
        raise AssetStoreError("No company is open. Nothing was saved.")
    return _add(CompanyStore(workspace.path), fields)


def remove_loan(workspace, loan_id):
    from aera.asset_loan_store import remove_loan as _remove
    from aera.asset_loan_store import AssetStoreError
    if workspace is None:
        raise AssetStoreError("No company is open. Nothing was removed.")
    return _remove(CompanyStore(workspace.path), loan_id)


# --- taxes (estimate only; aera.tax_estimate over the draft table in aera.tax_rules) ---

def tax_estimate(year, wages_text):
    """Employer payroll tax estimate for a year from comma-separated wages per employee. Raises
    TaxEstimateError for bad input or a year with no draft table; nothing is saved."""
    from decimal import Decimal, InvalidOperation
    from aera.tax_estimate import TaxEstimateError, estimate_employer_payroll_taxes
    wages = []
    for part in wages_text.split(","):
        if not part.strip():
            continue
        try:
            wages.append(Decimal(part.strip()))
        except InvalidOperation:
            raise TaxEstimateError(f"wage {part.strip()!r} is not a number") from None
    return estimate_employer_payroll_taxes(year, wages)


def read_postings_for(workspace):
    """Saved postings of the open company, oldest first. Empty when no company is open."""
    from aera.postings import read_postings
    if workspace is None:
        return []
    return read_postings(CompanyStore(workspace.path))


# --- payroll account set-up (create missing, or map existing) ---------------------------------------

def _payroll_chart_accounts(workspace):
    """(account id, name, type) for the open real company's saved chart; demo uses its [DEMO] entries."""
    from aera.chart_records import read_chart
    chart = read_chart(CompanyStore(workspace.path))
    if chart is None:
        return []
    return [(a["account_id"], a["name"], a["account_type"]) for a in chart["accounts"]]


def payroll_role_rows(workspace):
    """One row per payroll role: key, label, allowed types, the mapped account and its status."""
    from aera.payroll_accounts import PAYROLL_ROLES, read_mapping
    if workspace is None:
        return []
    mapping = read_mapping(CompanyStore(workspace.path))["roles"]
    names = {a: (n, t) for a, n, t in _payroll_chart_accounts(workspace)}
    rows = []
    for role in PAYROLL_ROLES:
        entry = mapping.get(role.key)
        account_id, name, status = "", "", "unset"
        if entry is not None:
            account_id = entry["account_id"]
            if entry.get("demo"):
                name, status = entry["name"], "mapped [DEMO]"
            elif account_id in names and names[account_id][1] in role.allowed_types:
                name, status = names[account_id][0], "mapped"
            else:
                status = "mapped account missing or wrong type"
        rows.append({"key": role.key, "label": role.label, "types": role.allowed_types,
                     "account_id": account_id, "account_name": name, "status": status})
    return rows


def payroll_account_choices(workspace, key):
    """Existing accounts of a role's allowed types: (account id, name) pairs."""
    from aera.payroll_accounts import role_by_key
    if workspace is None:
        return []
    allowed = role_by_key(key).allowed_types
    return [(i, n) for i, n, t in _payroll_chart_accounts(workspace) if t in allowed]


def create_payroll_accounts(workspace, actor=None):
    """Create the payroll role accounts that are not mapped yet. Native on a real company (needs the
    engine); controlled [DEMO] records on the demo. Returns the (role, account id) pairs created."""
    from aera.payroll_accounts import PayrollAccountError, create_missing_accounts
    if workspace is None:
        raise PayrollAccountError("no company is open")
    if workspace.demo:
        return create_missing_accounts(None, workspace.path, actor=ACCOUNT_ACTOR, demo=True)
    if workspace.service is None:
        raise PayrollAccountError("no native engine is configured (set AERA_GNUCASH_PYTHON or add a "
                                  "bundled gnucash-runtime folder); no accounts were created")
    return create_missing_accounts(workspace.service, workspace.path, actor=ACCOUNT_ACTOR)


def set_payroll_account(workspace, key, account_id, reason=""):
    """Map a payroll role to an existing account. Refused for the demo; a changed mapping needs a reason."""
    from aera.payroll_accounts import PayrollAccountError, set_role
    if workspace is None:
        raise PayrollAccountError("no company is open")
    if workspace.demo:
        raise PayrollAccountError("demo payroll accounts cannot be remapped; set them up on a real company")
    set_role(CompanyStore(workspace.path), key, account_id, actor=ACCOUNT_ACTOR, reason=reason)


def clear_payroll_account(workspace, key, reason=""):
    """Unset a payroll role's mapping. Needs a reason; future postings of that role are then refused."""
    from aera.payroll_accounts import PayrollAccountError, clear_role
    if workspace is None or workspace.demo:
        raise PayrollAccountError("payroll accounts can only be unset on a real company")
    clear_role(CompanyStore(workspace.path), key, actor=ACCOUNT_ACTOR, reason=reason)

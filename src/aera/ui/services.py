"""Service layer for the desktop shell: company create/open/switch and demo loading.

Widgets call these functions only. Posting and reading go through CompanyService and CompanyStore.
"""
import os
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore

DEMO_NAME = "DEMO Synthetic Company"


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
    """The native engine is used only when explicitly configured through AERA_GNUCASH_PYTHON."""
    python = os.environ.get("AERA_GNUCASH_PYTHON", "")
    if not python:
        return None
    from aera.engine import GnuCashEngine
    return GnuCashEngine(Path(python), Path(stage_root))


def read_dashboard(workspace, as_of=None):
    """Dashboard summary from the saved postings. None when no company is open.

    as_of defaults to the latest saved posting date, so figures are not taken over an empty period.
    Raises ValueError when a company has postings whose accounts have no known type."""
    if workspace is None:
        return None
    from aera.dashboard import dashboard_summary
    from aera.postings import read_postings
    from aera.ui.demo import DEMO_ACCOUNT_TYPES
    postings = read_postings(CompanyStore(workspace.path))
    if not postings:
        return dashboard_summary([], {}, as_of or "")
    if as_of is None:
        as_of = max(p["posted_on"] for p in postings)
    types = DEMO_ACCOUNT_TYPES if workspace.demo else {}
    return dashboard_summary(postings, types, as_of)


def read_accounts(workspace):
    """Account types, names and saved postings for the chart of accounts. Demo types only for demo files;
    a real company has no account list in the UI yet, so it is empty and reported as such."""
    if workspace is None:
        return {"types": {}, "names": {}, "postings": []}
    from aera.postings import read_postings
    from aera.ui.demo import DEMO_ACCOUNT_NAMES, DEMO_ACCOUNT_TYPES
    postings = read_postings(CompanyStore(workspace.path))
    if workspace.demo:
        return {"types": DEMO_ACCOUNT_TYPES, "names": DEMO_ACCOUNT_NAMES, "postings": postings}
    return {"types": {}, "names": {}, "postings": postings}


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

    runs, runs_note = _read_or_none(unapproved_runs)
    overdue, overdue_note = _read_or_none(overdue_receivables)
    return [
        {"label": "Unapproved pay runs", "value": runs, "note": runs_note or "Pay runs still in draft."},
        {"label": "Unmatched bank lines", "value": None,
         "note": "Bank feed lines are not saved in the company file, so they cannot be counted yet."},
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


def change_account(workspace, action):
    """Create or edit an account. The native engine has no account operation (it supports create,
    inspect and post only), so every request is refused and nothing is written."""
    from aera.account_view import AccountChangeRefused, refuse_account_change
    if workspace is None:
        raise AccountChangeRefused(f"Account {action} is not available: no company is open.")
    refuse_account_change(action)


def report_accounts(workspace):
    """(account id, display name) pairs from saved postings, for the General Ledger account picker."""
    if workspace is None:
        return []
    from aera.postings import read_postings
    from aera.ui.demo import DEMO_ACCOUNT_NAMES
    names = DEMO_ACCOUNT_NAMES if workspace.demo else {}
    accounts = sorted({account for p in read_postings(CompanyStore(workspace.path)) for account, _ in p["splits"]})
    return [(a, names.get(a) or a) for a in accounts]


def run_report(workspace, kind, start, end, account=None):
    """One report over the saved postings. Demo types come only from the labelled demo file."""
    from aera.postings import read_postings
    from aera.ui import report_view
    from aera.ui.demo import DEMO_ACCOUNT_NAMES, DEMO_ACCOUNT_TYPES
    if workspace is None:
        return report_view.ReportResult(kind, kind, (), "unavailable", "No company is open.")
    postings = read_postings(CompanyStore(workspace.path))
    types = DEMO_ACCOUNT_TYPES if workspace.demo else {}
    names = DEMO_ACCOUNT_NAMES if workspace.demo else {}
    cash = [a for a, t in types.items() if t == "ASSET"]
    return report_view.build_report(kind, postings, start=start, end=end, types=types, names=names,
                                    demo=workspace.demo, account=account, cash_accounts=cash)


def create_company(path, name, engine):
    if engine is None:
        raise EngineUnavailable("No native GnuCash engine is configured. Set AERA_GNUCASH_PYTHON.")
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


def create_document(workspace, kind, party_id, amount, posted_on):
    from aera import party_book
    return party_book.create_document(_records_store(workspace), kind, party_id, amount, posted_on)


def record_payment(workspace, doc_id, amount, posted_on):
    from aera import party_book
    return party_book.record_payment(_records_store(workspace), doc_id, amount, posted_on)


def record_deposit(workspace, party_id, gross, merchant_fee, posted_on):
    from aera import party_book
    return party_book.record_deposit(_records_store(workspace), party_id, gross, merchant_fee, posted_on)


def party_history(workspace, party_id):
    from aera import party_book
    return party_book.party_history(_records_store(workspace), party_id)

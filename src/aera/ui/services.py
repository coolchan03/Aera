"""Service layer for the desktop shell: company create/open/switch and demo loading.

Widgets call these functions only. Posting and reading go through CompanyService and CompanyStore.
"""
from aera import amounts
import dataclasses
import os
import sqlite3
from datetime import date
from uuid import uuid4
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera import security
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


def rename_company(workspace, name):
    """Rename the open company and return the updated workspace."""
    from dataclasses import replace
    _permit(workspace, "records")
    CompanyStore(workspace.path).rename(name, actor="desktop")
    return replace(workspace, name=str(name).strip())


def require(workspace, action):
    """For screens: refuse when the signed-in desktop user's role may not do this."""
    _permit(workspace, action)


def _permit(workspace, action):
    """Refuse when the signed-in desktop user's role may not do this."""
    if workspace is not None:
        security.permit(workspace.path, action)


def engine_from_environment(stage_root):
    """The native engine configured through AERA_GNUCASH_PYTHON, or the engine bundled next to the
    frozen app. A source checkout with no explicit configuration has no engine."""
    from aera.engine import GnuCashEngine, bundled_engine
    python = os.environ.get("AERA_GNUCASH_PYTHON", "")
    if python:
        return GnuCashEngine(Path(python), Path(stage_root))
    root = bundled_engine()
    if root is None:
        return None
    libraries = root / "bin"
    sites = sorted((root / "lib").glob("python*/site-packages")) or sorted((root / "lib").glob("python*/site-packages/gnucash"))
    module_paths = [str(p.parent if p.name == "gnucash" else p) for p in sites]
    return GnuCashEngine(libraries / "python.exe", Path(stage_root),
                         module_paths=module_paths, dll_paths=[str(libraries)], build_dir=root)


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


def parse_other_states(text):
    """"GA 30; NY 20 exemptions=1" -> (("GA", "30", None), ("NY", "20", {"exemptions": 1})). The answers use the
    names aera.state_withholding takes for that state."""
    entries = []
    for part in str(text or "").replace("\n", ";").split(";"):
        words = part.replace(",", " ").split()
        if not words:
            continue
        if len(words) < 2 or len(words[0]) != 2 or not words[0].isalpha():
            raise p_error(f"Write each other state as its code and percent, such as GA 30; got {part.strip()!r}")
        answers = {}
        for word in words[2:]:
            key, sign, value = word.partition("=")
            if not sign or not key or not value:
                raise p_error(f"State answers are written as name=value, such as exemptions=1; got {word!r}")
            answers[key] = int(value) if value.isdigit() else value
        entries.append((words[0].upper(), words[1].rstrip("%"), answers or None))
    return tuple(entries)


def p_error(message):
    from aera import payroll_v1
    return payroll_v1.PayrollV1Error(message)


def _hsa_months(row):
    """Months with HSA coverage from a worksheet row: empty means 12; anything but a whole number is refused."""
    from aera.payroll_v1 import PayrollV1Error
    text = str(row.get("hsa_months", "")).strip()
    if not text:
        return 12
    if not text.isdigit():
        raise PayrollV1Error(f"months with HSA coverage must be a whole number from 1 to 12, not {text!r}")
    return int(text)


def _straight_time_hours(pay_periods):
    """Hours in one pay period at 40 a week. Overtime is by the workweek, so for longer periods the hours over 40
    in a week go in "Extra overtime hours"; only hours beyond the whole period's standard are split off here."""
    from decimal import Decimal
    if pay_periods <= 0:
        return Decimal("40")
    return (Decimal(40 * 52) / pay_periods).quantize(Decimal("0.01"))


def create_pay_run(workspace, run_id, pay_date, preparer, rows, save=True):
    """Figure and save a draft pay run from text rows; save=False only figures it. Refusals raise PayrollV1Error
    and nothing is saved."""
    from datetime import date
    from decimal import Decimal, InvalidOperation
    from aera.payroll_run_store import load_pay_runs, save_pay_run
    from aera import payroll_v1 as p
    _permit(workspace, "payroll")
    if workspace is None:
        raise p.PayrollV1Error("no company is open")
    store = CompanyStore(workspace.path)
    run_id = run_id.strip()
    if not run_id or any(r.run_id == run_id for r in load_pay_runs(store)):
        raise p.PayrollV1Error("give the run an ID that is not already used")
    try:
        paid_on = date.fromisoformat(pay_date.strip())
    except ValueError:
        raise p.PayrollV1Error("the pay date must be YYYY-MM-DD") from None
    if paid_on.year not in (2026, 2027):
        raise p.PayrollV1Error("only 2026 and 2027 pay dates can be figured")

    def number(row, key, default="0"):
        try:
            value = Decimal(row.get(key, "").strip() or default)
        except InvalidOperation:
            raise p.PayrollV1Error(f"{row.get('name') or 'employee'}: {key} is not a number") from None
        if not value.is_finite() or value < 0:
            raise p.PayrollV1Error(f"{row.get('name') or 'employee'}: {key} cannot be negative")
        return value

    deferred = {}
    from aera.ui.worksheet_logic import runs_with_openings
    for old in runs_with_openings(workspace):
        if old.status == "approved" and old.year == paid_on.year and old.pay_date < paid_on:
            for result in old.results:
                before = max(deferred.get(result.employee_id, Decimal("0")), result.prior_deferrals or Decimal("0"))
                deferred[result.employee_id] = before + result.retirement + result.roth
    from aera.ui.worksheet_logic import rate_on

    def assigned(row, column, state, tax):
        if row.get(column, "").strip():
            return number(row, column)
        if row.get("suta_status", "").strip():
            return None
        try:
            return rate_on(workspace, state, tax, paid_on)
        except ValueError as error:
            raise p.PayrollV1Error(f"saved employer rates: {error}") from None

    employees = []
    for row in rows:
        if not row.get("employee_id", "").strip() or not row.get("name", "").strip():
            raise p.PayrollV1Error("every employee needs an ID and a name")
        state = row.get("state", "").strip().upper()
        allowances = None
        if state == "IL" and (row.get("il_line1", "").strip() or row.get("il_line2", "").strip()):
            allowances = {"line1": int(number(row, "il_line1")), "line2": int(number(row, "il_line2"))}
        elif state == "MI" and row.get("state_exemptions", "").strip():
            allowances = {"exemptions": int(number(row, "state_exemptions"))}
        elif state == "LA" and row.get("la_block", "").strip():
            allowances = {"block_a": int(number(row, "la_block"))}
        elif state == "GA" and row.get("state_exemptions", "").strip():
            allowances = {"dependents": int(number(row, "state_exemptions"))}
        elif state == "AZ" and row.get("az_percent", "").strip():
            allowances = {"percent": row["az_percent"].strip()}
        if state == "AL" and row.get("al_exemption", "").strip():
            allowances = {"exemption": row["al_exemption"].strip(),
                          "dependents": int(number(row, "state_exemptions")) if row.get("state_exemptions", "").strip() else 0}
        elif state == "CO" and row.get("co_allowance", "").strip():
            allowances = {"allowance": str(number(row, "co_allowance"))}
        elif state == "MO" and row.get("mo_status", "").strip():
            allowances = {"status": row["mo_status"].strip()}
        def counts(**fields):
            return {key: int(number(row, column)) for key, column in fields.items() if row.get(column, "").strip()}

        if state == "KS":
            allowances = counts(personal="ks_personal", dependents="state_exemptions") or None
        elif state in ("NE", "OK"):
            allowances = counts(allowances="state_allow") or None
        elif state == "CT" and row.get("state_code", "").strip():
            allowances = {"code": row["state_code"].strip()}
        elif state == "NJ":
            allowances = counts(exemptions="state_exemptions") or {}
            if row.get("state_code", "").strip():
                allowances["rate"] = row["state_code"].strip()
        elif state == "MT":
            allowances = counts(both_work="second_income") or None
        elif state == "HI":
            allowances = counts(allowances="state_allow") or None
        elif state == "MD":
            allowances = counts(exemptions="state_exemptions") or {}
            if row.get("county_rate", "").strip():
                allowances["local_rate"] = row["county_rate"].strip()
        elif state == "IN":
            allowances = counts(exemptions="state_exemptions", dependents="in_dependents",
                                first_time_dependents="in_first_time", adopted="in_adopted")
            if row.get("county_rate", "").strip():
                allowances["local_rate"] = row["county_rate"].strip()
        elif state == "MA":
            allowances = counts(exemptions="state_exemptions", blind="va_age_blind") or None
        elif state == "ME":
            allowances = counts(allowances="state_allow") or None
        elif state == "MS":
            allowances = counts(exemption_amount="state_amount", both_work="second_income") or None
        elif state == "IA":
            allowances = counts(allowance_amount="state_amount") or {}
            if row.get("second_income", "").strip() == "0":
                allowances["spouse_no_income"] = 1
        elif state in ("OH", "WV"):
            allowances = counts(exemptions="state_exemptions", one_earner="one_earner") or None
        elif state in ("VA", "WI", "AR", "NY", "RI"):
            allowances = counts(exemptions="state_exemptions", age_blind="va_age_blind") or None
        elif state in ("CA", "DC", "MN", "NC", "SC", "VT", "OR"):
            allowances = counts(allowances="state_allow", estimated="ca_estimated") or None
        elif state == "ID" and row.get("id_child", "").strip():
            allowances = {"child_allowance": str(number(row, "id_child"))}
        if row.get("use_2026_state_rules", "").strip().lower() == "yes":
            allowances = dict(allowances or {}, use_2026_rules=1)
        if row.get("state_extra", "").strip():
            allowances = dict(allowances or {}, additional=str(number(row, "state_extra")))
        salaried = bool(row.get("salary", "").strip())
        prior = number(row, "prior_wages")
        employees.append(p.EmployeeInput(
            row["employee_id"].strip(), row["name"].strip(), state,
            row.get("filing_status", "").strip().lower(), int(number(row, "pay_periods")),
            None if salaried else number(row, "regular_hours"), number(row, "overtime_hours"),
            None if salaried else number(row, "hourly_rate"),
            number(row, "salary") if salaried else None, _straight_time_hours(number(row, "pay_periods")), Decimal("1.5"),
            p.W4Inputs(row.get("step2", "").strip().lower() == "yes", number(row, "step3"),
                       number(row, "step4a"), number(row, "step4b"), number(row, "step4c")),
            prior_ss=prior, prior_medicare=prior, prior_futa=prior, state_allowances=allowances,
            pretax=(("pre-tax", number(row, "pretax")),) if row.get("pretax", "").strip() else (),
            posttax=(("post-tax", number(row, "posttax")),) if row.get("posttax", "").strip() else (),
            retirement=number(row, "retirement"), employer_match=number(row, "employer_match"),
            retirement_plan=(row.get("retirement_plan", "").strip().lower().replace("(", "").replace(")", "")
                             or "401k"), hsa=number(row, "hsa"), roth=number(row, "roth"),
            employer_hsa=number(row, "employer_hsa"),
            hsa_coverage={"self-only": "self", "self only": "self"}.get(
                row.get("hsa_coverage", "").strip().lower(), row.get("hsa_coverage", "").strip().lower()),
            hsa_catch_up=row.get("hsa_55_or_older", "").strip().lower() == "yes", prior_hsa=number(row, "prior_hsa"),
            hsa_months=_hsa_months(row), hsa_outside=number(row, "hsa_outside"),
            suta_rate=assigned(row, "suta_rate", state, "unemployment"), prior_suta=prior,
            suta_wage_base=number(row, "suta_wage_base") if row.get("suta_wage_base", "").strip() else None,
            training_rate=assigned(row, "training_rate", state, "training"),
            employer_size=int(number(row, "employer_size")) if row.get("employer_size", "").strip() else None,
            program_exempt=tuple(c for c in row.get("program_exempt", "").upper().replace(",", " ").split()),
            mn_small_rate=row.get("mn_small_rate", "").strip().lower() == "yes",
            prior_deferrals=max(number(row, "prior_deferrals"),
                                deferred.get(row["employee_id"].strip(), Decimal("0"))),
            deferral_catch_up=row.get("catch_up", "").strip(), suta_status=row.get("suta_status", "").strip(),
            bonus=number(row, "bonus"), period_start=row.get("period_start", "").strip(),
            period_end=row.get("period_end", "").strip(), local_name=row.get("local_name", "").strip(),
            local_rate=number(row, "local_rate") if row.get("local_rate", "").strip() else None,
            local_exemption=number(row, "local_exemption"), tips_paid=number(row, "tips_paid"),
            tips_kept=number(row, "tips_kept"), tip_code=row.get("tip_code", "").strip(),
            other_states=parse_other_states(row.get("state_split", ""))))
    if any(e.pay_periods <= 0 for e in employees):
        raise p.PayrollV1Error("pay periods a year must be more than zero")
    run = p.run_payroll(run_id, paid_on, employees, preparer, paid_on.year, p.StateRules())
    if save:
        save_pay_run(store, run)
    return run


def approve_pay_run(workspace, run_id, approver):
    """Approve a saved draft pay run. Raises PayrollV1Error for a refusal; nothing changes then."""
    _permit(workspace, "payroll")
    from aera.payroll_posting import approve_saved_pay_run
    from aera.payroll_v1 import PayrollV1Error
    if workspace is None:
        raise PayrollV1Error("no company is open")
    return approve_saved_pay_run(CompanyStore(workspace.path), run_id, approver)


def void_pay_run(workspace, run_id, reason, void_on, actor):
    """Void a saved pay run; a posted one gets a reversing entry. Raises PayrollV1Error for a refusal."""
    _permit(workspace, "payroll")
    from aera.payroll_posting import void_saved_pay_run
    from aera.payroll_v1 import PayrollV1Error
    if workspace is None:
        raise PayrollV1Error("no company is open")
    return void_saved_pay_run(workspace.service, workspace.path, run_id, reason=reason, void_on=void_on,
                              actor=actor)


def post_pay_run_to_ledger(workspace, run_id, actor, accounts=None):
    """Post an approved saved pay run through the company's posting boundary. Returns the run with its
    journal status: "posted native" with a transaction id, or "pending native" when no native runtime
    is available. Refusals and native failures raise and leave the saved run unchanged."""
    _permit(workspace, "payroll")
    _permit(workspace, "post")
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


def read_home(workspace, as_of):
    """Home screen figures: bank lines to review (None before any import), balances and reminders.
    Balances are shown the way people read them: money owed on a card or loan is positive."""
    from aera import bank_review, list_status
    store = CompanyStore(workspace.path)
    book = bank_review.read_book(store)
    data = read_accounts(workspace)
    totals = {}
    for posting in data["postings"]:
        for account, value in posting["splits"]:
            totals[account] = totals.get(account, Decimal("0")) + Decimal(value)
    order = ("BANK", "CASH", "CREDIT", "RECEIVABLE", "PAYABLE", "ASSET", "LIABILITY")
    closed = list_status.inactive(store, "accounts")
    owed = ("CREDIT", "PAYABLE", "LIABILITY")
    balances = [{"id": a, "name": data["names"].get(a, a), "type": kind,
                 "balance": -totals.get(a, Decimal("0")) if kind in owed else totals.get(a, Decimal("0"))}
                for a, kind in data["types"].items()
                if kind in order and a not in closed and (kind in order[:3] or totals.get(a))]
    placeholders = {a["account_id"] for a in (data.get("chart") or {}).get("accounts", ()) if a["placeholder"]}
    balances = sorted((b for b in balances if b["id"] not in placeholders),
                      key=lambda b: (order.index(b["type"]), b["name"].lower()))
    reminders = [f"{task['label']}: " + (f"{task['value']:,.2f}" if isinstance(task["value"], Decimal)
                                         else str(task["value"])) for task in read_tasks(workspace, as_of)
                 if task["value"] and task["label"] != "Unmatched bank lines"]
    waiting = None if book is None else sum(line.status in ("unmatched", "categorised") for line in book.lines)
    def total_of(*kinds):
        return sum((b["balance"] for b in balances if b["type"] in kinds), Decimal("0"))

    overdue = next((t["value"] for t in read_tasks(workspace, as_of)
                    if t["label"].startswith("Receivables over")), None)
    snapshot = {"cash": total_of("BANK", "CASH"), "receivable": total_of("RECEIVABLE"),
                "overdue": overdue or Decimal("0"), "payable": total_of("PAYABLE")}
    return {"to_review": waiting, "balances": balances, "reminders": reminders, "snapshot": snapshot}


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
    _permit(workspace, "accounts")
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
    raise AccountChangeRefused(f"Account {action} is not available.")


def delete_account(workspace, account_id, *, command_id=None):
    """Delete one account with no children and no postings through the native engine. Refused (nothing
    written) when no company is open, for the demo company, or when no native engine is configured."""
    from aera.account_view import check_account_change
    _permit(workspace, "accounts")
    check_account_change(workspace, "delete")
    if command_id is None:
        command_id = str(uuid4())
    path = workspace.path
    expected = CompanyStore(path).read().generation
    return workspace.service.delete_account(
        path, command_id=command_id, account_id=account_id, expected_generation=expected,
        actor=ACCOUNT_ACTOR, approved=True)


def merge_accounts(workspace, source_id, target_id):
    """Merge one account into another. No renaming is needed, and a bank feed follows the account."""
    from aera.account_view import check_account_change
    _permit(workspace, "accounts")
    check_account_change(workspace, "merge")
    return workspace.service.merge_accounts(
        workspace.path, command_id=str(uuid4()), source_id=source_id, target_id=target_id,
        expected_generation=CompanyStore(workspace.path).read().generation, actor=ACCOUNT_ACTOR, approved=True)


def account_closing(workspace, account_id):
    """The last transaction date and balance of an account, and whether a balance would be left behind."""
    data = read_accounts(workspace)
    if account_id not in data["types"]:
        raise ValueError("That account is not in this company.")
    lines = [(p["posted_on"], Decimal(value)) for p in data["postings"] for account, value in p["splits"]
             if account == account_id]
    balance = sum((value for _day, value in lines), Decimal("0"))
    return {"last": max((day for day, _value in lines), default=""), "balance": balance,
            "needs_closing": balance != 0 and data["types"][account_id] not in ("INCOME", "EXPENSE")}


def set_account_active(workspace, account_id, active, *, close_to=None):
    """Make an account inactive as of its last transaction, or active again. With close_to, a remaining balance
    moves there on that same last date; without it the balance stays on the balance sheet."""
    from aera import list_status
    from aera.ui import entry_service
    require(workspace, "accounts")
    found = account_closing(workspace, account_id)
    store = _records_store(workspace)
    if active:
        return list_status.set_active(store, "accounts", account_id)
    chart = read_accounts(workspace).get("chart") or {}
    if any(a["parent_id"] == account_id for a in chart.get("accounts", ())):
        raise ValueError("The account has accounts under it. Move or close those first.")
    if close_to and found["needs_closing"]:
        amount = abs(found["balance"])
        into, out_of = (amount, None) if found["balance"] < 0 else (None, amount)
        name = entry_service.account_names(workspace)[account_id]
        entry_service.post_command(workspace, entry_service.new_register_command(
            workspace, account_id, close_to, found["last"], f"Close account: {name}", into, out_of))
    list_status.set_inactive(store, "accounts", account_id, found["last"])


def set_party_active(workspace, party_id, active):
    _permit(workspace, "records")
    from aera import list_status
    if party_id not in {p["id"] for p in list_parties(workspace)}:
        raise ValueError("That customer or vendor is not in this company.")
    store = _records_store(workspace)
    if active:
        list_status.set_active(store, "parties", party_id)
    else:
        list_status.set_inactive(store, "parties", party_id)


def merge_parties(workspace, source, target):
    from aera import party_book
    require(workspace, "records")
    party_book.merge_parties(_records_store(workspace), source, target)


def import_sign_advice(workspace, data, filename, bank_account_id, *, fmt=None, mapping=None):
    """Whether this file looks reversed for the account, and any choice remembered for it. No write."""
    from aera import bank_file_import, list_status
    from aera.imports import ColumnMapping
    store = CompanyStore(workspace.path)
    fmt = fmt or bank_file_import.resolve_format(data, filename)
    if isinstance(mapping, dict) and fmt != "pdf":  # a PDF's mapping is {"year": ...}
        mapping = ColumnMapping.from_dict(mapping)
    if fmt == "csv" and mapping is None:
        mapping = bank_file_import.saved_mapping(store, bank_account_id)
    lines = bank_file_import.parse_file(data, fmt, mapping)
    return {"reversed": bank_file_import.looks_reversed(lines, company_types(workspace)[0].get(bank_account_id)),
            "remembered": list_status.reversed_import(store, bank_account_id)}


def reverse_bank_signs(workspace):
    from aera import bank_review
    _permit(workspace, "records")
    return bank_review.reverse_signs(_records_store(workspace))


def import_parties(workspace, text):
    """Customers, vendors, items or unpaid invoices and bills from CSV or QuickBooks IIF text.
    Returns (added, already there)."""
    _permit(workspace, "records")
    from aera.ui import sales
    if sales.is_open_list(text):
        return sales.import_open(workspace, text)
    from aera import list_import
    from aera.ui import entry_service
    income = [name for _id, name, kind in entry_service.accounts(workspace) if str(kind).upper() == "INCOME"]
    return list_import.import_lists(_records_store(workspace), text, income)


def set_logo(workspace, data):
    """Keep (or with no data, remove) the picture printed on invoices and statements."""
    import base64
    from aera.company_records import update_group
    _permit(workspace, "accounts")
    if data and not (data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff"):
        raise ValueError("Choose a PNG or JPEG picture.")
    if len(data) > 500_000:
        raise ValueError("The logo must be under 500 KB.")
    if data:
        import io
        from PIL import Image
        try:
            with Image.open(io.BytesIO(data)) as picture:
                picture.load()
        except Exception:  # Pillow raises several kinds for a damaged file
            raise ValueError("That picture cannot be read.") from None
    saved = {"data": base64.b64encode(data).decode("ascii")} if data else {}
    update_group(_records_store(workspace), "logo", dict, lambda _current: (saved, saved))


def logo_bytes(workspace):
    import base64
    from aera.company_records import load_state
    saved = load_state(CompanyStore(workspace.path)).get("logo") or {}
    return base64.b64decode(saved.get("data") or "")


def import_chart(workspace, rows, *, command_id=None):
    """Import validated chart rows as new native accounts. Refused (nothing written) when no company is
    open, for the demo company, or when no native engine is configured."""
    from aera.account_view import check_account_change
    _permit(workspace, "accounts")
    check_account_change(workspace, "import")
    if command_id is None:
        command_id = str(uuid4())
    path = workspace.path
    expected = CompanyStore(path).read().generation
    return workspace.service.import_chart(
        path, command_id=command_id, rows=rows, expected_generation=expected,
        actor=ACCOUNT_ACTOR, approved=True)


CUSTOMER_CHOICE = "cust:"  # marks a customer in the report account picker
DOCUMENT_CHOICE = "doc:"  # marks an invoice or bill there


def _document_choices(workspace):
    from aera.company_records import load_state
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    names = {p["id"]: p["name"] for p in list_parties(workspace)}
    return [(f"{DOCUMENT_CHOICE}{d['id']}",
             f"{'Invoice' if d['kind'] == 'AR' else 'Bill'} {d['id']} ({names.get(d['party'], d['party'])})")
            for d in (book.to_dict()["documents"] if book else [])]


ORDER_CHOICE = "order:"


def _saved_orders(workspace):
    from aera.company_records import load_state
    return load_state(CompanyStore(workspace.path)).get("orders") or {}


def printed_order(workspace, choice):
    """One saved estimate or purchase order, from the report account picker."""
    from decimal import InvalidOperation
    from aera import book_reports
    from aera.ui import report_view, sales
    number = str(choice or "").removeprefix(ORDER_CHOICE)
    saved = _saved_orders(workspace)
    order = next((r for r in saved.get("orders", []) if str(r[0]).strip() == number), None)
    if not str(choice or "").startswith(ORDER_CHOICE) or order is None:
        return report_view.ReportResult("printed_order", "Printed estimate or purchase order", (), "unavailable",
                                        "Choose an estimate or purchase order from the account list. Save it first.")
    wanted = "customer" if order[1] == "estimate" else "vendor"
    contact = next((p for p in list_parties(workspace) if p["kind"] == wanted
                    and p["name"].lower() == str(order[2]).strip().lower()), {})
    business, letterhead = sales.business_info(workspace)
    lines = [r for r in saved.get("lines", []) if str(r[0]).strip() == number]
    try:
        rows, amounts = book_reports.printed_order(order, lines, letterhead, contact)
    except (InvalidOperation, ValueError):
        return report_view.ReportResult("printed_order", "Printed estimate or purchase order", (), "unavailable",
                                        f"{number} has a quantity, price or total that is not a number.")
    demo = " [DEMO]" if workspace.demo else ""
    return report_view.ReportResult("printed_order", f"{business}: {rows[3][0]}{demo}", tuple(map(tuple, rows)),
                                    amount_columns=amounts, logo=logo_bytes(workspace))


def inventory_valuation(workspace, end):
    """What is on hand at the end date and what it cost, by the company's costing method."""
    from datetime import date
    from decimal import Decimal
    from aera import inventory, inventory_posting
    from aera.ui import report_view
    title = f"Inventory Valuation as of {end}" + (" [DEMO]" if workspace.demo else "")
    store = CompanyStore(workspace.path)

    def nothing(state, reason):
        return report_view.ReportResult("inventory_valuation", title, (), state, reason)

    try:
        items, movements = inventory_posting.active_records(store)
        if not items:
            return nothing("no data", "No inventory items are saved.")
        flow = inventory.cost_flow(items, movements, inventory_posting.read_method(store),
                                   end=date.fromisoformat(end))
    except ValueError as error:
        return nothing("unavailable", str(error))
    rows = [("Item", "Name", "Unit", "On hand", "Average cost", "Value")]
    total = Decimal("0")
    for item in flow.items:
        shown = item.as_dict()["ending"]
        quantity, value = Decimal(shown["quantity"]), Decimal(shown["value"].replace(",", ""))
        total += value
        rows.append((item.item_id, item.name, item.unit, shown["quantity"],
                     f"{value / quantity:.2f}" if quantity else "", f"{value:.2f}"))
    rows.append(("Total", "", "", "", "", f"{total:.2f}"))
    return report_view.ReportResult("inventory_valuation", title, tuple(rows))


def printed_invoice(workspace, choice):
    """One invoice or bill to print, from the report account picker."""
    from decimal import Decimal
    from aera import book_reports
    from aera.company_records import load_state
    from aera.ui import report_view
    identity = str(choice or "").removeprefix(DOCUMENT_CHOICE)
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    document = next((d for d in (book.to_dict()["documents"] if book else []) if d["id"] == identity), None)
    if not str(choice or "").startswith(DOCUMENT_CHOICE) or document is None:
        return report_view.ReportResult("printed_invoice", "Printed invoice", (), "unavailable",
                                        "Choose an invoice or bill from the account list.")
    contact = next((p for p in list_parties(workspace) if p["id"] == document["party"]), {})
    paid = (sum((Decimal(p[1]) for p in document["payments"]), Decimal("0"))
            - sum((Decimal(r[2]) for r in document["refunds"]), Decimal("0")))
    credits = sum((Decimal(a) for _i, a in document["credits"]), Decimal("0"))
    from aera.ui import sales
    business, letterhead = sales.business_info(workspace)
    single = (load_state(CompanyStore(workspace.path)).get("bill_references") or {}).get(identity)
    if single:  # a single-amount bill keeps the vendor's number beside the book
        document = dict(document, details=dict(document.get("details") or {}, vendor_ref=single))
    rows, amounts = book_reports.printed_document(document, paid, credits, letterhead, contact)
    demo = " [DEMO]" if workspace.demo else ""
    return report_view.ReportResult("printed_invoice", f"{business}: {rows[3][0].split(',')[0]}{demo}",
                                    tuple(map(tuple, rows)), amount_columns=amounts,
                                    logo=logo_bytes(workspace))


def contact_list(workspace, kind):
    """Names and contact details of the customers or vendors, inactive ones marked."""
    from aera import list_status
    from aera.ui import report_view
    wanted, title = (("customer", "Customer Contact List") if kind == "customer_contacts"
                     else ("vendor", "Vendor Contact List"))
    inactive = list_status.inactive(_records_store(workspace), "parties")
    rows = [("Name", "Phone", "Email", "Address", "Status")]
    rows += [(p["name"], p.get("phone", ""), p.get("email", ""), p.get("address", ""),
              "Inactive" if p["id"] in inactive else "Active")
             for p in list_parties(workspace) if p["kind"] == wanted]
    if len(rows) == 1:
        return report_view.ReportResult(kind, title, (), "no data", f"No {wanted}s yet.")
    return report_view.ReportResult(kind, title, tuple(rows), amount_columns=0)


def audit_trail(workspace, start, end):
    """Every change to the ledger, the chart of accounts, contacts and lists made between two dates: when, who and
    what."""
    import json
    from decimal import Decimal
    from aera.company_records import load_state
    from aera.postings import read_postings
    from aera.ui import report_view
    store = CompanyStore(workspace.path)
    entries = {p["command_id"]: p for p in read_postings(store)}
    names = read_accounts(workspace)["names"]
    rows = [("Changed (UTC)", "Who", "What", "Entry date", "Description", "Amount")]
    for event in store.audit_events():
        when = str(event["occurred_at"])
        if not start <= when[:10] <= end:
            continue
        details = json.loads(event["details"] or "{}")
        entry = entries.get(details.get("command_id"))
        description = entry["description"] if entry else (names.get(details.get("account_id")) or "")
        amount = (f"{sum((Decimal(v) for _a, v in entry['splits'] if Decimal(v) > 0), Decimal('0')):.2f}"
                  if entry else "")
        rows.append((when[:19].replace("T", " "), event["actor"], str(event["action"]).replace(".", " "),
                     entry["posted_on"] if entry else str(details.get("posted_on", "")), description, amount))
    for note in load_state(store).get("list_history") or []:
        if start <= note["at"][:10] <= end:
            rows.append((note["at"][:19].replace("T", " "), note["who"],
                         f"{note['list']} {note['change'] if note['change'] in ('added', 'removed') else 'changed'}",
                         "", f"{note['record']}: {note['change']}", ""))
    rows[1:] = sorted(rows[1:], key=lambda r: r[0])
    if len(rows) == 1:
        return report_view.ReportResult("audit_trail", "Audit Trail", (), "no data",
                                        "Nothing was changed between those dates.")
    return report_view.ReportResult("audit_trail", f"Audit Trail, changes {start} to {end}", tuple(rows))


def account_list(workspace, end):
    """Every account with its number, type and balance on a date, each balance on its normal side."""
    from decimal import Decimal
    from aera.ui import report_view
    data = read_accounts(workspace)
    codes = {a["account_id"]: a.get("code", "") for a in (data.get("chart") or {}).get("accounts", ())}
    totals = {}
    for posting in data["postings"]:
        if posting["posted_on"] <= end:
            for account, value in posting["splits"]:
                totals[account] = totals.get(account, Decimal("0")) + Decimal(value)
    rows = [("Number", "Account", "Type", "Balance")]
    for account, name in sorted(data["names"].items(), key=lambda i: (codes.get(i[0], ""), i[1].casefold())):
        kind = str(data["types"].get(account, "")).upper()
        if not kind or kind == "ROOT":
            continue
        value = totals.get(account, Decimal("0"))
        if kind in ("LIABILITY", "EQUITY", "INCOME", "PAYABLE", "CREDIT") and value:
            value = -value
        rows.append((codes.get(account, ""), name, kind.title(), f"{value:.2f}"))
    return report_view.ReportResult("account_list", f"Account List as of {end}", tuple(rows))


def vendors_1099(workspace, start, end):
    """What was paid to each vendor marked for a 1099, less refunds, and whether their W-9 is on file. Payments
    from a credit card account are shown apart: the card company reports them."""
    from decimal import Decimal
    from aera.ui import report_view
    from aera.ui.tax_forms_service import vendor_payments

    def totals(by_card):
        out = {}
        for vendor, day, amount in vendor_payments(workspace, by_card=by_card):
            if start <= day <= end:
                out[vendor] = out.get(vendor, Decimal("0")) + Decimal(amount)
        return out
    paid, card = totals(False), totals(True)
    marked = [p for p in list_parties(workspace) if p["kind"] == "vendor" and p.get("form_1099") == "yes"]
    if not marked:
        return report_view.ReportResult("vendors_1099", "1099 Vendors and W-9s", (), "no data",
                                        "Mark vendors for a 1099 under Customers and vendors.")
    carded = any(card.get(p["id"]) for p in marked)
    rows = [["Vendor", "W-9 received"] + (["Paid by card (not on your 1099)"] if carded else []) + ["Paid in period"]]
    rows += [[p["name"], p.get("w9_received") or "MISSING"]
             + ([f"{card.get(p['id'], Decimal('0')):.2f}"] if carded else [])
             + [f"{paid.get(p['id'], Decimal('0')):.2f}"] for p in marked]
    return report_view.ReportResult("vendors_1099", f"1099 Vendors and W-9s {start} to {end}", tuple(map(tuple, rows)),
                                    amount_columns=2 if carded else 1)


def positive_pay(workspace, start, end):
    """Checks dated start..end, to give the bank. Banks want their own column order: check yours first."""
    from aera.ui import check_service, report_view
    checks = [row for row in check_service.rows(workspace) if start <= row[1] <= end]
    if not checks:
        return report_view.ReportResult("positive_pay", "Positive Pay", (), "no data", "No checks in this period.")
    rows = [("Check number", "Date", "Payee", "Status", "Amount")]
    rows += [(str(number), day, payee, status, amount) for number, day, payee, amount, status in checks]
    return report_view.ReportResult("positive_pay", f"Positive Pay {start} to {end}", tuple(rows))


def write_off_ids(workspace):
    """Credit ids that are bad debt write-offs or discounts rather than credit notes."""
    from aera.arap_posting import WRITE_OFF_GROUP
    from aera.company_records import load_state
    return set(load_state(CompanyStore(workspace.path)).get(WRITE_OFF_GROUP) or {})


def _entry_dates(workspace):
    """"document/entry id" -> the date of that entry on the ledger."""
    from aera import arap_posting
    from aera.company_records import load_state
    links = arap_posting.links_from_state(load_state(CompanyStore(workspace.path)))
    return {key: link.posted_on for key, link in links.items()}


def sales_by_rep(workspace, start, end):
    """Invoiced before tax less credit notes, grouped by the sales rep on each customer's record."""
    from aera import book_reports
    from aera.company_records import load_state
    from aera.ui import report_view
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    reps = {p["id"]: str(p.get("sales_rep") or "").strip() for p in list_parties(workspace)}
    rows = book_reports.by_rep(book, reps, start, end, write_off_ids(workspace), _entry_dates(workspace)) if book else None
    if not rows:
        return report_view.ReportResult("sales_by_rep", "Sales by Sales Rep", (), "no data",
                                        "No invoices in this period.")
    return report_view.ReportResult("sales_by_rep", f"Sales by Sales Rep {start} to {end}"
                                    + (" [DEMO]" if workspace.demo else ""), tuple(map(tuple, rows)))


def packing_slip(workspace, choice):
    from aera import book_reports
    from aera.company_records import load_state
    from aera.ui import report_view, sales
    identity = str(choice or "").removeprefix(DOCUMENT_CHOICE)
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    document = next((d for d in (book.to_dict()["documents"] if book else []) if d["id"] == identity), None)
    if (not str(choice or "").startswith(DOCUMENT_CHOICE) or document is None or document["kind"] != "AR"
            or not (document.get("details") or {}).get("lines")):
        return report_view.ReportResult("packing_slip", "Packing slip", (), "unavailable",
                                        "Choose an itemized invoice from the account list.")
    contact = next((p for p in list_parties(workspace) if p["id"] == document["party"]), {})
    _name, letterhead = sales.business_info(workspace)
    rows, amounts = book_reports.packing_slip(document, letterhead, contact)
    return report_view.ReportResult("packing_slip", f"Packing slip {identity}" + (" [DEMO]" if workspace.demo else ""),
                                    tuple(map(tuple, rows)), amount_columns=amounts)


def reconciliation_printout(workspace, end, account_id=None):
    """The account asked for, else the feed's bank account, else the one reconciled last."""
    from aera import bank_review, book_reports, statement_reconcile
    from aera.company_records import load_state
    from aera.ui import report_view
    store = CompanyStore(workspace.path)
    book = bank_review.read_book(store)
    state = load_state(store)
    history = state.get("reconciliation")
    done = [r for r in history.to_dict()["records"] if r["statement_date"] <= end] if history else []
    known = {r["account_id"] for r in done}
    account = account_id if account_id in known else None
    if account is None and not account_id and done:
        feed = book.bank_account_id if book is not None else None
        account = feed if feed in known else done[-1]["account_id"]
    made = None
    if account is not None:
        by_hand = any(i.startswith(statement_reconcile.ENTRY) for r in history.records(account) for i in r.cleared_ids)
        lines = statement_reconcile.report_lines(state, account) if by_hand else []
        listed = {line.provider_id for line in lines}
        if book is not None and book.bank_account_id == account:
            lines += [line for line in book.lines if line.provider_id not in listed]
        made = book_reports.reconciliation(history, lines, account, end)
    if made is None:
        return report_view.ReportResult("reconciliation_report", "Bank Reconciliation", (), "unavailable",
                                        "No bank reconciliation has been saved on or before the end date.")
    rows, amounts, day = made
    demo = " [DEMO]" if workspace.demo else ""
    return report_view.ReportResult("reconciliation_report", f"Bank Reconciliation, statement {day}{demo}",
                                    tuple(map(tuple, rows)), amount_columns=amounts)


def report_accounts(workspace):
    """(account id, display name) pairs from saved postings, for the General Ledger account picker."""
    if workspace is None:
        return []
    from aera.postings import read_postings
    _types, names, _cash = company_types(workspace)
    accounts = sorted({account for p in read_postings(CompanyStore(workspace.path)) for account, _ in p["splits"]})
    customers = sorted((p["name"], p["id"]) for p in list_parties(workspace) if p["kind"] == "customer")
    return ([(a, names.get(a) or a) for a in accounts]
            + [(f"{CUSTOMER_CHOICE}{identity}", f"Customer: {name}") for name, identity in customers]
            + _document_choices(workspace)
            + [(f"{ORDER_CHOICE}{row[0]}", f"{str(row[1]).capitalize()} {row[0]} ({row[2]})")
               for row in _saved_orders(workspace).get("orders", []) if row and str(row[0]).strip()])


def tagged_postings(workspace):
    """Saved postings, each with the job, project, class and fund set on it (a "tags" key) where there are any, and
    those set on its single lines (a "line_tags" key: position in the splits to tags).
    The reversal of a tagged entry carries the same tags, so voiding it also takes it out of the job or fund."""
    from uuid import UUID, uuid5
    from aera.company_records import load_state
    from aera.postings import read_postings
    store = CompanyStore(workspace.path)
    state = load_state(store)

    def with_reversals(group):
        tags = dict(state.get(group) or {})
        for command_id, value in list(tags.items()):
            for _ in range(4):  # a reversal can itself be reversed
                try:
                    command_id = str(uuid5(UUID(command_id), "reversal"))
                except ValueError:
                    break
                if command_id in tags:
                    break
                tags[command_id] = value
        return tags

    tags, line_tags = with_reversals("entry_tags"), with_reversals("entry_line_tags")
    out = []
    for posting in read_postings(store):
        command_id = posting["command_id"]
        if command_id in tags:
            posting = dict(posting, tags=dict(tags[command_id]))
        if command_id in line_tags:
            accounts = [account for account, _value in posting["splits"]]
            posting = dict(posting, line_tags={
                int(line): dict(saved["tags"]) for line, saved in line_tags[command_id].items()
                if int(line) < len(accounts) and accounts[int(line)] == saved["account"]})
        out.append(posting)
    return out


def taggable_lines(workspace, command_id):
    """The income and expense lines of an entry: (position, account name, amount, its own tags)."""
    types, names, _cash = company_types(workspace)
    posting = next((p for p in tagged_postings(workspace) if p["command_id"] == command_id), None)
    if posting is None:
        return []
    return [(line, names.get(account) or account, str(value), (posting.get("line_tags") or {}).get(line, {}))
            for line, (account, value) in enumerate(posting["splits"]) if types.get(account) in ("INCOME", "EXPENSE")]


def tag_entries_text(workspace, start, end, kind, value, account_label):
    """For a Profit and Loss by job, project, class or fund cell: the entries dated start..end with that tag
    (or none, for the unassigned column) that touch the row's account, one line each, or ""."""
    from aera.reports import UNASSIGNED
    from aera.ui.report_view import TAG_WORDS, posting_tags
    word = kind[3:] if kind.startswith("by_") else ""
    if word not in TAG_WORDS and word not in _tag_names(workspace):
        return ""
    _types, names, _cash = company_types(workspace)
    wanted = str(value).strip().casefold()
    lines = []
    for posting in tagged_postings(workspace):
        if not start <= posting["posted_on"] <= end:
            continue
        for line, (account, amount) in enumerate(posting["splits"]):
            tag = posting_tags(posting, line).get(word)
            if (str(UNASSIGNED) if tag is None else tag).casefold() != wanted:
                continue
            if (names.get(account) or account) == account_label:
                lines.append(f"{posting['posted_on']}  {posting.get('description', '')}: {amount}")
    return "\n".join(sorted(lines))


def _saved_tag_kinds(workspace):
    from aera.company_records import load_state
    return (load_state(CompanyStore(workspace.path)).get("tag_kinds") or []) if workspace is not None else []


def _tag_names(workspace):
    """The company's own kinds of tag, id to name, with those no longer in use."""
    return {k["id"]: k["name"] for k in _saved_tag_kinds(workspace)}


def tag_kinds(workspace):
    """(id, name) of every kind of tag that can be set on an entry: the six built in, then the company's own."""
    from aera.ui.report_view import TAG_WORDS
    return [(w, w.capitalize()) for w in TAG_WORDS] + [(k["id"], k["name"]) for k in _saved_tag_kinds(workspace)
                                                       if k["active"]]


def own_tag_kinds(workspace):
    """(id, name, in use) of the kinds of tag the company added."""
    return [(k["id"], k["name"], k["active"]) for k in _saved_tag_kinds(workspace)]


def _tag_kind_name(name, others):
    from aera.ui.report_view import TAG_WORDS
    name = " ".join(str(name or "").split())
    if not name or len(name) > 30 or any(ch in name for ch in "[]:"):
        raise ValueError("Give the kind of tag a name of at most 30 characters, without brackets or colons.")
    if name.casefold() in {*TAG_WORDS, *(k["name"].casefold() for k in others)}:
        raise ValueError(f"There is already a kind of tag called {name}. Nothing was changed.")
    return name


def add_tag_kind(workspace, name):
    """Add a kind of tag, such as Truck. Returns its id, which is never used again, so old tags keep their meaning."""
    _permit(workspace, "records")
    from aera.company_records import update_group

    def mutate(kinds):
        made = {"id": f"tag{len(kinds) + 1}", "active": True,
                "name": _tag_kind_name(name, [k for k in kinds if k["active"]])}
        return [*kinds, made], made["id"]

    return update_group(CompanyStore(workspace.path), "tag_kinds", list, mutate)


def change_tag_kind(workspace, kind, *, name=None, active=None):
    """Rename a kind of tag the company added, stop using it or use it again. What was recorded with it stays."""
    _permit(workspace, "records")
    from aera.company_records import update_group

    def mutate(kinds):
        old = next((k for k in kinds if k["id"] == kind), None)
        if old is None:
            raise ValueError("There is no such kind of tag that can be changed. Nothing was changed.")
        new = dict(old, active=old["active"] if active is None else bool(active))
        if name is not None or (new["active"] and not old["active"]):
            new["name"] = _tag_kind_name(old["name"] if name is None else name,
                                         [k for k in kinds if k["active"] and k["id"] != kind])
        return [new if k["id"] == kind else k for k in kinds], None

    return update_group(CompanyStore(workspace.path), "tag_kinds", list, mutate)


def report_choices(workspace):
    """(kind, name) of every report, with one for each kind of tag the company added."""
    from aera.ui.report_view import REPORTS, tag_report_label
    from aera.ui import report_designer
    return [*REPORTS, *((f"by_{i}", tag_report_label(name)) for i, name in _tag_names(workspace).items()),
            *((f"design:{name}", name) for name in sorted(report_designer.saved(workspace), key=str.casefold))]


def set_entry_tags(workspace, command_id, *, line=None, **tags):
    """Set the job, project, class, department, location or fund of an entry, or of one of its income or expense
    lines (line: its position in the splits), without touching the entry itself. An empty value removes that tag.
    A line's tags win over the entry's, and the entry's over [Job: x] style tags in the description."""
    _permit(workspace, "records")
    from aera.company_records import update_group
    from aera.postings import read_postings
    if workspace is None:
        raise ValueError("No company is open. Nothing was changed.")
    words, own = dict(tag_kinds(workspace)), _tag_names(workspace)
    unknown = sorted(set(tags) - set(words))
    if unknown and unknown[0] in own:
        raise ValueError(f"{own[unknown[0]]} is no longer in use as a kind of tag. Nothing was changed.")
    if unknown:
        raise ValueError(f"An entry can be tagged with a job, project, class, department, location or fund, not {', '.join(unknown)}.")
    clean = {}
    for word, value in tags.items():
        value = "" if value is None else str(value).strip()
        if len(value) > 64 or any(ch in value for ch in "[]\n"):
            raise ValueError(f"A {words[word].lower()} name is at most 64 characters, on one line, without square brackets.")
        clean[word] = value
    store = CompanyStore(workspace.path)
    splits = next((p["splits"] for p in read_postings(store) if p["command_id"] == command_id), None)
    if splits is None:
        raise ValueError("That entry is not in the saved postings. Nothing was changed.")
    if line is not None:
        if not str(line).isdigit() or int(line) >= len(splits):
            raise ValueError("That entry has no such line. Nothing was changed.")
        account = splits[int(line)][0]
        if company_types(workspace)[0].get(account) not in ("INCOME", "EXPENSE"):
            raise ValueError("Choose an income or expense line. Nothing was changed.")

        def mutate_line(current):
            current = dict(current) if isinstance(current, dict) else {}
            lines = dict(current.get(command_id, {}))
            saved = lines.pop(str(int(line)), None)
            merged = {**(saved["tags"] if saved and saved["account"] == account else {}), **clean}
            merged = {word: value for word, value in merged.items() if value}
            if merged:
                lines[str(int(line))] = {"account": account, "tags": merged}
            current.pop(command_id, None)
            if lines:
                current[command_id] = lines
            return current, merged

        return update_group(store, "entry_line_tags", dict, mutate_line)

    def mutate(current):
        current = dict(current) if isinstance(current, dict) else {}
        merged = {**current.get(command_id, {}), **clean}
        merged = {word: value for word, value in merged.items() if value}
        if merged:
            current[command_id] = merged
        else:
            current.pop(command_id, None)
        return current, merged

    return update_group(CompanyStore(workspace.path), "entry_tags", dict, mutate)


RECONCILED_KINDS = ("BANK", "CASH", "CREDIT", "LIABILITY", "ASSET")  # accounts that get a statement
BOOK_REPORTS = ("printed_order", "inventory_valuation", "reconciliation_report", "packing_slip", "sales_by_item", "purchases_by_item", "printed_invoice", "customer_statement", "ar_aging", "ap_aging", "open_invoices", "open_bills", "customer_statements", "journal",
                "profit_and_loss_vs_last_year", "balance_sheet_vs_last_year", "cash_basis_profit_and_loss")


def book_report(workspace, kind, start, end):
    """The reports in aera.book_reports. Aging and open items are as of the end date."""
    from aera import arap_posting, book_reports
    from aera.ar_ap import ReceivablesBook
    from aera.company_records import load_state
    from aera.ui import report_view
    title = f"{dict(report_view.REPORTS)[kind]} " + (
        f"as of {end}" if kind in ("ar_aging", "ap_aging", "open_invoices", "open_bills", "balance_sheet_vs_last_year")
        else f"{start} to {end}") + (" [DEMO]" if workspace.demo else "")

    def unavailable(reason):
        return report_view.ReportResult(kind, title, (), "unavailable", reason)

    if start > end:
        return unavailable("The start date is after the end date.")
    if kind.endswith("_vs_last_year"):
        base = kind[:-len("_vs_last_year")]
        now = run_report(workspace, base, start, end)
        before = run_report(workspace, base, book_reports.year_before(start), book_reports.year_before(end))
        if now.state != "ok" or before.state != "ok":
            return unavailable(now.reason or before.reason)
        rows, amounts = book_reports.against_previous_year(now.rows, before.rows, 2)
        return report_view.ReportResult(kind, title, tuple(map(tuple, rows)), amount_columns=amounts)
    state = load_state(CompanyStore(workspace.path))
    book = state.get("receivables") or ReceivablesBook()
    links = arap_posting.links_from_state(state)
    book.date_adjustments(links)
    types, account_names, _cash = company_types(workspace)
    names = {p["id"]: p["name"] for p in list_parties(workspace)}
    if kind in ("ar_aging", "ap_aging"):
        rows, amounts = book_reports.aging(book, kind[:2].upper(), end, names)
    elif kind in ("open_invoices", "open_bills"):
        rows, amounts = book_reports.open_documents(book, "AR" if kind == "open_invoices" else "AP", end, names)
    elif kind in ("sales_by_item", "purchases_by_item"):
        rows, amounts = book_reports.by_item(book, "AR" if kind == "sales_by_item" else "AP", start, end,
                                            write_off_ids(workspace), _entry_dates(workspace))
    elif kind == "customer_statements":
        rows, amounts = book_reports.statements(book, start, end, names, links)
    elif kind == "journal":
        rows, amounts = book_reports.journal(tagged_postings(workspace), start, end, account_names)
    else:
        if not types:
            return unavailable(report_view.NO_TYPES_REASON)
        rows, missing = book_reports.cash_basis_profit_and_loss(
            tagged_postings(workspace), book, links, types, start, end, account_names)
        amounts = 1
        if missing:
            title += f" ({missing} paid invoice(s) or bill(s) not posted to the ledger are left out)"
        held = unused_deposits(workspace, end)
        if held:
            title += f" ({held:.2f} of customer deposits not used on an invoice is left out)"
    return report_view.ReportResult(kind, title, tuple(map(tuple, rows)), amount_columns=amounts)


def customer_statement(workspace, start, end, choice):
    """One customer's statement, headed with the business and customer names, ready to print or send."""
    from aera import arap_posting, book_reports
    from aera.ar_ap import ReceivablesBook
    from aera.company_records import load_state
    from aera.ui import report_view
    title = f"Statement {start} to {end}"
    identity = str(choice or "").removeprefix(CUSTOMER_CHOICE)
    names = {p["id"]: p["name"] for p in list_parties(workspace) if p["kind"] == "customer"}
    if not str(choice or "").startswith(CUSTOMER_CHOICE) or identity not in names:
        return report_view.ReportResult("customer_statement", title, (), "unavailable",
                                        "Choose a customer from the account list (the names marked Customer).")
    state = load_state(CompanyStore(workspace.path))
    book = state.get("receivables") or ReceivablesBook()
    rows, _amounts = book_reports.statements(book, start, end, {**names, identity: identity},
                                             arap_posting.links_from_state(state))
    mine = [("Date", "Item", "Amount", "Balance")] + [tuple(r[1:]) for r in rows[1:] if r[0] == identity]
    if len(mine) == 1:
        mine.append((end, "Balance due", "", "0.00"))
    from aera.ui import sales
    business, letterhead = sales.business_info(workspace)
    if letterhead != business:
        mine.insert(1, ("", f"From: {letterhead}", "", ""))
    demo = " [DEMO]" if workspace.demo else ""
    return report_view.ReportResult("customer_statement", f"{business}: statement for {names[identity]}, "
                                    f"{start} to {end}{demo}", tuple(mine), amount_columns=2)


def keep_report(workspace, kind, start, end, *, account=None, columns="total", note="", actor="desktop-user"):
    """Keep a copy of a report as it stands now."""
    from datetime import datetime, timezone
    from aera import report_copies
    _permit(workspace, "records")
    result = run_report(workspace, kind, start, end, account=account, columns=columns)
    return report_copies.keep(CompanyStore(workspace.path), result, start=start, end=end, account=account,
                              columns=columns, note=note, actor=security.resolve_actor(workspace.path, "records", actor),
                              when=datetime.now(timezone.utc).isoformat(timespec="seconds"))


def kept_reports(workspace):
    from aera import report_copies
    return report_copies.saved(CompanyStore(workspace.path)) if workspace is not None else []


def kept_report(workspace, number):
    from aera import report_copies
    return report_copies.get(CompanyStore(workspace.path), number)


def compare_kept_report(workspace, number):
    """(rows that differ from the books as they stand, or (), what to tell the user)."""
    from aera import report_copies
    copy = kept_report(workspace, number)
    now = run_report(workspace, copy["kind"], copy["start"], copy["end"], account=copy["account"] or None,
                     columns=copy["columns"])
    gone, new = report_copies.differences(copy, now.rows)
    if not gone and not new:
        return (), f"The books still give the same figures as report {copy['number']}."
    width = max(len(r) for r in [*gone, *new])
    rows = [["", *([""] * width)]] if not copy["rows"] else [["", *copy["rows"][0], *[""] * (width - len(copy["rows"][0]))]]
    rows += [[which, *row, *[""] * (width - len(row))] for which, group in (("Kept", gone), ("Now", new))
             for row in group]
    return tuple(map(tuple, rows)), (f"The books have changed since report {copy['number']} was kept on "
                                     f"{copy['saved_at'][:10]}: {len(gone)} line(s) then, {len(new)} now.")


def run_report(workspace, kind, start, end, account=None, columns="total"):
    """One report over the saved postings. Demo types come only from the labelled demo file."""
    from aera.postings import read_postings
    from aera.ui import report_view
    if workspace is None:
        return report_view.ReportResult(kind, kind, (), "unavailable", "No company is open.")
    if str(kind).startswith("design:"):
        from aera.ui import report_designer
        design = report_designer.saved(workspace).get(kind[len("design:"):])
        if design is None:
            return report_view.ReportResult(kind, kind, (), "unavailable", "There is no saved report by that name.")
        return report_designer.run(workspace, design, start, end)
    if kind in ("customer_contacts", "vendor_contacts"):
        return contact_list(workspace, kind)
    if kind == "audit_trail":
        return audit_trail(workspace, start, end)
    if kind == "account_list":
        return account_list(workspace, end)
    if kind == "vendors_1099":
        return vendors_1099(workspace, start, end)
    if kind == "positive_pay":
        return positive_pay(workspace, start, end)
    if kind == "sales_by_rep":
        return sales_by_rep(workspace, start, end)
    if kind in ("by_customer", "by_vendor"):
        return sales_by_customer(workspace, start, end, kind)
    if kind == "unemployment":
        return unemployment_by_quarter(workspace, start, end)
    if kind == "reconciliation_report":
        # The account box may hold a choice meant for another report.
        banks = {i for i, kind in company_types(workspace)[0].items() if str(kind).upper() in RECONCILED_KINDS}
        return reconciliation_printout(workspace, end, account if account in banks else None)
    if kind == "packing_slip":
        return packing_slip(workspace, account)
    if kind == "printed_invoice":
        return printed_invoice(workspace, account)
    if kind == "printed_order":
        return printed_order(workspace, account)
    if kind == "inventory_valuation":
        return inventory_valuation(workspace, end)
    if kind == "customer_statement":
        result = customer_statement(workspace, start, end, account)
        return dataclasses.replace(result, logo=logo_bytes(workspace))
    if kind in BOOK_REPORTS:
        return book_report(workspace, kind, start, end)
    if kind == "form_figures":
        return form_figures_report(workspace, start, end)
    if kind == "tip_credit":
        return tip_credit_report(workspace, start, end)
    if kind == "federal_deposits":
        return federal_deposits_report(workspace, start, end)
    if kind == "state_programs":
        return state_programs_report(workspace, start, end)
    if kind == "bank_duplicates":
        return bank_duplicates_report(workspace, start, end)
    if kind == "backup_withholding":
        return backup_withholding_report(workspace, start, end)
    if kind == "sales_tax_figures":
        return sales_tax_report(workspace, start, end)
    if kind == "state_wage_detail":
        return state_wage_detail_report(workspace, start, end)
    store = CompanyStore(workspace.path)
    postings = tagged_postings(workspace)
    fiscal = store.read().metadata.get("fiscal_year_start_month", 1)
    types, names, cash = company_types(workspace)
    return report_view.build_report(kind, postings, start=start, end=end, types=types, names=names,
                                    demo=workspace.demo, account=account, cash_accounts=cash,
                                    columns=columns, fiscal_start_month=fiscal, tag_names=_tag_names(workspace))


def create_company(path, name, engine, password=None):
    if engine is None:
        raise EngineUnavailable("No native GnuCash engine is available. Install the bundled engine or set AERA_GNUCASH_PYTHON.")
    path = Path(path)
    if path.exists():
        raise ValueError(f"{path.name} already exists; choose a new file name.")
    service = CompanyService(engine)
    service.create(path, name=name, password=password)
    return open_company(path, engine)


def open_company(path, engine=None, password=None):
    """Open a company file. An encrypted file needs its company password (or an earlier unlock in
    this process). Raises CompanyLocked when the password is missing or wrong."""
    from aera import encryption
    from aera.storage import CompanyLocked
    path = Path(path)
    if password is not None and encryption.is_encrypted(path):
        try:
            encryption.unlock_company(path, password)
        except encryption.EncryptionError as error:
            raise CompanyLocked(str(error)) from None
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


def list_parties(workspace, *, active_only=False):
    from aera import list_status, party_book
    if workspace is None:
        return []
    store = CompanyStore(workspace.path)
    closed = list_status.inactive(store, "parties")
    parties = [dict(p, inactive=p["id"] in closed) for p in party_book.list_parties(store)]
    return [p for p in parties if not (active_only and p["inactive"])]


def save_party(workspace, fields, party_id=None):
    _permit(workspace, "records")
    from aera import party_book
    return party_book.save_party(_records_store(workspace), fields, party_id)


def list_documents(workspace, kind=None):
    from aera import party_book
    if workspace is None:
        return []
    from aera.company_records import load_state
    store = CompanyStore(workspace.path)
    state = load_state(store)
    references = dict(state.get("bill_references") or {})
    book = state.get("receivables")
    for doc in book.to_dict()["documents"] if book is not None else ():
        number = (doc.get("details") or {}).get("vendor_ref")  # itemized bills keep it with the bill
        if number:
            references[doc["id"]] = number
    return [dict(row, reference=references.get(row["id"], ""))
            for row in party_book.list_documents(store, kind)]


def create_document(workspace, kind, party_id, amount, posted_on, reference=""):
    """reference is the other side's own number (a vendor's invoice number). One vendor's number is accepted
    on one bill only, so the same bill is not entered and paid twice."""
    _permit(workspace, "records")
    from aera import party_book
    from aera.company_records import update_group
    reference = str(reference or "").strip()
    if reference and kind == "AP":
        same = next((r for r in list_documents(workspace, "AP") if r["party_id"] == party_id
                     and r["reference"].casefold() == reference.casefold()), None)
        if same is not None:
            raise party_book.RecordError(f"This vendor's number {reference} is already on bill {same['id']} "
                                         f"of {same['posted_on']} for {same['total']}.")
    made = party_book.create_document(_records_store(workspace), kind, party_id, amount, posted_on)
    if reference:
        update_group(_records_store(workspace), "bill_references", dict,
                     lambda current: ({**current, made: reference}, None))
    return made


def record_payment(workspace, doc_id, amount, posted_on):
    _permit(workspace, "records")
    from aera import party_book
    return party_book.record_payment(_records_store(workspace), doc_id, amount, posted_on)


def record_payment_as(workspace, doc_id, amount, posted_on, payment_id):
    """record_payment with a chosen payment id, so it can be told apart from other payments."""
    _permit(workspace, "records")
    from aera import party_book
    return party_book.record_payment(_records_store(workspace), doc_id, amount, posted_on, payment_id=payment_id)


def liability_accounts(workspace):
    """(account id, name) of the liability accounts that can hold tax withheld."""
    from aera.ui import entry_service
    return [(identity, name) for identity, name, kind in entry_service.accounts(workspace)
            if str(kind).upper() == "LIABILITY"]


def pay_bill_with_backup_withholding(workspace, doc_id, amount, posted_on, account_id):
    """Pay a vendor bill with 24% backup withholding. amount is the gross amount of the bill being settled.
    Returns (net payment id, withheld payment id)."""
    _permit(workspace, "records")
    from decimal import Decimal, InvalidOperation
    from aera import backup_withholding, party_book
    from aera.company_records import load_state
    store = _records_store(workspace)
    if account_id not in {a for a, _name in liability_accounts(workspace)}:
        raise party_book.RecordError("Choose a liability account to hold the tax withheld.")
    book = load_state(store).get("receivables")
    doc = next((d for d in (book.to_dict()["documents"] if book else []) if d["id"] == doc_id), None)
    if doc is None or doc["kind"] != "AP":
        raise party_book.RecordError("Backup withholding applies to a vendor bill.")
    try:
        gross = Decimal(amounts.plain(amount))
        withheld = backup_withholding.withheld_on(gross)
    except InvalidOperation:
        raise party_book.RecordError(f"{amount!r} is not an amount.") from None
    if not gross.is_finite() or gross <= 0 or gross > book.balance(doc_id):
        raise party_book.RecordError("Give an amount more than zero and no more than the bill's open balance.")
    net_id = party_book.record_payment(store, doc_id, str(gross - withheld), posted_on)
    held_id = party_book.record_payment(store, doc_id, str(withheld), posted_on,
                                        payment_id=backup_withholding.PREFIX + net_id)
    backup_withholding.save(store, (held_id, doc_id, doc["party"], f"{gross:.2f}", f"{withheld:.2f}",
                                    str(posted_on).strip(), account_id))
    return net_id, held_id


def backup_withholding_report(workspace, start, end):
    """Tax withheld from vendors, by vendor, with the Form 945 line 2 total."""
    from decimal import Decimal
    from aera import backup_withholding
    from aera.ui import report_view
    names = {p["id"]: p["name"] for p in list_parties(workspace)}
    by_vendor = {}
    for _pid, _bill, vendor, gross, withheld, day, _account in backup_withholding.rows(CompanyStore(workspace.path)):
        if start <= day <= end:
            total = by_vendor.setdefault(vendor, [Decimal("0"), Decimal("0")])
            total[0] += Decimal(gross)
            total[1] += Decimal(withheld)
    out = [["Vendor", "Paid before withholding", "Withheld (1099-NEC box 4)"]]
    out += [[names.get(v, v), f"{g:.2f}", f"{w:.2f}"] for v, (g, w) in sorted(by_vendor.items())]
    out.append(["Form 945 line 2 (backup withholding)", "", f"{sum((w for _g, w in by_vendor.values()), Decimal('0')):.2f}"])
    return report_view.ReportResult("backup_withholding", "Backup Withholding (Form 945 figures)", tuple(out))


def bank_duplicates_report(workspace, start, end):
    """Imported bank lines that look alike, for the user to check."""
    from aera import bank_review
    from aera.company_records import load_state
    from aera.ui import report_view
    book = load_state(CompanyStore(workspace.path)).get("bank_lines")
    rows = [["Date", "Amount", "Description", "Bank ID", "Status"]]
    for group in (bank_review.possible_duplicates(book) if book else []):
        if start <= group[0].date <= end:
            rows += [[x.date, f"{x.amount:.2f}", x.description, x.provider_id, x.status] for x in group]
    return report_view.ReportResult("bank_duplicates", "Possible Duplicate Bank Lines", tuple(rows))


def record_deposit(workspace, party_id, gross, merchant_fee, posted_on):
    _permit(workspace, "records")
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


def document_payments(workspace, doc_id):
    """(payment id, amount, date) recorded against one invoice or bill."""
    from aera.company_records import load_state
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    documents = book.to_dict()["documents"] if book else []
    return [tuple(p) for d in documents if d["id"] == doc_id for p in d["payments"]]


def credit_document(workspace, doc_id, amount, posted_on):
    """Record and post a credit note against a posted invoice or bill."""
    return _adjust(workspace, "credit", doc_id, amount, posted_on, "")


def refund_document(workspace, doc_id, payment_id, amount, posted_on):
    """Record and post a refund of one posted payment."""
    return _adjust(workspace, "refund", doc_id, amount, posted_on, payment_id)


def write_off_document(workspace, doc_id, amount, posted_on, expense_account):
    """A credit on an invoice charged to an expense (bad debt) instead of taken out of sales."""
    return _adjust(workspace, "credit", doc_id, amount, posted_on, "", expense_account=expense_account)


def _adjust(workspace, kind, doc_id, amount, posted_on, payment_id, expense_account=None):
    from aera import arap_posting, party_book
    from aera.company_records import load_state, update_group
    _post_refusal_guard(workspace)
    _permit(workspace, "records")
    _permit(workspace, "post")
    store = CompanyStore(workspace.path)
    links = arap_posting.read_links(store)
    if doc_id not in links:
        raise party_book.RecordError(f"Post {doc_id} to the ledger first. Nothing was changed.")
    if kind == "refund" and not any(l.payment_id == payment_id or l.key == payment_id for l in links.values()):
        raise party_book.RecordError("Post that payment to the ledger first. Nothing was changed.")
    book = load_state(store)["receivables"]
    book_type, saved = type(book), book.to_dict()
    identity = party_book.record_adjustment(_records_store(workspace), kind, doc_id, amount, posted_on,
                                            payment_id)
    if expense_account:
        arap_posting.set_write_off_account(store, identity, expense_account)
    try:
        arap_posting.post_adjustment(workspace.service, workspace.path, doc_id, identity, kind,
                                     amounts.plain(amount), str(posted_on).strip(), actor=POST_ACTOR,
                                     payment_id=payment_id)
    except (ValueError, PermissionError) as error:
        update_group(store, "receivables", book_type, lambda _c: (book_type.from_dict(saved), None))
        raise party_book.RecordError(str(error)) from None
    return identity


def return_items(workspace, doc_id, lines, posted_on):
    """Stock returned on a posted invoice or bill. lines: "line=quantity, ..." such as "2=1"."""
    from aera import arap_posting, party_book, stock_returns
    _post_refusal_guard(workspace)
    _permit(workspace, "records")
    _permit(workspace, "post")
    quantities = {}
    try:
        for part in str(lines).replace(";", ",").split(","):
            if part.strip():
                number, quantity = part.split("=")
                quantities[int(number)] = Decimal(quantity.strip())
    except (ValueError, ArithmeticError):
        raise party_book.RecordError("Enter the returned lines as line=quantity, such as 2=1. "
                                     "Nothing was posted.") from None
    store = CompanyStore(workspace.path)
    try:
        return_id = stock_returns.next_return_id(store, doc_id)
        stock_returns.post_return(workspace.service, workspace.path, doc_id, return_id, quantities, posted_on,
                                  actor=POST_ACTOR)
    except (ValueError, PermissionError) as error:
        raise party_book.RecordError(str(error)) from None
    return return_id


def document_account_choices(workspace):
    """[(role, label, chosen account name, [account names])] for the accounts invoices and bills post to."""
    from aera import arap_posting as ap
    state = load_state_of(workspace)
    saved = state.get(ap.ACCOUNTS_GROUP) or {}
    accounts = sorted((state.get("chart") or {}).get("accounts", []), key=lambda a: (a["code"], a["name"]))
    out = []
    for role, label in ap.ACCOUNT_CHOICES:
        usable = [a for a in accounts if a["account_type"] == ap.account_type_for(role) and not a["placeholder"]]
        chosen = next((a["name"] for a in usable if a["account_id"] == saved.get(role)), "")
        out.append((role, label, chosen, [a["name"] for a in usable]))
    return out


def load_state_of(workspace):
    from aera.company_records import load_state
    return load_state(CompanyStore(workspace.path))


def save_document_accounts(workspace, names):
    """names: role -> account name, empty for automatic. Affects new postings only."""
    from aera import arap_posting as ap
    from aera.company_records import update_group
    _permit(workspace, "accounts")
    accounts = (load_state_of(workspace).get("chart") or {}).get("accounts", [])
    saved = {}
    for role, label, _chosen, _names in document_account_choices(workspace):
        name = str(names.get(role, "")).strip()
        if not name:
            continue
        match = next((a["account_id"] for a in accounts if a["name"] == name and not a["placeholder"]
                      and a["account_type"] == ap.account_type_for(role)), None)
        if match is None:
            raise ValueError(f"{label}: there is no suitable account called {name!r}.")
        saved[role] = match
    update_group(CompanyStore(workspace.path), ap.ACCOUNTS_GROUP, dict, lambda _c: (saved, None))


def unemployment_by_quarter(workspace, start, end):
    """Approved pay runs paid start..end: unemployment wages and employer contributions by state and quarter.
    A summary to fill the state's own return from; wage-base limits are already in the contributions only."""
    from decimal import Decimal
    from aera.payroll_run_store import load_pay_runs
    from aera.ui import report_view
    _permit(workspace, "payroll")
    totals = {}
    for run in load_pay_runs(CompanyStore(workspace.path)):
        day = run.pay_date.isoformat()
        if run.status != "approved" or not start <= day <= end:
            continue
        for r in run.results:
            key = (r.state, f"{day[:4]} Q{(run.pay_date.month + 2) // 3}")
            row = totals.setdefault(key, [set(), Decimal("0"), Decimal("0"), False])
            row[0].add(r.employee_id)
            row[1] += r.fica_wages + (r.hsa if r.state == "CA" else 0)
            row[2] += r.suta_employer + r.training_employer
            row[3] |= not r.suta_figured
    rows = [["State", "Quarter", "Employees", "Wages paid", "Contributions", "Note"]]
    rows += [[state, quarter, str(len(people)), f"{wages:.2f}", f"{paid:.2f}",
              "some pay has no rate entered" if missing else ""]
             for (state, quarter), (people, wages, paid, missing) in sorted(totals.items())]
    return report_view.ReportResult("unemployment", "State Unemployment by Quarter", tuple(rows))


def federal_deposits_report(workspace, start, end):
    """Form 941 and FUTA deposit dates for approved pay runs; 941 rows are those paid start..end."""
    from aera import payroll_deposits
    from aera.payroll_run_store import load_pay_runs
    from aera.ui import report_view
    _permit(workspace, "payroll")
    runs = load_pay_runs(CompanyStore(workspace.path))
    rows = [["Tax", "Paid or quarter", "Amount", "Monthly depositor due", "Semiweekly depositor due", "Note"]]
    for day, amount, monthly, semiweekly, urgent in payroll_deposits.form941_deposits(runs):
        if start <= day.isoformat() <= end:
            rows.append(["Form 941", day.isoformat(), f"{amount:.2f}", monthly.isoformat(), semiweekly.isoformat(),
                         f"$100,000 rule: due {urgent.isoformat()}" if urgent else ""])
    year = int(start[:4]) if start[:4] in ("2026", "2027") else 2026
    for quarter, amount, due, carried in payroll_deposits.futa_deposits(runs, year):
        text = due.isoformat() if due else ""
        rows.append(["FUTA", f"{year} Q{quarter}", f"{amount:.2f}", text, text,
                     "" if due else f"{carried:.2f} carried forward ($500 or less)"])
    return report_view.ReportResult("federal_deposits", "Federal Payroll Deposits", tuple(rows))


def form_figures_report(workspace, start, end):
    """Forms 941, 940 and W-2 line figures for the year of the start date, to copy onto the IRS forms."""
    from aera import tax_forms
    from aera.payroll_run_store import load_pay_runs
    from aera.ui import report_view
    _permit(workspace, "payroll")
    year = int(start[:4]) if start[:4] in ("2026", "2027") else 2026
    runs = load_pay_runs(CompanyStore(workspace.path))
    paid = [run for run in runs if run.status == "approved" and run.pay_date.year == year]
    rows = [["Form", "Period or employee", "Line or box", "Amount"]]

    def add(form, who, values, names):
        for key in names:
            value = values[key]
            rows.append([form, who, key, str(value) if key == "1" and form == "941" else f"{value:.2f}"])

    try:
        for quarter in sorted({(run.pay_date.month - 1) // 3 + 1 for run in paid}):
            add("941", f"{year} Q{quarter}", tax_forms.form_941(runs, quarter, year=year),
                ("1", "2", "3", "5a", "5a_tax", "5b", "5b_tax", "5c", "5c_tax", "5d", "5d_tax", "5e", "6", "7", "12"))
        if paid:
            add("940", str(year), tax_forms.form_940(runs, year=year), ("3", "4", "5", "6", "7", "8", "9", "11", "12"))
            for employee_id, name in tax_forms.employees_paid(runs, year=year):
                w2 = tax_forms.form_w2(runs, employee_id, year=year)
                add("W-2", name, w2, ("1", "2", "3", "4", "5", "6", "7", "16", "17"))
                rows.extend(["W-2", name, f"12 {code}", f"{amount:.2f}"] for code, amount in w2["12"].items())
    except tax_forms.TaxFormError as error:
        raise ValueError(str(error)) from None
    if not paid:
        rows.append(["", f"No approved pay runs in {year}.", "", ""])
    elif year != 2026:
        rows.append(["940", str(year), "note", "before any FUTA credit reduction, which is announced late in the year"])
    return report_view.ReportResult("form_figures", f"Payroll Form Figures {year}", tuple(rows))


def tip_credit_report(workspace, start, end):
    """Employer social security and Medicare tax on tips, for Form 8846."""
    from aera import tax_forms
    from aera.payroll_run_store import load_pay_runs
    from aera.ui import report_view
    _permit(workspace, "payroll")
    runs = load_pay_runs(CompanyStore(workspace.path))
    rows = [["Pay date", "Employee", "Tips", "Creditable tips", "Credit", "Note"]]
    total = 0
    for year in (2026, 2027):
        for day, name, tips, credit, tax in tax_forms.tip_credit(runs, year):
            if not start <= day.isoformat() <= end:
                continue
            if tax is None:
                rows.append([day.isoformat(), name, f"{tips:.2f}", "", "", "not figured: hours were not recorded"])
            else:
                total += tax
                rows.append([day.isoformat(), name, f"{tips:.2f}", f"{credit:.2f}", f"{tax:.2f}", ""])
    rows.append(["Total", "", "", "", f"{total:.2f}", "food and beverage tips; claim on Form 8846"])
    return report_view.ReportResult("tip_credit", "Employer Tip Credit (Form 8846)", tuple(rows))


def state_programs_report(workspace, start, end):
    """State disability, paid leave and employee unemployment amounts from approved pay runs, by quarter."""
    from decimal import Decimal
    from aera.payroll_run_store import load_pay_runs
    from aera.state_programs import LABELS
    from aera.ui import report_view
    _permit(workspace, "payroll")
    totals = {}
    for run in load_pay_runs(CompanyStore(workspace.path)):
        day = run.pay_date.isoformat()
        if run.status != "approved" or not start <= day <= end:
            continue
        for result in run.results:
            for code, worker, employer in result.programs:
                row = totals.setdefault((f"{day[:4]} Q{(run.pay_date.month + 2) // 3}", code),
                                        [Decimal("0"), Decimal("0"), False])
                row[0] += worker
                row[1] += employer or Decimal("0")
                row[2] |= employer is None
    rows = [["Quarter", "Program", "Withheld from employees", "Employer share", "Note"]]
    rows += [[quarter, LABELS[code], f"{worker:.2f}", f"{employer:.2f}",
              "employer share not figured: enter the headcount" if unresolved else ""]
             for (quarter, code), (worker, employer, unresolved) in sorted(totals.items())]
    return report_view.ReportResult("state_programs", "State Payroll Programs by Quarter", tuple(rows))


def state_wage_detail_report(workspace, start, end):
    """Per employee, state and quarter: wages, unemployment taxable wages and tax withheld, from approved pay
    runs. A source list for filling any state's quarterly return; it is not a state's own form or upload file."""
    from decimal import Decimal
    from aera import state_unemployment
    from aera.payroll_run_store import load_pay_runs
    from aera.ui import report_view
    _permit(workspace, "payroll")
    totals = {}
    for run in sorted(load_pay_runs(CompanyStore(workspace.path)), key=lambda r: (r.pay_date, r.run_id)):
        day = run.pay_date.isoformat()
        if run.status != "approved" or not start <= day <= end:
            continue
        for r in run.results:
            wages = r.fica_wages if r.suta_wages is None else r.suta_wages
            try:
                if r.suta_wage_base is None and run.pay_date.year != state_unemployment.YEAR:
                    raise state_unemployment.UnemploymentError("the wage base was not recorded")
                taxable = state_unemployment.contribution(r.state, wages, r.prior_suta or Decimal("0"),
                                                          Decimal("0"), wage_base=r.suta_wage_base)[0]
            except state_unemployment.UnemploymentError:
                taxable = None
            key = (f"{day[:4]} Q{(run.pay_date.month + 2) // 3}", r.state, r.employee_id)
            row = totals.setdefault(key, [r.name, Decimal("0"), Decimal("0"), Decimal("0"), set()])
            row[1] += r.gross
            row[3] += r.state_income_tax
            if r.suta_status:
                row[4].add(r.suta_status)
            elif taxable is None:
                row[4].add("unemployment wage base not known")
            else:
                row[2] += taxable
    rows = [["Quarter", "State", "Employee ID", "Name", "Gross wages", "Unemployment taxable wages",
             "State income tax withheld", "Note"]]
    rows += [[quarter, state, identity, name, f"{gross:.2f}", f"{taxable:.2f}", f"{tax:.2f}", "; ".join(sorted(notes))]
             for (quarter, state, identity), (name, gross, taxable, tax, notes) in sorted(totals.items())]
    return report_view.ReportResult("state_wage_detail", "State Wage Detail by Quarter", tuple(rows))


def sales_tax_report(workspace, start, end):
    """Sales, taxable and untaxed amounts and tax charged by quarter, tax account and rate, from itemized invoices
    dated start..end. Credit notes and returns are shown beside them, not netted: check them before filing.
    Jurisdictions are whatever each tax account stands for; this is not a jurisdiction's own return."""
    from decimal import Decimal
    from aera import itemized_documents
    from aera.company_records import load_state
    from aera.ui import report_view
    state = load_state(CompanyStore(workspace.path))
    names = {a["account_id"]: a["name"] for a in (state.get("chart") or {}).get("accounts", [])}
    book = state.get("receivables")
    totals = {}
    for doc in (book.to_dict()["documents"] if book else []):
        details = doc.get("details") or {}
        if (doc["kind"] != "AR" or not details.get("itemized") or not start <= doc["posted_on"] <= end
                or details.get("opening")):
            continue
        n = itemized_documents._compute({"kind": "AR", "lines": details["lines"],
                                         "discount": details.get("discount", "0"),
                                         "tax_rate": details.get("tax_rate", "0")})
        month = int(doc["posted_on"][5:7])
        account = details.get("tax_account", "") if n["tax"] else ""
        key = (f"{doc['posted_on'][:4]} Q{(month + 2) // 3}", names.get(account, account),
               str(n["tax_rate"]) if n["tax"] else "0")
        row = totals.setdefault(key, [Decimal("0")] * 5)
        taxed = n["taxable"] if n["tax"] else Decimal("0")
        sales = sum((line["net_amount"] for line in n["lines"]), Decimal("0"))
        for index, value in enumerate((sales, taxed, sales - taxed, n["tax"],
                                       sum((Decimal(a) for _i, a in doc["credits"]), Decimal("0")))):
            row[index] += value
    rows = [["Quarter", "Tax account", "Rate %", "Sales", "Taxable", "Not taxed", "Tax charged",
             "Credits on these invoices"]]
    rows += [[*key, *(f"{v:.2f}" for v in values)] for key, values in sorted(totals.items())]
    return report_view.ReportResult("sales_tax_figures", "Sales Tax Source Figures", tuple(rows))


def report_entries(workspace, rows):
    """command id -> date, description and named lines, for the given entry ids (ReportResult.ids)."""
    from aera.postings import read_postings
    wanted = set(rows)
    _types, names, _cash = company_types(workspace)
    return {p["command_id"]: {"posted_on": p["posted_on"], "description": p.get("description", ""),
                              "lines": [[names.get(a, a), v] for a, v in p["splits"]]}
            for p in read_postings(CompanyStore(workspace.path)) if p["command_id"] in wanted}


def sales_by_customer(workspace, start, end, kind="by_customer"):
    """Invoice (or bill) totals less credit notes per customer (or vendor), for those dated start..end."""
    from decimal import Decimal
    from aera.company_records import load_state
    from aera.ui import report_view
    names = {p["id"]: p["name"] for p in list_parties(workspace)}
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    from aera import book_reports
    totals, written_off = {}, write_off_ids(workspace)
    dates = _entry_dates(workspace)
    for doc in (book.to_dict()["documents"] if book else []):
        if doc["kind"] != ("AR" if kind == "by_customer" else "AP") or (doc.get("details") or {}).get("opening"):
            continue
        invoiced = start <= doc["posted_on"] <= end
        credited = book_reports.sales_credits(doc, written_off, dates, start, end)
        if invoiced or credited:
            net = (Decimal(doc["total"]) if invoiced else Decimal("0")) - credited
            totals[doc["party"]] = totals.get(doc["party"], Decimal("0")) + net
    if book:
        for party, amount in book_reports.account_credits(book, "AR" if kind == "by_customer" else "AP",
                                                          start, end).items():
            totals[party] = totals.get(party, Decimal("0")) - amount
    who, what, title = (("Customer", "Invoiced", "Sales by Customer") if kind == "by_customer"
                        else ("Vendor", "Billed", "Purchases by Vendor"))
    rows = [[who, what]]
    rows += [[names.get(k, k), f"{v:.2f}"] for k, v in sorted(totals.items(), key=lambda kv: names.get(kv[0], ""))]
    rows.append(["Total", f"{sum(totals.values(), Decimal('0')):.2f}"])
    return report_view.ReportResult(kind, title, tuple(rows))


def report_documents(workspace, start, end, kind="by_customer"):
    """For Sales by Customer and Purchases by Vendor: each name's invoices (or bills) dated start..end, with
    the total, credit notes, payments less refunds and what is still open, so a report row can open them."""
    from decimal import Decimal
    from aera.company_records import load_state
    names = {p["id"]: p["name"] for p in list_parties(workspace)}
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    wanted = "AR" if kind == "by_customer" else "AP"
    out = {}
    for doc in (book.to_dict()["documents"] if book else []):
        if doc["kind"] != wanted or not start <= doc["posted_on"] <= end:
            continue
        total = Decimal(doc["total"])
        credits = sum((Decimal(a) for _i, a in doc["credits"]), Decimal("0"))
        paid = (sum((Decimal(p[1]) for p in doc["payments"]), Decimal("0"))
                - sum((Decimal(r[2]) for r in doc["refunds"]), Decimal("0")))
        out.setdefault(names.get(doc["party"], doc["party"]), []).append(
            {"id": doc["id"], "posted_on": doc["posted_on"], "total": f"{total:.2f}", "credits": f"{credits:.2f}",
             "paid": f"{paid:.2f}", "open": f"{total - credits - paid:.2f}"})
    for docs in out.values():
        docs.sort(key=lambda d: (d["posted_on"], d["id"]))
    return out


def report_documents_text(workspace, start, end, kind, name):
    """One customer's invoices (or one vendor's bills) from report_documents as lines of text, or ""."""
    docs = report_documents(workspace, start, end, kind).get(name.strip())
    if not docs:
        return ""
    return "\n".join(f"{d['posted_on']}  {d['id']}: total {d['total']}, credits {d['credits']}, paid {d['paid']}, "
                     f"open {d['open']}" for d in docs)


def post_document(workspace, doc_id, *, actor=None):
    """Post an invoice or bill to GnuCash. Refusals raise RecordError with nothing posted."""
    from aera import arap_posting
    from aera.party_book import RecordError
    _post_refusal_guard(workspace)
    _permit(workspace, "post")
    try:
        return arap_posting.post_document(workspace.service, workspace.path, doc_id, actor=actor or POST_ACTOR)
    except arap_posting.ArapPostingError as error:
        raise RecordError(str(error)) from None


def post_payment(workspace, doc_id, payment_id, *, actor=None):
    """Post one payment on a posted invoice or bill to GnuCash."""
    from aera import arap_posting
    from aera.party_book import RecordError
    _post_refusal_guard(workspace)
    _permit(workspace, "post")
    try:
        return arap_posting.post_payment(workspace.service, workspace.path, doc_id, payment_id,
                                         actor=actor or POST_ACTOR)
    except arap_posting.ArapPostingError as error:
        raise RecordError(str(error)) from None


def post_deposit(workspace, deposit_id, *, actor=None):
    """Post one customer deposit (bank, fee and receivable journal) to GnuCash. Refusals raise RecordError."""
    from aera import arap_posting
    from aera.party_book import RecordError
    _post_refusal_guard(workspace)
    _permit(workspace, "post")
    try:
        return arap_posting.post_deposit(workspace.service, workspace.path, deposit_id, actor=actor or POST_ACTOR)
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


def correct_deposit(workspace, deposit_id, command_id, reason, *, actor=None):
    """Reverse a needs-review deposit and record it on the gross basis. Refusals raise RecordError."""
    from aera import arap_posting as ap
    from aera import deposit_correction
    from aera.party_book import RecordError
    if workspace is None:
        raise RecordError("No company is open. Nothing was changed.")
    if workspace.demo:
        raise RecordError(DEMO_CORRECTION_REFUSAL)
    _permit(workspace, "post")
    try:
        return deposit_correction.correct_legacy_deposit(
            workspace.path, deposit_id, command_id, reason, True, service=workspace.service,
            actor=actor or POST_ACTOR)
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
    from aera import amounts
    from aera.budgets import BudgetBook, BudgetError
    from aera.company_records import update_group
    if workspace is None:
        raise BudgetError("No company is open. Nothing was saved.")
    _permit(workspace, "records")
    lines = {}
    for account, period, amount in rows:
        account, period = str(account).strip(), str(period).strip()
        try:
            value = Decimal(amounts.plain(amount))
        except (InvalidOperation, AttributeError):
            raise BudgetError(f"amount {amount!r} for {account} {period} is not a number") from None
        if (account, period) in lines:
            raise BudgetError(f"{account} {period} is listed twice")
        lines[(account, period)] = value
    named = {}
    for (account, period), value in lines.items():  # actuals are matched by account id
        identity = _budget_account(workspace, account)
        if (identity, period) in named:
            raise BudgetError(f"{account} {period} is listed twice")
        named[(identity, period)] = value
    lines = named

    def mutate(book):
        return book.save(name, lines, created_by=BUDGET_ACTOR, reason=reason)

    return update_group(CompanyStore(workspace.path), "budgets", BudgetBook, mutate)


def budget_account_labels(workspace):
    """{account id: what to show for it in a budget}: the name, or the id when two accounts share a name."""
    from collections import Counter
    from aera.ui import entry_service
    names = entry_service.account_names(workspace)
    used = Counter(name.lower() for name in names.values())
    return {identity: name if used[name.lower()] == 1 else identity for identity, name in names.items()}


def _budget_account(workspace, text):
    """The id of the one account with this name; anything else is kept as typed and flagged in the comparison."""
    from aera.ui import entry_service
    names = entry_service.account_names(workspace)
    if text in names:
        return text
    found = [identity for identity, name in names.items() if name.lower() == text.lower()]
    return found[0] if len(found) == 1 else text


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


def budget_rows_from_actuals(workspace, year, percent="0"):
    """Draft lines for the year after `year`: each income and expense account's monthly actuals, changed by
    percent, as (account, "YYYY-MM", amount text). Nothing is saved."""
    from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
    from aera.budgets import BudgetError
    if workspace is None:
        raise BudgetError("No company is open.")
    try:
        year = int(str(year).strip())
        factor = 1 + Decimal(str(percent).strip().rstrip("%").strip() or "0") / 100
    except (ValueError, InvalidOperation):
        raise BudgetError("Give the year as YYYY and the change as a percentage, such as 5 or -10.") from None
    if not factor.is_finite() or factor < 0:
        raise BudgetError("The change cannot be less than -100 percent.")
    types = company_types(workspace)[0]
    labels = budget_account_labels(workspace)
    rows = []
    for (account, period), amount in period_actuals(workspace).items():
        if period[:4] != str(year) or types.get(account) not in ("INCOME", "EXPENSE"):
            continue
        value = -amount if types[account] == "INCOME" else amount
        value = (value * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if value:
            rows.append((labels.get(account, account), f"{year + 1}{period[4:]}", str(value)))
    if not rows:
        raise BudgetError(f"There are no posted income or expense entries in {year}.")
    return sorted(rows, key=lambda row: (row[0].lower(), row[1]))


def _income_as_positive(row):
    """Income is a credit in the books; a budget compares it as money earned, however the budget was typed."""
    from dataclasses import replace
    from decimal import ROUND_HALF_UP, Decimal
    budget, actual = abs(row.budget), -row.actual
    variance = actual - budget
    percent = None if not budget else (variance * 100 / budget).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return replace(row, budget=budget, actual=actual, variance=variance, percent=percent)


def budget_variance(workspace, name, version=None):
    """(BudgetVersion, variance rows) for a saved budget; the latest version unless one is named. Actuals are
    income and expense (and any other budgeted account) in the budget's years; rows carry account names."""
    from dataclasses import replace
    from aera.budgets import variance_report
    book = budget_book(workspace)
    budget = book.latest(name) if version is None else book.get(name, version)
    actuals = period_actuals(workspace)
    if workspace is not None:
        types = company_types(workspace)[0]
        planned = {account for account, _period in budget.lines}
        years = {period[:4] for _account, period in budget.lines}
        actuals = {(a, p): v for (a, p), v in actuals.items()
                   if p[:4] in years and (a in planned or types.get(a) in ("INCOME", "EXPENSE"))}
        labels = budget_account_labels(workspace)
        used = {account for account, _period in period_actuals(workspace)}
        labels.update({a: f"{a} (not an account)" for a in planned if a not in labels and a not in used})
    else:
        labels = {}
    rows = variance_report(budget, actuals)
    if workspace is not None:
        rows = [_income_as_positive(r) if types.get(r.account) == "INCOME" else r for r in rows]
    rows = [replace(r, account=labels.get(r.account, r.account)) for r in rows]
    return budget, sorted(rows, key=lambda r: (r.account.lower(), r.period))


# --- backup and restore (aera.backup; restores always write a new file) ---

def backup_root(config_folder):
    """Folder that holds the timestamped backups, kept beside the app settings."""
    return Path(config_folder) / "backups"


def create_backup(workspace, root):
    """Copy the open company file into a new verified backup folder under root."""
    _permit(workspace, "backup")
    from aera.backup import backup_company
    if workspace is None:
        raise ValueError("No company is open. Nothing was backed up.")
    return backup_company(workspace.path, root)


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


# --- taxes (estimate only; aera.tax_estimate over the draft table in aera.tax_rules) ---

PERIODS = (("this_month", "This month"), ("last_month", "Last month"), ("this_quarter", "This quarter"),
           ("last_quarter", "Last quarter"), ("this_year_to_date", "This year to date"),
           ("this_year", "This year"), ("last_year", "Last year"))


def period_range(key, today=None, fiscal_start_month=1):
    """(start, end) ISO dates for a named report period. Quarters and years follow the company's fiscal year."""
    from datetime import timedelta
    today = today or date.today()

    def month(index):  # first day of the month counted as year * 12 + month - 1
        return date(index // 12, index % 12 + 1, 1)
    now = today.year * 12 + today.month - 1
    in_year = (today.month - fiscal_start_month) % 12
    year, quarter = now - in_year, now - in_year % 3
    spans = {"this_month": (now, 1), "last_month": (now - 1, 1), "this_quarter": (quarter, 3),
             "last_quarter": (quarter - 3, 3), "this_year_to_date": (year, 12), "this_year": (year, 12),
             "last_year": (year - 12, 12)}
    if key not in spans:
        raise ValueError("Choose a period from the list.")
    first, length = spans[key]
    last = today if key == "this_year_to_date" else month(first + length) - timedelta(days=1)
    return month(first).isoformat(), last.isoformat()


def company_period_range(workspace, key):
    fiscal = CompanyStore(workspace.path).read().metadata.get("fiscal_year_start_month", 1) if workspace else 1
    return period_range(key, fiscal_start_month=fiscal)


def default_tax_year(today=None):
    """This year, kept within the years there are tax tables for."""
    return min(max((today or date.today()).year, 2026), 2027)


def last_completed_quarter(today=None):
    """(year, quarter) of the quarter whose return is due next."""
    today = today or date.today()
    quarter = (today.month - 1) // 3
    year = today.year if quarter else today.year - 1
    return default_tax_year(date(year, 1, 1)), quarter or 4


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
    _permit(workspace, "payroll")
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
    from aera import list_status
    allowed = role_by_key(key).allowed_types
    closed = list_status.inactive(CompanyStore(workspace.path), "accounts")
    return [(i, n) for i, n, t in _payroll_chart_accounts(workspace) if t in allowed and i not in closed]


def create_payroll_accounts(workspace, actor=None):
    """Create the payroll role accounts that are not mapped yet. Native on a real company (needs the
    engine); controlled [DEMO] records on the demo. Returns the (role, account id) pairs created."""
    _permit(workspace, "payroll")
    from aera.payroll_accounts import PayrollAccountError, create_missing_accounts
    if workspace is None:
        raise PayrollAccountError("no company is open")
    if workspace.demo:
        return create_missing_accounts(None, workspace.path, actor=ACCOUNT_ACTOR, demo=True)
    if workspace.service is None:
        raise PayrollAccountError("no native engine is configured (AERA_GNUCASH_PYTHON); no accounts were created")
    return create_missing_accounts(workspace.service, workspace.path, actor=ACCOUNT_ACTOR)


def set_payroll_account(workspace, key, account_id, reason=""):
    """Map a payroll role to an existing account. Refused for the demo; a changed mapping needs a reason."""
    _permit(workspace, "payroll")
    from aera.payroll_accounts import PayrollAccountError, set_role
    if workspace is None:
        raise PayrollAccountError("no company is open")
    if workspace.demo:
        raise PayrollAccountError("demo payroll accounts cannot be remapped; set them up on a real company")
    set_role(CompanyStore(workspace.path), key, account_id, actor=ACCOUNT_ACTOR, reason=reason)


def clear_payroll_account(workspace, key, reason=""):
    """Unset a payroll role's mapping. Needs a reason; future postings of that role are then refused."""
    _permit(workspace, "payroll")
    from aera.payroll_accounts import PayrollAccountError, clear_role
    if workspace is None or workspace.demo:
        raise PayrollAccountError("payroll accounts can only be unset on a real company")
    clear_role(CompanyStore(workspace.path), key, actor=ACCOUNT_ACTOR, reason=reason)


def _taxora_payroll(workspace, year):
    """(totals of each pay run paid in the calendar year, None), or (None, why not). No employee details."""
    from aera import security
    try:
        _permit(workspace, "payroll")
    except security.AccessDenied:
        return None, "The person who made this export may not see payroll."
    fields = ("gross", "fica_wages", "income_tax", "state_income_tax", "ss_employee", "medicare_employee",
              "additional_medicare", "ss_employer", "medicare_employer", "futa_employer", "suta_employer",
              "employer_match", "employer_hsa", "net_pay")
    return [{"pay_run_id": run.run_id, "pay_date": run.pay_date.isoformat(), "status": run.status,
             "in_ledger": bool(run.native_transaction_id), "employees": len(run.results),
             **{f: str(sum((getattr(x, f) for x in run.results), Decimal("0"))) for f in fields}}
            for run in pay_runs(workspace) if run.pay_date.year == year and run.status != "void"], None


def _taxora_mileage(state, start, end):
    """Vehicles, the period's trips and the year's odometer rows, from the Mileage screen."""
    saved = state.get("mileage") or {}
    vehicles = [{"vehicle_id": v[0], "description": v[1]} for v in saved.get("vehicles", [])]
    trips = [{"trip_id": t[0], "vehicle_id": t[1], "date": t[2], "distance": t[3], "distance_unit": "mile",
              "purpose_category": t[4], "odometer_start": t[5], "odometer_end": t[6]}
             for t in saved.get("trips", []) if start <= t[2] <= end]
    years = [{"vehicle_id": y[0], "year": y[1], "odometer_start": y[2], "odometer_end": y[3],
              "rate_per_mile": y[4], "rate_source": y[5]} for y in saved.get("years", []) if y[1] == start[:4]]
    return vehicles, trips, years


def _taxora_owners(workspace, state, start, end):
    """Owners from the Owners screen with the year's contributions and draws, or (None, why)."""
    from aera.ui import worksheet_logic as wl
    rows = (state.get("owners") or {}).get("owners") or []
    if not rows:
        return None, "No owners, partners or shareholders are entered on the Owners screen."
    out = []
    for owner in wl.OwnersSheet(workspace).rows({"owners": rows}, start, end):
        if (owner["to"] and owner["to"] < start) or (owner["from"] and owner["from"] > end):
            continue  # held no share in the year
        out.append({"name": owner["name"], "kind": owner["kind"],
                    **{key.split()[0].lower() + "_percent": str(v) for key, v in owner["shares"].items()},
                    "held_from": owner["from"] or None, "held_to": owner["to"] or None,
                    "contributions": None if owner["contributions"] is None else str(owner["contributions"]),
                    "distributions": None if owner["draws"] is None else str(owner["draws"])})
    return out, None


def _taxora_vehicle_expenses(workspace, vehicles, start, end):
    """Expense lines tagged with a vehicle (a kind of tag named Vehicle), by vehicle and account, or (None, why)."""
    from aera.ui.report_view import posting_tags
    kinds = [k for k, name in tag_kinds(workspace) if str(name).strip().casefold() == "vehicle"]
    if not kinds:
        return None, ("Add a kind of tag named Vehicle and tag the expense lines with the vehicle ID to send "
                      "expenses by vehicle; until then see the expense accounts in the trial balance.")
    known = {}
    for v in vehicles:
        known[str(v["vehicle_id"]).casefold()] = v["vehicle_id"]
        known[str(v["description"]).casefold()] = v["vehicle_id"]
    types, names, _cash = company_types(workspace)
    totals = {}
    for posting in tagged_postings(workspace):
        if not start <= (posting.get("posted_on") or "") <= end:
            continue
        for line, (account, value) in enumerate(posting["splits"]):
            if types.get(account) != "EXPENSE":
                continue
            tags = posting_tags(posting, line)
            tag = next((tags[k] for k in kinds if tags.get(k)), None)
            if tag:
                vehicle = known.get(str(tag).strip().casefold(), str(tag).strip())
                key = (vehicle, account)
                totals[key] = totals.get(key, Decimal("0")) + Decimal(value)
    return [{"vehicle_id": vehicle, "account_id": account, "account_name": names.get(account, account),
             "amount": str(total), "known_vehicle": vehicle in known.values()}
            for (vehicle, account), total in sorted(totals.items())], None


def _taxora_dispositions(state, postings):
    """{asset id: date sold or scrapped, proceeds and book figures} for disposals still standing in the ledger."""
    from uuid import UUID, uuid5
    saved = state.get("book_depreciation") or {}
    dates = {p["command_id"]: p["posted_on"] for p in postings}
    out = {}
    for asset, command in (saved.get("disposed") or {}).items():
        if command in dates and str(uuid5(UUID(command), "reversal")) not in dates:
            facts = (saved.get("disposal_facts") or {}).get(command) or {}
            out[asset] = {"date": dates[command], "source_command_id": command,
                          **{k: facts.get(k) for k in ("proceeds", "book_depreciation", "book_gain_or_loss")}}
    return out


def unused_deposits(workspace, end):
    """Customer deposits received by end and not yet used on an invoice then. Cash-basis income leaves them out,
    because nothing says what they were for."""
    from aera.company_records import load_state
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    return sum((book.credit_open(c["id"], end) for c in (book.credit_sources("AR") if book else []) if c["deposit"]),
               Decimal("0"))


def taxora_year(workspace, tax_year):
    """(first, last) day of the company's tax year: the fiscal year that starts in tax_year."""
    from aera.periods import monthly_periods
    fiscal = CompanyStore(workspace.path).read().metadata.get("fiscal_year_start_month", 1)
    months = monthly_periods(tax_year, fiscal)
    return months[0].start, months[-1].end


def build_taxora_export(workspace, tax_year, accounting_basis, *, assets=None, period_start=None,
                        period_end=None, currency="USD", tax_type=None, groups=None):
    """Build a Taxora-compatible export payload for the open company. Returns a dict. Saved assets, mileage, pay
    run totals and the saved tax groups are included unless the caller passes its own."""
    from aera import __version__, arap_posting, book_reports
    from aera.ar_ap import ReceivablesBook
    from aera.company_records import load_state
    from aera.postings import read_postings
    from aera.taxora_export import build_export
    if workspace is None:
        raise ValueError("No company is open.")
    store = CompanyStore(workspace.path)
    postings = read_postings(store)
    types, names, _cash = company_types(workspace)
    first, last = taxora_year(workspace, tax_year)
    period_start, period_end = period_start or first, period_end or last
    snapshot, state = store.read(), load_state(store)
    reasons, entries = {"supporting_records": "Attachments stay in the Aera company file."}, None
    if accounting_basis == "cash":
        entries, missing = book_reports.cash_basis_entries(
            postings, state.get("receivables") or ReceivablesBook(), arap_posting.links_from_state(state), types)
        if missing:
            raise ValueError(f"{missing} paid invoice(s) or bill(s) are not posted to the ledger, so the cash basis "
                             "figures would be short. Post them, then export again.")
    vehicles, trips, mileage = _taxora_mileage(state, period_start, period_end)
    ownership, why = _taxora_owners(workspace, state, period_start, period_end)
    if why:
        reasons["ownership"] = why
    vehicle_costs, why = _taxora_vehicle_expenses(workspace, vehicles, period_start, period_end)
    if why:
        reasons["actual_vehicle_expenses"] = why
    payroll, reasons["payroll"] = _taxora_payroll(workspace, tax_year)
    return build_export(
        company_id=snapshot.metadata.get("company_id", ""),
        tax_year=tax_year,
        accounting_basis=accounting_basis,
        period_start=period_start,
        period_end=period_end,
        postings=postings,
        account_types=types,
        account_names=names,
        currency=currency,
        assets=list_assets(workspace) if assets is None else assets,
        dispositions=_taxora_dispositions(state, postings),
        vehicles=vehicles, trips=trips, mileage=mileage, payroll=payroll, ownership=ownership,
        actual_vehicle_expenses=vehicle_costs,
        section_reasons=reasons,
        basis_entries=entries,
        tax_mapping=read_tax_mapping(workspace) if groups is None else groups,
        tax_type=tax_type or read_taxora_type(workspace),
        source_revision=snapshot.generation,
        company_generation=snapshot.generation,
        aera_version=__version__,
    )


def read_taxora_type(workspace):
    """The return the saved tax groups are for, or None when no return was chosen."""
    from aera.company_records import load_state
    rows = (load_state(CompanyStore(workspace.path)).get("taxora_settings") or {}).get("settings") or []
    return rows[0][0] if rows and rows[0] and rows[0][0] else None


def suggested_tax_groups(workspace, tax_type):
    """{account id: group}: what is saved for this return, else a suggestion from the account's type and name."""
    from aera import taxora_groups
    from aera.reports import BALANCE_SHEET_SECTION
    types, names, _cash = company_types(workspace)
    saved = read_tax_mapping(workspace)
    return {a: saved[a] if saved.get(a) and taxora_groups.side(tax_type, saved[a])
            else taxora_groups.suggest(tax_type, names.get(a, a), BALANCE_SHEET_SECTION.get(kind, ""))
            for a, kind in types.items()}


def read_tax_mapping(workspace):
    """Saved tax mapping: {account_id: tax category or code}. Empty when none is saved."""
    from aera.company_records import load_state
    if workspace is None:
        return {}
    return dict(load_state(CompanyStore(workspace.path)).get("tax_mapping") or {})


def save_tax_mapping(workspace, mapping):
    """Save the account-to-tax mapping (records group "tax_mapping"). Values are text codes or categories."""
    from aera.company_records import update_group
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    _permit(workspace, "records")
    if not isinstance(mapping, dict):
        raise ValueError("Tax mapping must be an object of account id to tax category.")
    cleaned = {}
    for account_id, value in mapping.items():
        if not isinstance(account_id, str) or not account_id:
            raise ValueError("Tax mapping account ids must be non-empty text.")
        if value is not None and not isinstance(value, str):
            raise ValueError("Tax mapping values must be text or null.")
        if value:
            cleaned[account_id] = value.strip()
    return update_group(CompanyStore(workspace.path), "tax_mapping", dict, lambda _current: (cleaned, cleaned))


# --- assets and loans (saved in the company file's records; calculators live in aera.assets / aera.loans) ---

def list_assets(workspace):
    """Saved fixed assets of the open company, or [] when none are saved or no company is open."""
    from aera.assets import list_assets as _list
    if workspace is None:
        return []
    return _list(CompanyStore(workspace.path))


def save_asset(workspace, asset):
    from aera.assets import save_asset as _save
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    _permit(workspace, "records")
    return _save(CompanyStore(workspace.path), asset)


def delete_asset(workspace, asset_id):
    from aera.assets import delete_asset as _delete
    if workspace is None:
        raise ValueError("No company is open. Nothing was changed.")
    _permit(workspace, "records")
    return _delete(CompanyStore(workspace.path), asset_id)


def add_real_property(workspace, *, land_id, building_id, description, acquisition_date, placed_in_service,
                      total_cost, land_value, building_value, allocation_basis, business_use_pct="100"):
    """Save a property purchase as two assets: the building (depreciable) and the land (not depreciable),
    with the price shared in proportion to the land and building values on the allocation document."""
    from aera.assets import Asset, split_purchase_price
    if not isinstance(allocation_basis, str) or not allocation_basis.strip():
        raise ValueError("Say what the land and building values come from, such as the county assessment.")
    _permit(workspace, "records")
    saved = {a.asset_id for a in list_assets(workspace)}
    if land_id == building_id or land_id in saved or building_id in saved:
        raise ValueError("The land and the building each need a new asset ID.")
    land_cost, building_cost = split_purchase_price(total_cost, land_value, building_value)
    note = (f"price {Decimal(total_cost)} shared by {allocation_basis.strip()}: land {Decimal(land_value)}, "
            f"building {Decimal(building_value)}")
    building = Asset(building_id, f"{description} (building)", acquisition_date, placed_in_service, building_cost,
                     True, f"Building wears out in use; {note}", Decimal(business_use_pct))
    land = Asset(land_id, f"{description} (land)", acquisition_date, placed_in_service, land_cost, False,
                 f"Land is not depreciable (IRS Publication 946); {note}", Decimal(business_use_pct))
    save_asset(workspace, building)
    save_asset(workspace, land)
    return land, building


def record_market_value(workspace, asset_id, *, as_of, value, source, provider):
    """Keep one market value for an asset (information only: book and tax figures never change)."""
    from aera.company_records import update_group
    asset = next((a for a in list_assets(workspace) if a.asset_id == asset_id), None)
    if asset is None:
        raise ValueError("That asset is not in this company.")
    if date.fromisoformat(as_of) < date.fromisoformat(asset.acquisition_date):
        raise ValueError("A market value can't be dated before the asset was acquired.")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError("A market value must be zero or more.")
    if not all(isinstance(v, str) and v.strip() for v in (source, provider)):
        raise ValueError("Say where the market value came from.")
    _permit(workspace, "records")
    record = {"asset_id": asset_id, "as_of": as_of, "value": str(amount), "source": source.strip(),
              "provider": provider.strip()}

    def mutate(current):
        rows = [r for r in (current if isinstance(current, list) else [])
                if (r.get("asset_id"), r.get("as_of")) != (asset_id, as_of)]
        return rows + [record], record

    return update_group(CompanyStore(workspace.path), "asset_market_values", list, mutate)


def refresh_market_values(workspace, provider, on):
    """Ask a quote provider for each asset held on a date. provider has a name and quote(asset, on) that
    returns {"value", "source"} or None. Aera ships no live quote service; connecting one is the owner's choice."""
    name = getattr(provider, "name", None)
    if not isinstance(name, str) or not callable(getattr(provider, "quote", None)):
        raise ValueError("A quote provider needs a name and a quote method.")
    _permit(workspace, "records")
    recorded, missing = [], []
    for asset in list_assets(workspace):
        if asset.acquisition_date > on:
            continue
        quote = provider.quote(asset, on)
        if quote is None:
            missing.append(asset.asset_id)
            continue
        recorded.append(record_market_value(workspace, asset.asset_id, as_of=on, value=str(quote["value"]),
                                            source=quote["source"], provider=name))
    return {"recorded": recorded, "no_quote": missing}


def market_value_report(workspace, on):
    """Each asset held on a date: its cost basis and its latest market value on or before that date."""
    from aera.company_records import load_state
    values = load_state(CompanyStore(workspace.path)).get("asset_market_values") or []
    rows = []
    for asset in list_assets(workspace):
        if asset.acquisition_date > on:
            continue
        latest = max((v for v in values if v["asset_id"] == asset.asset_id and v["as_of"] <= on),
                     key=lambda v: v["as_of"], default=None)
        rows.append({"asset_id": asset.asset_id, "description": asset.description, "cost_basis": asset.cost_basis,
                     "market_value": Decimal(latest["value"]) if latest else None,
                     "as_of": latest["as_of"] if latest else None, "source": latest["source"] if latest else None})
    return rows


def list_tax_attributes(workspace):
    """How each saved asset is depreciated on each jurisdiction's return."""
    from aera.tax_depreciation import list_tax_attributes as _list
    if workspace is None:
        return []
    return _list(CompanyStore(workspace.path))


def save_tax_attribute(workspace, attribute):
    """Save one asset's tax depreciation choices for one jurisdiction (replaces the earlier one)."""
    from aera.tax_depreciation import save_tax_attribute as _save
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    _permit(workspace, "records")
    if not any(a.asset_id == attribute.asset_id for a in list_assets(workspace)):
        raise ValueError("That asset is not in this company.")
    return _save(CompanyStore(workspace.path), attribute)


def delete_tax_attribute(workspace, asset_id, jurisdiction):
    from aera.tax_depreciation import delete_tax_attribute as _delete
    if workspace is None:
        raise ValueError("No company is open. Nothing was changed.")
    _permit(workspace, "records")
    return _delete(CompanyStore(workspace.path), asset_id, jurisdiction)


def tax_depreciation_report(workspace, tax_year, jurisdiction):
    """The tax-ready depreciation report for one year and jurisdiction: each line with its amount
    (or MISSING and why), its source, and the total. Nothing here posts to the books."""
    from aera.tax_depreciation import tax_depreciation_lines, tax_ready_report
    return tax_ready_report(tax_depreciation_lines(list_assets(workspace), list_tax_attributes(workspace),
                                                   tax_year, jurisdiction))


# --- leases (aera.lease_accounting): terms and history saved in the company file, journals posted once ---

LEASE_ROLE_KINDS = {"right_of_use": ("ASSET",), "liability": ("LIABILITY",),
                    "cash": ("BANK", "CASH", "CREDIT"), "expense": ("EXPENSE",),
                    "gain": ("INCOME",), "loss": ("EXPENSE",)}


def list_leases(workspace):
    from aera.company_records import load_state
    from aera.lease_accounting import LeaseAccounting
    if workspace is None:
        return []
    return [LeaseAccounting.from_payload(row)
            for row in (load_state(CompanyStore(workspace.path)).get("leases") or [])]


def _lease(workspace, lease_id):
    lease = next((l for l in list_leases(workspace) if l.lease_id == lease_id), None)
    if lease is None:
        raise ValueError("That lease is not in this company.")
    return lease


def _save_lease(workspace, lease, *, new=False):
    _permit(workspace, "records")
    from aera.company_records import update_group

    def mutate(current):
        rows = list(current) if isinstance(current, list) else []
        index = next((i for i, row in enumerate(rows) if row.get("lease_id") == lease.lease_id), None)
        if new and index is not None:
            raise ValueError("A lease with that ID is already saved.")
        if not new and index is None:
            raise ValueError("That lease is not in this company.")
        if index is None:
            rows.append(lease.to_payload())
        else:
            rows[index] = lease.to_payload()
        return rows, lease

    return update_group(CompanyStore(workspace.path), "leases", list, mutate)


def save_new_lease(workspace, lease):
    """Save a lease's terms (an aera.lease_accounting.LeaseAccounting). The ID must be new."""
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    return _save_lease(workspace, lease, new=True)


def _lease_posted(workspace, lease):
    from aera.ui import book_links
    candidates = ["commencement", "termination"] + [f"{kind}:{row['period']}" for row in lease.schedule()["periods"]
                                                    for kind in ("payment", "cost")]
    candidates += [f"remeasurement:{m['period']}" for m in lease.schedule()["measurements"][1:]]
    return [j for j in candidates if book_links.already_posted(workspace, f"lease:{lease.lease_id}:{j}")]


def lease_schedule(workspace, lease_id):
    """Each month of a saved lease: due date, payment, interest, lease cost, closing balances, whether the
    payment was recorded, and whether its payment and cost journals are in the books."""
    lease = _lease(workspace, lease_id)
    posted = set(_lease_posted(workspace, lease))
    paid = {row["period"]: row for row in lease.reconcile_payments(date(9999, 12, 31))["payments"]}
    return [{**dict(row), "paid_on": paid[row["period"]]["paid_on"] if row["period"] in paid else None,
             "payment_posted": f"payment:{row['period']}" in posted, "cost_posted": f"cost:{row['period']}" in posted}
            for row in lease.schedule()["periods"]]


def record_lease_payment(workspace, lease_id, period, *, paid_on, amount, source_id):
    """Record a month's rent as paid. It must match the terms (otherwise record a modification)."""
    lease = _lease(workspace, lease_id)
    result = lease.record_payment(period, paid_on=date.fromisoformat(paid_on), amount=amount, source_id=source_id)
    _save_lease(workspace, lease)
    return result


def modify_lease(workspace, lease_id, *, effective_period, payments, annual_rate_percent, source_id, reason,
                 approved_by):
    """Change the remaining payments from a month on; the liability is remeasured. Refused when later
    months already have journals in the books."""
    lease = _lease(workspace, lease_id)
    result = lease.modify(effective_period=effective_period, payments=payments,
                          annual_rate_percent=annual_rate_percent, source_id=source_id, reason=reason,
                          approved_by=approved_by, posted=_lease_posted(workspace, lease))
    _save_lease(workspace, lease)
    return result


def terminate_lease(workspace, lease_id, *, after_period, penalty, source_id, reason):
    lease = _lease(workspace, lease_id)
    result = lease.terminate(after_period=after_period, penalty=penalty, source_id=source_id, reason=reason,
                             posted=_lease_posted(workspace, lease))
    _save_lease(workspace, lease)
    return result


def post_lease_entry(workspace, lease_id, journal_id, accounts):
    """Post one lease journal once: commencement, remeasurement:N, payment:N, cost:N or termination.
    accounts maps each role the journal uses (right_of_use, liability, cash, expense, gain, loss) to an
    account of a suitable kind. Principal reduces the lease liability; only the lease cost is expense."""
    _permit(workspace, "post")
    from aera.ui import book_links
    lease = _lease(workspace, lease_id)
    posted_on, lines = lease.journal(journal_id)
    types = read_accounts(workspace)["types"]
    entry = []
    for role, value in lines:
        account = accounts.get(role)
        kinds = LEASE_ROLE_KINDS[role]
        if types.get(account) not in kinds:
            raise ValueError(f"Choose the {role.replace('_', '-')} account "
                             f"({' or '.join(k.lower() for k in kinds)}).")
        entry.append((account, value, role.replace("_", "-")))
    book_links.post_lines_once(workspace, f"lease:{lease.lease_id}:{journal_id}", posted_on.isoformat(),
                               f"Lease {lease.lease_id}: {journal_id}", entry)


def lease_tie_out(workspace, lease_id, through_period, *, liability_account, right_of_use_account):
    """Schedule, posted journals and ledger balances after a month, side by side."""
    lease = _lease(workspace, lease_id)
    balances = {liability_account: Decimal(0), right_of_use_account: Decimal(0)}
    for posting in read_accounts(workspace)["postings"]:
        for account, value in posting["splits"]:
            if account in balances:
                balances[account] += Decimal(value)
    return lease.reconcile_ledger(through_period, posted=_lease_posted(workspace, lease),
                                  ledger_liability=-balances[liability_account],
                                  ledger_right_of_use=balances[right_of_use_account])


def list_loans(workspace):
    """Saved loan records of the open company, or [] when none are saved or no company is open."""
    from aera.loans import list_loans as _list
    if workspace is None:
        return []
    return _list(CompanyStore(workspace.path))


def save_loan(workspace, loan):
    from aera.loans import save_loan as _save
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    _permit(workspace, "records")
    return _save(CompanyStore(workspace.path), loan)


def _loan(workspace, loan_id):
    loan = next((l for l in list_loans(workspace) if l.loan_id == loan_id), None)
    if loan is None:
        raise ValueError("That loan is not in this company.")
    return loan


def loan_schedule(workspace, loan_id):
    """Each payment of a saved loan with its due date and whether it is already in the books."""
    from aera.ui import book_links
    loan = _loan(workspace, loan_id)
    return [{"number": r.period, "due": loan.due(r.period), "payment": r.payment, "interest": r.interest,
             "principal": r.principal, "balance": r.closing_balance,
             "posted": book_links.already_posted(workspace, f"loan:{loan_id}:{r.period}")} for r in loan.schedule()]


def _second_person(workspace, loan_id, number):
    """Refuse a loan payment that needs another person's approval and does not have it."""
    from aera import security
    saved = load_state_of(workspace).get("loan_approvals") or {}
    setting = saved.get("setting") or []
    if not setting or str(setting[0][0]).strip().lower() != "yes":
        return
    who = security.permit(workspace.path, "post")
    approvers = {r[2] for r in saved.get("approvals", []) if str(r[0]) == loan_id and str(r[1]) == str(number)}
    if not who or not approvers - {who}:
        raise ValueError(f"Payment {number} of loan {loan_id} needs approval from a second person first "
                         "(Loan payment approval).")


def post_loan_payment(workspace, loan_id, number, *, loan_account, interest_account, paid_from, posted_on,
                      fees="0", fee_account=None, escrow="0", escrow_account=None, _key_suffix=""):
    """Record one scheduled payment, split between the loan and its interest, plus any fees (an expense)
    and escrow (an asset) paid with it. Principal always reduces the loan. Each payment posts once."""
    _permit(workspace, "post")
    from aera.ui import book_links
    loan = _loan(workspace, loan_id)
    row = next((r for r in loan.schedule() if r.period == number), None)
    if row is None:
        raise ValueError("That payment is not in the loan's schedule.")
    _second_person(workspace, loan_id, number)
    fees, escrow = Decimal(fees), Decimal(escrow)
    if not fees.is_finite() or not escrow.is_finite() or fees < 0 or escrow < 0:
        raise ValueError("Fees and escrow must be zero or more.")
    types = read_accounts(workspace)["types"]
    checks = [(loan_account, ("LIABILITY",), "loan account"), (interest_account, ("EXPENSE",), "interest account"),
              (paid_from, ("BANK", "CASH", "CREDIT", "ASSET"), "account it was paid from")]
    if fees:
        checks.append((fee_account, ("EXPENSE",), "fee account"))
    if escrow:
        checks.append((escrow_account, ("ASSET",), "escrow account"))
    for account, kinds, label in checks:
        if types.get(account) not in kinds:
            raise ValueError(f"Choose the {label} ({' or '.join(k.lower() for k in kinds)}).")
    lines = [(loan_account, row.principal, "Principal"), (interest_account, row.interest, "Interest"),
             (fee_account, fees, "Fees"), (escrow_account, escrow, "Escrow"),
             (paid_from, -(row.payment + fees + escrow), "")]
    book_links.post_lines_once(workspace, f"loan:{loan_id}:{number}", posted_on,
                               f"{loan.name}: payment {number} of {loan.periods}{_key_suffix}",
                               [l for l in lines if l[1]])


def reconcile_loan_statement(workspace, loan_id, number, *, interest, principal, ending_balance=None,
                             statement_date, source):
    """Tie one lender statement line to the schedule and keep the result. Differences are statement minus
    schedule; a difference usually means a rate change, a late payment or fees the loan record lacks."""
    from aera.company_records import update_group
    from aera.loans import reconcile_statement
    _permit(workspace, "records")
    loan = _loan(workspace, loan_id)
    rows = loan.schedule()
    result = reconcile_statement(rows, number, Decimal(interest), Decimal(principal))
    differences = {key: str(value) for key, value in result.differences.items()}
    if ending_balance is not None and Decimal(ending_balance) != rows[number - 1].closing_balance:
        differences["ending_balance"] = str(Decimal(ending_balance) - rows[number - 1].closing_balance)
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Say where the statement figures came from.")
    date.fromisoformat(statement_date)
    record = {"loan_id": loan_id, "number": number, "statement_date": statement_date, "source": source.strip(),
              "interest": str(Decimal(interest)), "principal": str(Decimal(principal)),
              "ending_balance": None if ending_balance is None else str(Decimal(ending_balance)),
              "differences": differences, "matched": not differences}

    def mutate(current):
        return (list(current) if isinstance(current, list) else []) + [record], record

    return update_group(CompanyStore(workspace.path), "loan_statements", list, mutate)


def loan_statements(workspace, loan_id):
    from aera.company_records import load_state
    return [r for r in (load_state(CompanyStore(workspace.path)).get("loan_statements") or [])
            if r.get("loan_id") == loan_id]


def approve_loan_split_rule(workspace, loan_id, *, amount, fees="0", escrow="0", approved_by, source):
    """Approve splitting bank payments of exactly this amount on this loan without review: the next payment
    not yet in the books, plus these fees and escrow. Any other amount is suggested for review instead."""
    from aera.company_records import update_group
    _permit(workspace, "records")
    loan = _loan(workspace, loan_id)
    if not all(isinstance(v, str) and v.strip() for v in (approved_by, source)):
        raise ValueError("An automatic split needs who approved it and its source.")
    values = {"amount": Decimal(amount), "fees": Decimal(fees), "escrow": Decimal(escrow)}
    if any(not v.is_finite() or v < 0 for v in values.values()) or values["amount"] <= values["fees"] + values["escrow"]:
        raise ValueError("The amount must cover more than the fees and escrow.")
    rule = {"loan_id": loan.loan_id, **{k: str(v) for k, v in values.items()}, "approved_by": approved_by.strip(),
            "source": source.strip()}

    def mutate(current):
        rows = [r for r in (current if isinstance(current, list) else []) if r.get("loan_id") != loan.loan_id]
        return rows + [rule], rule

    return update_group(CompanyStore(workspace.path), "loan_split_rules", list, mutate)


def split_imported_loan_payment(workspace, loan_id, *, amount, posted_on, loan_account, interest_account,
                                paid_from, fee_account=None, escrow_account=None):
    """Split a bank payment to a loan. With an approved rule for exactly this amount, the next payment not yet
    in the books is posted (principal, interest, fees, escrow) and {"status": "posted"} is returned.
    Otherwise nothing is posted and the suggested split comes back with {"status": "needs_review"}."""
    from aera.company_records import load_state
    from aera.loan_split_plan import plan_import_split
    _permit(workspace, "post")
    loan = _loan(workspace, loan_id)
    schedule = loan_schedule(workspace, loan_id)
    waiting = next((row for row in schedule if not row["posted"]), None)
    if waiting is None:
        return {"status": "needs_review", "reason": "Every scheduled payment is already in the books."}
    rule = next((r for r in (load_state(CompanyStore(workspace.path)).get("loan_split_rules") or [])
                 if r.get("loan_id") == loan_id), None)
    paid = Decimal(amount)
    fees, escrow = (Decimal(rule["fees"]), Decimal(rule["escrow"])) if rule else (Decimal(0), Decimal(0))
    expected = waiting["payment"] + fees + escrow
    if rule is None or paid != Decimal(rule["amount"]) or paid != expected:
        suggestion = plan_import_split(loan.schedule(), waiting["number"], fees, escrow, "suggested")
        reason = ("No automatic split is approved for this loan." if rule is None else
                  f"The bank amount {paid} differs from the approved {rule['amount']}." if paid != Decimal(rule["amount"])
                  else f"Payment {waiting['number']} with the approved fees and escrow is {expected}, not {paid}.")
        return {"status": "needs_review", "reason": reason, "number": waiting["number"],
                "suggestion": {"interest": suggestion.interest, "principal": suggestion.principal,
                               "fees": suggestion.fees, "escrow": suggestion.escrow}}
    post_loan_payment(workspace, loan_id, waiting["number"], loan_account=loan_account,
                      interest_account=interest_account, paid_from=paid_from, posted_on=posted_on,
                      fees=fees, fee_account=fee_account, escrow=escrow, escrow_account=escrow_account,
                      _key_suffix=" (approved automatic split)")
    return {"status": "posted", "number": waiting["number"], "interest": waiting["interest"],
            "principal": waiting["principal"], "fees": fees, "escrow": escrow}


def delete_loan(workspace, loan_id):
    from aera.loans import delete_loan as _delete
    if workspace is None:
        raise ValueError("No company is open. Nothing was changed.")
    _permit(workspace, "records")
    return _delete(CompanyStore(workspace.path), loan_id)


# --- attachments saved in the company file (records group "attachments") -----------------------------

def list_attachments(workspace, transaction_id=None):
    from aera.attachment_store import list_attachments as _list
    if workspace is None:
        return []
    return _list(CompanyStore(workspace.path), transaction_id)


def add_attachment(workspace, transaction_id, file_name, data, added_by="aera-ui"):
    from aera.attachment_store import add_attachment as _add
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    _permit(workspace, "records")
    return _add(CompanyStore(workspace.path), transaction_id, file_name, data, added_by=added_by)


def read_attachment(workspace, attachment_id):
    from aera.attachment_store import read_attachment as _read
    if workspace is None:
        raise ValueError("No company is open.")
    return _read(CompanyStore(workspace.path), attachment_id)


def delete_attachment(workspace, attachment_id):
    from aera.attachment_store import delete_attachment as _delete
    if workspace is None:
        raise ValueError("No company is open. Nothing was changed.")
    _permit(workspace, "records")
    return _delete(CompanyStore(workspace.path), attachment_id)


# --- Taxora round trip: import approved financial-book adjustment proposals -------------------------

def read_taxora_adjustments(workspace, content):
    """(proposals, what they would post in plain words) from a file's text or bytes. Nothing is posted."""
    import json
    from aera.taxora_import import TaxoraImportError, validate_proposal
    try:
        found = json.loads(content)
    except ValueError:
        raise TaxoraImportError("This is not a Taxora adjustments file.") from None
    if isinstance(found, dict):
        found = found.get("proposals", [found])
    if not isinstance(found, list) or not found:
        raise TaxoraImportError("The file has no adjustments in it.")
    company_id = CompanyStore(workspace.path).read().metadata["company_id"]
    _types, names, _cash = company_types(workspace)
    parts = []
    for proposal in found:
        command = validate_proposal(proposal, company_id)
        lines = ", ".join(f"{names.get(s.account_id, s.account_id)} {'credit' if s.value.startswith('-') else 'debit'} "
                          f"{s.value.lstrip('-')}" for s in command.splits)
        parts.append(f"{command.posted_on} {command.description}: {lines}. Reason: {proposal['reason'].strip()}")
    return found, "\n".join(parts)


def import_taxora_adjustments(workspace, proposals, *, actor, approved=False):
    """Post approved Taxora adjustment proposals through the common posting boundary. Needs the
    native engine on a real company."""
    from aera.taxora_import import TaxoraImportError, book_sha256, import_adjustments
    if workspace is None:
        raise TaxoraImportError("No company is open. Nothing was posted.")
    if workspace.demo:
        raise TaxoraImportError("[DEMO] Demo companies do not post adjustments. Nothing was posted.")
    _permit(workspace, "post")
    if workspace.service is None:
        raise TaxoraImportError("Posting adjustments needs the native GnuCash engine (AERA_GNUCASH_PYTHON).")
    types, _names, _cash = company_types(workspace)
    return import_adjustments(workspace.service, workspace.path, proposals, actor=actor, approved=approved,
                              hash_books=lambda postings: book_sha256(postings, types))


# --- scheduled external backups with rotation (records group "backup_schedule") ----------------------

def read_backup_schedule(workspace):
    from aera.backup_schedule import read_schedule
    if workspace is None:
        return {}
    return read_schedule(CompanyStore(workspace.path))


def save_backup_schedule(workspace, external_folder, keep=30, interval_days=7):
    _permit(workspace, "backup")
    from aera.backup_schedule import save_schedule
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    return save_schedule(CompanyStore(workspace.path), external_folder, keep=keep, interval_days=interval_days)


def run_backup_schedule(workspace, *, force=False, now=None):
    _permit(workspace, "backup")
    from aera.backup_schedule import run_due_backup
    if workspace is None:
        raise ValueError("No company is open.")
    return run_due_backup(CompanyStore(workspace.path), now=now, force=force)


# --- optional local AI (proposals only; nothing is posted) -------------------------------------------

def ai_settings(workspace):
    """The company's model server {url, model}, or {} to use AERA_OLLAMA_URL."""
    from aera.company_records import load_state
    saved = load_state(CompanyStore(workspace.path)).get("ai_settings") or {}
    return {"url": saved["url"], "model": saved.get("model", "")} if saved.get("url") else {}


def save_ai_settings(workspace, url, model):
    """Keep the company's model server. Any http or https address is allowed (an admin's choice); an empty
    address goes back to AERA_OLLAMA_URL."""
    _permit(workspace, "users")
    from urllib.parse import urlparse
    from aera.company_records import update_group
    url, model = str(url or "").strip(), str(model or "").strip()
    if url and (urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc):
        raise ValueError("Enter an http or https server address.")
    if url and not model:
        raise ValueError("Enter the model name.")
    data = {"url": url, "model": model} if url else {}
    update_group(CompanyStore(workspace.path), "ai_settings", dict, lambda _c: (data, data))
    return data


def ai_categorize(workspace, lines, *, use_llm=True, llm=None):
    """Suggest accounts for bank lines. Returns a reviewable proposal; nothing is posted."""
    from aera.ai_service import categorize_bank_lines
    if workspace is None:
        raise ValueError("No company is open.")
    types, names, _cash = company_types(workspace)
    accounts = [{"account_id": aid, "name": names.get(aid, aid), "account_type": types[aid]}
                for aid in sorted(types)]
    return categorize_bank_lines(lines, accounts, use_llm=use_llm, llm=llm, server=ai_settings(workspace))


def ai_ask(workspace, question, *, use_llm=True, llm=None):
    """Ask the bookkeeper assistant. Context carries counts only, no invented balances."""
    from aera.ai_service import ask_bookkeeper
    from aera.postings import read_postings
    if workspace is None:
        raise ValueError("No company is open.")
    postings = read_postings(CompanyStore(workspace.path))
    context = {"company": workspace.name, "postings_count": len(postings),
               "latest_posting_date": max((p["posted_on"] for p in postings), default=None)}
    return ask_bookkeeper(question, context, use_llm=use_llm, llm=llm, server=ai_settings(workspace))


# --- external benchmark records (records group "benchmarks") -----------------------------------------

def list_benchmarks(workspace):
    from aera.benchmark_store import list_benchmarks as _list
    if workspace is None:
        return []
    return _list(CompanyStore(workspace.path))


def save_benchmark(workspace, record):
    from aera.benchmark_store import save_benchmark as _save
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    _permit(workspace, "records")
    return _save(CompanyStore(workspace.path), record)


def delete_benchmark(workspace, metric, as_of):
    from aera.benchmark_store import delete_benchmark as _delete
    if workspace is None:
        raise ValueError("No company is open. Nothing was changed.")
    _permit(workspace, "records")
    return _delete(CompanyStore(workspace.path), metric, as_of)


def compare_benchmark(workspace, metric, company_value):
    from aera.benchmark_store import compare_metric
    if workspace is None:
        raise ValueError("No company is open.")
    return compare_metric(CompanyStore(workspace.path), metric, company_value)


# --- company password change (re-encrypt an encrypted company) ---------------------------------------

def change_company_password(workspace, new_password):
    _permit(workspace, "users")
    if workspace is None:
        raise ValueError("No company is open.")
    return CompanyStore(workspace.path).rekey(new_password)


# --- web / Android parity helpers: payroll, banking, tasks, budgets variance, backups ---------------

def pay_runs_payload(workspace):
    """Saved pay runs as plain dictionaries for the web and Android clients."""
    _permit(workspace, "payroll")
    rows = []
    for run in pay_runs(workspace):
        rows.append({
            "run_id": run.run_id,
            "pay_date": run.pay_date.isoformat() if hasattr(run.pay_date, "isoformat") else str(run.pay_date),
            "year": run.year, "preparer": run.preparer, "status": run.status, "approver": run.approver,
            "journal_status": getattr(run, "journal_status", "pending native"),
            "native_transaction_id": getattr(run, "native_transaction_id", ""),
            "employees": len(getattr(run, "results", ()) or ()),
        })
    return rows


def banking_state(workspace):
    """Saved bank-feed lines plus the reconciliation change warning. No write."""
    from aera import bank_review
    if workspace is None:
        return {"book": None, "watch": None}
    store = CompanyStore(workspace.path)
    book = bank_review.read_book(store)
    watch = None
    if book is not None and book.bank_account_id is not None:
        found = bank_review.reconciliation_watch(store, as_of=date.today().isoformat())
        if found is not None:
            watch = {"problem": found.problem, "last_reconciled_on": found.last_reconciled_on,
                     "reconciled_changes": len(found.reconciled_changes), "changes": len(found.changes)}
    return {"book": book.to_dict() if book is not None else None, "watch": watch}


def import_bank_file(workspace, data, filename, *, bank_account_id="", fmt=None, granted_by="", mapping=None,
                     reverse=None):
    """Import a bank statement file (OFX, QIF, CSV, or PDF with mapping {"year"}) as saved bank lines. Writes
    records only; a PDF statement is kept as an attachment and each line remembers its page.
    reverse: True or False flips or keeps the amounts and is remembered for the account; None uses that."""
    from aera import bank_file_import, bank_review
    _permit(workspace, "records")
    if workspace is None:
        raise bank_file_import.BankFileError("No company is open. Nothing was imported.")
    store = CompanyStore(workspace.path)
    if not bank_account_id:
        book = bank_review.read_book(store)
        bank_account_id = (book.bank_account_id if book is not None else "") or ""
    if not bank_account_id:
        raise bank_file_import.BankFileError("Choose the bank account for this feed first. Nothing was imported.")
    if not granted_by:
        raise bank_file_import.BankFileError("The import needs an owner name for consent. Nothing was imported.")
    from aera.imports import ColumnMapping
    fmt = fmt or bank_file_import.resolve_format(data, filename)
    if isinstance(mapping, dict) and fmt != "pdf":  # a PDF's mapping is {"year": ...}
        mapping = ColumnMapping.from_dict(mapping)
    if fmt == "csv" and mapping is None:
        mapping = bank_file_import.saved_mapping(store, bank_account_id)
    if reverse is not None:
        from aera import list_status
        bank_file_import.parse_file(data, fmt, mapping)  # a refused file changes nothing, not even the choice
        list_status.remember_reversed_import(store, bank_account_id, reverse)
    counts = bank_file_import.import_bank_file(store, data=data, fmt=fmt, bank_account_id=bank_account_id,
                                               granted_by=granted_by, mapping=mapping)
    if fmt == "csv" and mapping is not None:
        bank_file_import.save_mapping(store, bank_account_id, mapping)
    return counts


def read_receipt(data, file_name):
    """Proposed vendor, date and total from a receipt picture or PDF, with how sure the reading is. Nothing is
    saved or posted; check every field."""
    from aera import ocr
    if not data:
        raise ocr.OcrError("The file is empty.")
    if bytes(data[:5]) == b"%PDF-":
        pages = ocr.pdf_pages(bytes(data))
        text = "\n".join(p["text"] for p in pages)
        confidence = min((p["confidence"] for p in pages), default=0.0)
    else:
        text, confidence = ocr.image_text(bytes(data))
    return dict(ocr.receipt_fields(text, confidence), text=text)


def bank_line_source(workspace, provider_id):
    """The kept PDF statement and page behind a bank line, or None."""
    from aera import bank_file_import
    return bank_file_import.line_source(CompanyStore(workspace.path), provider_id)


def list_bank_imports(workspace):
    """Each imported bank file: when, by whom, its SHA-256, the lines it added and any reversal."""
    from aera.company_records import load_state
    if workspace is None:
        return []
    return list(load_state(CompanyStore(workspace.path)).get("bank_imports") or [])


def reverse_bank_import(workspace, import_id, *, reversal_date, reason, actor):
    """Reverse every entry posted from one imported file, dated reversal_date, with a reason."""
    from aera import bank_review
    if workspace is None:
        raise bank_review.BankReviewError("No company is open. Nothing was reversed.")
    require(workspace, "post")
    date.fromisoformat(reversal_date)
    return bank_review.reverse_import(CompanyStore(workspace.path), workspace.service, import_id,
                                      reversal_date=reversal_date, reason=reason, actor=actor)


def bank_split_loan_payment(workspace, provider_id, loan_id, *, loan_account, interest_account, fee_account=None,
                            escrow_account=None):
    """From bank review: split an imported payment to a loan. With an approved split rule for exactly this amount,
    the loan's next payment is posted from the feed's bank account on the line's date and the line is matched to it.
    Otherwise nothing changes and the suggested split comes back for review."""
    from aera import bank_review
    _permit(workspace, "post")
    if workspace is None:
        raise bank_review.BankReviewError("No company is open. Nothing was posted.")
    book = bank_review.read_book(CompanyStore(workspace.path))
    line = next((l for l in (book.lines if book else ()) if l.provider_id == provider_id), None)
    if line is None:
        raise bank_review.BankReviewError("That bank line is not saved. Nothing was posted.")
    if line.status not in ("unmatched", "categorised"):
        raise bank_review.BankReviewError(f"That line is already {line.status}. Nothing was posted.")
    if line.amount >= 0:
        raise bank_review.BankReviewError("A loan payment is money leaving the account; this line is money in.")
    loan = _loan(workspace, loan_id)
    result = split_imported_loan_payment(workspace, loan_id, amount=format(-line.amount, "f"), posted_on=line.date,
                                         loan_account=loan_account, interest_account=interest_account,
                                         paid_from=book.bank_account_id, fee_account=fee_account,
                                         escrow_account=escrow_account)
    if result["status"] == "posted":
        description = f"{loan.name}: payment {result['number']} of {loan.periods} (approved automatic split)"
        entry = next(p for p in reversed(read_accounts(workspace)["postings"])
                     if p["description"] == description and p["posted_on"] == line.date)
        bank_match(workspace, provider_id, entry["command_id"])
    return result


def bank_categorise(workspace, provider_id, account_id):
    from aera import bank_review
    _permit(workspace, "records")
    if workspace is None:
        raise bank_review.BankReviewError("No company is open. Nothing was changed.")
    from aera.ui import entry_service
    entry_service.refuse_inactive(workspace, [account_id])
    types, _names, _cash = company_types(workspace)
    bank_review.categorise(CompanyStore(workspace.path), provider_id, account_id, set(types))


def bank_match(workspace, provider_id, command_id):
    from aera import bank_review
    _permit(workspace, "records")
    if workspace is None:
        raise bank_review.BankReviewError("No company is open. Nothing was changed.")
    bank_review.match(CompanyStore(workspace.path), provider_id, command_id)


def bank_post(workspace, provider_id, *, actor):
    from aera import bank_review
    _permit(workspace, "post")
    if workspace is None:
        raise bank_review.BankReviewError("No company is open. Nothing was posted.")
    from aera.ui import entry_service
    book = bank_review.read_book(CompanyStore(workspace.path))
    if book is not None:
        entry_service.refuse_inactive(workspace, [line.category_account_id for line in book.lines
                                                  if line.provider_id == provider_id])
    return bank_review.post_line(CompanyStore(workspace.path), workspace.service, provider_id, actor=actor)


def _preview_payload(preview):
    from aera import bank_review
    balance = preview.balance
    return {
        "account_id": preview.account_id, "statement_date": preview.statement_date,
        "last_reconciled_on": preview.last_reconciled_on, "beginning": str(preview.beginning),
        "ending": str(preview.ending), "adjusted_beginning": str(balance.adjusted),
        "reconciled_changes": str(balance.adjustment), "cleared_ids": list(preview.cleared_ids),
        "difference": str(preview.difference), "balanced": preview.balanced,
        "review": bank_review.review_text(preview),
    }


def bank_reconcile_preview(workspace, statement_date, beginning, ending):
    """Compute the preview only. Returns (payload, preview); the preview is needed for confirmation."""
    from aera import bank_review
    if workspace is None:
        raise bank_review.BankReviewError("No company is open.")
    preview = bank_review.reconciliation_preview(CompanyStore(workspace.path), statement_date=statement_date,
                                                 beginning=beginning, ending=ending)
    return _preview_payload(preview), preview


def bank_reconcile(workspace, statement_date, beginning, ending, *, confirmed, actor):
    """Save a reconciliation after an explicit matching preview. Real companies write GnuCash flags natively."""
    from aera import bank_review
    _permit(workspace, "reconcile")
    if workspace is None:
        raise bank_review.BankReviewError("No company is open. Nothing was saved.")
    store = CompanyStore(workspace.path)
    if workspace.service is None:
        raise bank_review.BankReviewError("Native reconcile needs the GnuCash engine, which is not configured "
                                          "(AERA_GNUCASH_PYTHON). Nothing was saved.")
    return bank_review.reconcile_native(store, workspace.service, statement_date=statement_date,
                                        beginning=beginning, ending=ending, actor=actor, confirmed=confirmed)


def bank_undo_reconciliation(workspace, *, actor):
    from aera import bank_review
    _permit(workspace, "reconcile")
    if workspace is None:
        raise bank_review.BankReviewError("No company is open. Nothing was changed.")
    if not workspace.demo and workspace.service is None:
        raise bank_review.BankReviewError("Undo needs the GnuCash engine, which is not configured "
                                          "(AERA_GNUCASH_PYTHON). Nothing was changed.")
    return bank_review.undo_reconciliation(CompanyStore(workspace.path),
                                           None if workspace.demo else workspace.service, actor=actor)


def budget_variance_payload(workspace, name, version=None):
    budget, rows = budget_variance(workspace, name, version)
    return {"name": budget.name, "version": budget.version, "rows": rows}


# --- remaining desktop features shared with the web and Android clients ------------------------------

def void_posting(workspace, command_id, day, reason):
    """Void a saved entry with a reversing entry; the original is kept."""
    from aera.ui import entry_service
    if workspace is None:
        raise entry_service.PostingRefused("No company is open. Nothing was changed.")
    entry_service.post_command(workspace, entry_service.reversal_for(workspace, command_id, day, reason))


def register_rows(workspace, account_id, *, date_from="", date_to="", text=""):
    """Register rows with running balance for one account, from saved postings."""
    from aera.ui import entry_service
    from aera.ui.entries import register_view
    if workspace is None:
        return {"account_id": account_id, "brought_forward": "0", "rows": []}
    view = register_view(entry_service.saved_postings(workspace), account_id,
                         entry_service.account_names(workspace), date_from=date_from, date_to=date_to, text=text)
    return {"account_id": account_id, "brought_forward": str(view.brought_forward),
            "rows": [{"posted_on": r.posted_on, "command_id": r.command_id, "description": r.description,
                      "transfer": r.transfer,
                      "deposit": None if r.deposit is None else str(r.deposit),
                      "withdrawal": None if r.withdrawal is None else str(r.withdrawal),
                      "balance": str(r.balance)} for r in view.rows]}


def edit_posting_fields(workspace, command_id, description, posted_on, reason):
    """Edit the description and date of a saved posting; its splits stay the same."""
    from aera.ui import entry_service
    if workspace is None:
        raise entry_service.PostingRefused("No company is open. Nothing was changed.")
    return entry_service.edit_posting(workspace, command_id, description=description,
                                      posted_on=posted_on, reason=reason)


def import_chart_csv(workspace, text):
    from aera.chart_import import parse_chart_csv
    rows = parse_chart_csv(text)
    return import_chart(workspace, rows)


def bank_sync_simplefin(workspace, access_url, bank_account_id, since, *, granted_by, adapter=None,
                        credential_store=None):
    """Live SimpleFIN sync. An explicit access URL is used for this call only and is never saved.
    When access_url is None or blank, AERA_SIMPLEFIN_ACCESS_URL then this company's saved credential
    are used. An explicit URL needs 'reconcile'; a saved credential sync needs 'records'. The access
    URL is never written to the company file."""
    from aera import bank_review, simplefin_store
    if workspace is None:
        raise bank_review.BankReviewError("No company is open. Nothing was synced.")
    explicit = access_url.strip() if isinstance(access_url, str) else ""
    _permit(workspace, "reconcile" if explicit else "records")
    store = credential_store or simplefin_store.for_company(workspace.path)
    return bank_review.sync_simplefin(CompanyStore(workspace.path), access_url=explicit or None,
                                      bank_account_id=bank_account_id, since=since, granted_by=granted_by,
                                      adapter=adapter, credential_store=store)


def simplefin_status(workspace, *, credential_store=None, environ=None):
    """Public SimpleFIN credential and last-sync state for a screen. Never includes a secret."""
    from aera import bank_review, simplefin_store
    _permit(workspace, "records")
    if workspace is None:
        raise bank_review.BankReviewError("No company is open.")
    store = credential_store or simplefin_store.for_company(workspace.path, environ=environ)
    return bank_review.simplefin_connection_status(CompanyStore(workspace.path),
                                                   credential_store=store, environ=environ)


def simplefin_connect(workspace, *, setup_token="", access_url="", adapter=None, credential_store=None):
    """Claim a one-time SimpleFIN setup token (or save an access URL) in this company's
    machine-local credential store. Needs 'reconcile' when a desktop user is signed in.
    Nothing is written to the company file. Returns public status, never the secret."""
    from aera import simplefin_store
    if workspace is None:
        raise ValueError("No company is open. Nothing was saved.")
    _permit(workspace, "reconcile")
    store = credential_store or simplefin_store.for_company(workspace.path)
    setup_token = setup_token.strip() if isinstance(setup_token, str) else ""
    access_url = access_url.strip() if isinstance(access_url, str) else ""
    if setup_token and access_url:
        raise ValueError("Give a SimpleFIN setup token or an access URL, not both. Nothing was saved.")
    if setup_token:
        return simplefin_store.connect(store, setup_token, adapter=adapter)
    if access_url:
        return simplefin_store.link_access_url(store, access_url)
    raise ValueError("A SimpleFIN setup token or access URL is required. Nothing was saved.")


def simplefin_revoke(workspace, *, credential_store=None):
    """Remove this company's saved SimpleFIN credential from this computer. Needs 'reconcile'
    when a desktop user is signed in. The company file is not changed."""
    from aera import simplefin_store
    if workspace is None:
        raise ValueError("No company is open. Nothing was changed.")
    _permit(workspace, "reconcile")
    return (credential_store or simplefin_store.for_company(workspace.path)).revoke()


def calculation(text):
    """(rows, columns) of calculated (label, formula) pairs from the web's JSON, within limits."""
    import json
    if not text:
        return [], []
    try:
        data = json.loads(text)
        parts = tuple([(str(label).strip(), str(expression).strip()) for label, expression in data.get(axis, [])]
                      for axis in ("rows", "columns"))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("The calculated rows and columns could not be read.") from None
    pairs = parts[0] + parts[1]
    if len(pairs) > 12 or any(not label or not expression or len(label) > 60 or len(expression) > 200
                              for label, expression in pairs):
        raise ValueError("At most 12 calculated rows and columns, each with a short label and formula.")
    return parts


def calculated(result, calc):
    """result with the calculated rows, then the calculated columns, of calculation()."""
    from aera.ui.report_view import apply_columns, apply_formulas
    rows, columns = calc
    return apply_columns(apply_formulas(result, rows), columns)


def report_templates_list(workspace):
    from aera.ui import report_templates
    return [{"name": t.name, "kind": t.kind, "columns": t.columns, "calc": {"rows": [list(f) for f in t.formulas],
             "columns": [list(f) for f in t.column_formulas]}} for t in report_templates.saved(CompanyStore(workspace.path))]


def save_report_template(workspace, name, kind, columns, calc):
    _permit(workspace, "records")
    from aera.ui import report_templates
    report_templates.save(CompanyStore(workspace.path), str(name), str(kind), str(columns), *calculation(calc))


def report_export(workspace, kind, start, end, account=None, fmt="csv", columns="total", calc=""):
    """Export bytes for a report as (filename, base64 content)."""
    _permit(workspace, "export")
    import base64
    from aera.ui.report_view import export_report
    result = calculated(run_report(workspace, kind, start, end, account=account, columns=columns), calculation(calc))
    payload = export_report(result, fmt)
    data = payload.encode("utf-8") if isinstance(payload, str) else payload
    name = f"{kind}-{end}.{fmt}"
    return {"filename": name, "format": fmt, "content_b64": base64.b64encode(data).decode("ascii")}


def create_company_file(engine, path, name, password=None):
    workspace = create_company(Path(path), name, engine, password=password)
    return str(workspace.path)

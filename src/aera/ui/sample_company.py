"""The built-in test company. All data is invented. No password and no users, so it opens directly.

It is an ordinary company file written through the same services as the screens, on the real engine."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore
from aera.ui import entry_service, report_templates, services

NAME = "Aera Test Company (synthetic data)"
FILE_NAME = "Aera-Test-Company.aera"

# (date, description, debit account code, credit account code, amount)
POSTINGS = (
    ("2025-01-02", "Owner contribution", "1010", "3100", "25000.00"),
    ("2025-01-06", "Equipment loan received", "1010", "2200", "12000.00"),
    ("2025-01-10", "Buy workshop equipment", "1200", "1010", "9500.00"),
    ("2025-03-15", "Consulting sales", "1010", "4100", "8400.00"),
    ("2025-04-01", "Office rent", "5200", "1010", "1200.00"),
    ("2025-07-18", "Consulting sales", "1010", "4100", "11250.00"),
    ("2025-09-05", "Materials", "5100", "1010", "2310.40"),
    ("2025-12-20", "Interest received", "1010", "4200", "86.15"),
    ("2026-02-11", "Consulting sales", "1010", "4100", "13900.00"),
    ("2026-03-01", "Office rent", "5200", "1010", "1300.00"),
    ("2026-05-22", "Materials on the company card", "5100", "2100", "640.75"),
    ("2026-08-14", "Consulting sales", "1010", "4100", "9725.50"),
)


def open_or_create(path, engine):
    """Open the test company, building it the first time. An existing file is never rewritten."""
    path = Path(path)
    return services.open_company(path, engine) if path.exists() else create(path, engine)


def create(path, engine):
    workspace = services.create_company(path, NAME, engine)
    accounts = _accounts_by_code(workspace)
    company_id = CompanyStore(workspace.path).read().metadata["company_id"]
    for number, (day, memo, debit, credit, amount) in enumerate(POSTINGS, start=1):
        entry_service.post_command(workspace, PostingCommand(
            str(uuid5(NAMESPACE_URL, f"aera-sample-{company_id}-{number}")), company_id, day, "USD", memo,
            (SplitInput(accounts[debit], amount), SplitInput(accounts[credit], "-" + amount))))
    _customers_and_vendors(workspace)
    _records(workspace, accounts)
    _banking(workspace, accounts)
    _stock_and_rules(workspace, accounts)
    from aera.ui.worksheet_logic import SAMPLE_ROWS
    update_group(CompanyStore(workspace.path), "employees_pay", dict,
                 lambda _current: ({"employees": SAMPLE_ROWS},) * 2)
    for group, data in SAMPLE.items():
        update_group(CompanyStore(workspace.path), group, dict, lambda _current, data=data: (data, data))
    _payroll(workspace)
    return workspace


def _accounts_by_code(workspace):
    from aera.chart_records import read_chart
    chart = read_chart(CompanyStore(workspace.path))
    by_name = {a["name"]: a["account_id"] for a in chart["accounts"]}
    from aera.templates import TEMPLATES
    return {item.code: by_name[item.name] for item in TEMPLATES["business"]}


def _customers_and_vendors(workspace):
    def party(kind, name, email):
        return services.save_party(workspace, {"kind": kind, "name": name, "email": email,
                                               "address": "1 Example Street", "default_terms": "Net 30"})["id"]

    first = party("customer", "Example Bakery (test)", "bakery@example.com")
    second = party("customer", "Sample Studio (test)", "studio@example.com")
    vendor = party("vendor", "Placeholder Supplies (test)", "supplies@example.com")
    paid = services.create_document(workspace, "AR", first, "1500.00", "2026-09-01")
    services.create_document(workspace, "AR", second, "820.00", "2026-10-12")
    bill = services.create_document(workspace, "AP", vendor, "430.00", "2026-10-03")
    services.post_document(workspace, paid)
    services.post_document(workspace, bill)
    payment = services.record_payment(workspace, paid, "600.00", "2026-09-20")
    services.post_payment(workspace, paid, payment)
    contractor = party("vendor", "Test Contractor (1099)", "contractor@example.com")
    work = services.create_document(workspace, "AP", contractor, "2400.00", "2026-06-01")
    services.post_document(workspace, work)
    settled = services.record_payment(workspace, work, "2400.00", "2026-06-15")
    services.post_payment(workspace, work, settled)
    from aera.ui import tax_forms_service
    where = {"address": "1 Example Street", "city": "Austin", "state": "TX", "zip": "73301"}
    tax_forms_service.save_details(workspace, "payees", contractor, dict(
        where, reports_1099="yes", tin="00-0000000", name="Test Contractor"))
    tax_forms_service.save_details(workspace, "employer", "", dict(
        where, name="Aera Test Company", ein="00-0000000", contact="Test User", phone="512-555-0100"))
    tax_forms_service.save_details(workspace, "employees", "E-1", dict(
        where, ssn="000-00-0000", first="Test", last="Employee", reported_wages="1800.00"))
    tax_forms_service.save_details(workspace, "filed_941", "4", {
        "line_2": "1800.00", "line_3": "0", "line_5a": "1800.00", "line_5c": "1800.00", "line_5d": "0",
        "line_7": "0", "date_errors_found": "2026-12-15", "explanation": "Sample: wages were entered wrongly."})


def _records(workspace, accounts):
    from aera.assets import Asset
    from aera.benchmarks import BenchmarkRecord
    from aera.loans import LoanRecord
    services.save_asset(workspace, Asset("A-1", "Workshop equipment", "2025-01-10", "2025-01-15",
                                         Decimal("9500.00"), True, "Used in the business over several years",
                                         Decimal("100")))
    services.save_loan(workspace, LoanRecord("L-1", "Equipment loan", Decimal("12000.00"), Decimal("0.065"), 36, 12, "2026-11-15"))
    services.save_budget_rows(workspace, "Budget 2026", [
        (accounts["4100"], f"2026-{month:02d}", "-2000.00") for month in range(1, 13)] + [
        (accounts["5200"], f"2026-{month:02d}", "1300.00") for month in range(1, 13)])
    services.save_benchmark(workspace, BenchmarkRecord(
        "Net margin %", Decimal("18.0"), "percent", "Invented figure for testing", "2025-12-31",
        "Not a real industry benchmark"))
    store = CompanyStore(workspace.path)
    transaction = _first_native_transaction(workspace)
    services.add_attachment(workspace, transaction, "test-receipt.txt", b"Synthetic receipt for testing.\n")
    report_templates.save(store, "Net margin", "profit_and_loss", "year",
                          [("Margin %", "ratio(net_income, total_income) * 100")])


def _first_native_transaction(workspace):
    from aera.postings import read_postings
    return read_postings(CompanyStore(workspace.path))[0]["native_transaction_id"]


def _banking(workspace, accounts):
    lines = ("Date,Description,Amount\n"
             "2026-11-03,Card payment Example Fuel,-54.20\n"
             "2026-11-05,Transfer from Example Bakery,900.00\n"
             "2026-10-17,Monthly software subscription,-29.00\n"
             "2026-11-17,Monthly software subscription,-29.00\n"
             "2026-12-17,Monthly software subscription,-29.00\n")
    services.import_bank_file(workspace, lines.encode("utf-8"), "test-statement.csv",
                              bank_account_id=accounts["1010"], granted_by="Test user",
                              mapping={"name": "test statement",
                                       "fields": {"date": "Date", "payee": "Description", "amount": "Amount"}})


from aera.company_records import update_group
from aera.ui.worksheet_logic import SAMPLE


def _stock_and_rules(workspace, accounts):
    from aera.company_records import update_group
    store = CompanyStore(workspace.path)

    def move(identity, day, kind, quantity, cost=None):
        return {"movement_id": identity, "item_id": "WIDGET", "on": day, "kind": kind,
                "quantity": quantity, "unit_cost": cost, "note": "test"}

    stock = {"items": [{"item_id": "WIDGET", "name": "Test widget", "unit": "each"}],
             "movements": [move("M1", "2026-01-05", "purchase", "10", "13.00"),
                           move("M2", "2026-04-05", "purchase", "10", "15.00"),
                           move("M3", "2026-06-05", "sale", "10")]}
    update_group(store, "inventory", dict, lambda _current: (stock, stock))
    rule = {"rule_id": "test-fuel", "name": "Fuel", "priority": 1,
            "conditions": [{"field": "description", "operator": "contains", "value": "Fuel"}],
            "actions": {"category_account_id": accounts["5200"]}, "enabled": True, "stop": True}
    update_group(store, "bank_rules", list, lambda _current: ([rule], rule))


def _payroll(workspace):
    from aera.payroll_run_store import save_pay_run
    from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, run_payroll
    zero = Decimal("0")
    employee = EmployeeInput("E-1", "Test Employee", "TX", "single", 26, None, zero, None, Decimal("2000.00"),
                             Decimal("40"), Decimal("1.5"), W4Inputs(False, zero, zero, zero, zero),
                             suta_rate=Decimal("2.7"))
    run = run_payroll("TEST-RUN-1", date(2026, 11, 13), [employee], "Test preparer", 2026, StateRules())
    save_pay_run(CompanyStore(workspace.path), run)
    services.create_payroll_accounts(workspace)
    services.approve_pay_run(workspace, run.run_id, "Test approver")
    services.post_pay_run_to_ledger(workspace, run.run_id, "Test approver")

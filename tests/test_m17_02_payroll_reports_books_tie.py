"""M17.02: the filed payroll summaries agree with posted liability accounts."""

from decimal import Decimal

from app.models.accounts import Account
from app.models.transactions import TransactionLine


def _employee(client, **overrides):
    response = client.post(
        "/api/employees",
        json={
            "first_name": "M17",
            "last_name": "Ledger Check",
            "pay_type": "hourly",
            "pay_rate": "25.00",
            "pay_frequency": "biweekly",
            "filing_status": "single",
            "work_state": "IL",
        } | overrides,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _balance(db, number):
    account = db.query(Account).filter_by(account_number=number).one()
    lines = db.query(TransactionLine).filter_by(account_id=account.id).all()
    return sum(
        (Decimal(str(line.credit or 0)) - Decimal(str(line.debit or 0)) for line in lines),
        Decimal("0"),
    )


def test_sui_and_withholding_summaries_tie_to_payroll_books(
    client, db_session, seed_accounts
):
    employee = _employee(client)
    run = client.post(
        "/api/payroll",
        json={
            "period_start": "2026-04-01",
            "period_end": "2026-04-10",
            "pay_date": "2026-04-10",
            "stubs": [{"employee_id": employee["id"], "hours": 80}],
        },
    )
    assert run.status_code == 201, run.text
    processed = client.post(f"/api/payroll/{run.json()['id']}/process")
    assert processed.status_code == 200, processed.text

    state_report = client.get("/api/tax-forms/sui?year=2026&quarter=2&state=IL")
    liability_report = client.get("/api/tax-forms/liability?year=2026&quarter=2")
    assert state_report.status_code == 200, state_report.text
    assert liability_report.status_code == 200, liability_report.text
    assert state_report.json()["num_employees"] == 1
    assert state_report.json()["total_suta_tax"] == float(_balance(db_session, "2360"))

    due = {line["form"]: Decimal(str(line["due"])) for line in liability_report.json()["liabilities"]}
    assert due["State SUI"] == _balance(db_session, "2360")
    assert due["State WH"] == _balance(db_session, "2320")
    assert due["941"] == sum((_balance(db_session, n) for n in ("2310", "2330", "2340")), Decimal("0"))

    books = client.get("/api/reports/books-check?as_of=2026-04-10")
    assert books.status_code == 200, books.text
    payroll_check = next(row for row in books.json()["rows"] if row["key"] == "payroll_liabilities")
    assert payroll_check["status"] == "pass"
    assert payroll_check["subledger"] == payroll_check["control"]


def test_state_liability_report_breaks_wages_and_contributions_out_by_work_state(
    client, db_session, seed_accounts
):
    employees = [
        _employee(client),
        _employee(client, work_state="CA"),
        _employee(client, work_state="IN", residence_state="KY"),
    ]

    for employee, start, end in (
        (employees[0], "2026-04-01", "2026-04-10"),
        (employees[1], "2026-04-11", "2026-04-24"),
        (employees[2], "2026-04-25", "2026-04-30"),
    ):
        run = client.post(
            "/api/payroll",
            json={
                "period_start": start,
                "period_end": end,
                "pay_date": end,
                "stubs": [{"employee_id": employee["id"], "hours": 80}],
            },
        )
        assert run.status_code == 201, run.text
        processed = client.post(f"/api/payroll/{run.json()['id']}/process")
        assert processed.status_code == 200, processed.text

    # A later employee profile change must not move a historical withholding
    # amount out of the reciprocity state recorded on that pay stub.
    from app.models.payroll import Employee

    reciprocal_employee = db_session.query(Employee).filter_by(id=employees[2]["id"]).one()
    reciprocal_employee.residence_state = "OH"
    db_session.commit()

    report = client.get("/api/tax-forms/liability?year=2026&quarter=2")
    assert report.status_code == 200, report.text
    assert report.json()["warnings"] == []
    state_wh = {row["state"]: row for row in report.json()["state_withholding_by_state"]}
    unemployment = {row["state"]: row for row in report.json()["unemployment_by_state"]}
    assert set(state_wh) == {"IL", "CA", "KY"}
    assert set(unemployment) == {"IL", "CA", "IN"}
    assert state_wh["KY"]["taxable_wages"] > 0
    assert state_wh["KY"]["withholding"] >= 0
    assert "IN" not in state_wh
    assert unemployment["IN"]["gross_wages"] > 0
    assert unemployment["IN"]["sui_taxable_wages"] >= 0
    assert unemployment["IN"]["sui_contribution"] >= 0
    assert sum(Decimal(str(row["withholding"])) for row in state_wh.values()) == Decimal(
        str(report.json()["liabilities"][3]["due"])
    )
    assert sum(Decimal(str(row["sui_contribution"])) for row in unemployment.values()) == Decimal(
        str(report.json()["liabilities"][2]["due"])
    )
    assert sum(Decimal(str(row["withholding"])) for row in state_wh.values()) == _balance(
        db_session, "2320"
    )
    assert sum(Decimal(str(row["sui_contribution"])) for row in unemployment.values()) == _balance(
        db_session, "2360"
    )
    for state, row in unemployment.items():
        sui = client.get(f"/api/tax-forms/sui?year=2026&quarter=2&state={state}")
        assert sui.status_code == 200, sui.text
        assert Decimal(str(row["sui_taxable_wages"])) == Decimal(
            str(sui.json()["total_suta_taxable_wages"])
        )
        assert Decimal(str(row["sui_contribution"])) == Decimal(
            str(sui.json()["total_suta_tax"])
        )

    next_run = client.post(
        "/api/payroll",
        json={
            "period_start": "2026-07-01",
            "period_end": "2026-07-10",
            "pay_date": "2026-07-10",
            "stubs": [{"employee_id": employees[0]["id"], "hours": 80}],
        },
    )
    assert next_run.status_code == 201, next_run.text
    assert client.post(f"/api/payroll/{next_run.json()['id']}/process").status_code == 200
    next_period = client.get("/api/tax-forms/liability?year=2026&quarter=3")
    assert next_period.status_code == 200, next_period.text
    assert next_period.json()["num_stubs"] == 1

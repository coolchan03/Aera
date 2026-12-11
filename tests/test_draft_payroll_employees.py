"""DRAFT employee records, effective-dated pay and standing deductions (M16.01). Synthetic values.

Rate 22.00 from 2025-01-01. Health 75.00 from 2026-01-01, changed to 60.00 from 2026-07-01.
80 regular hours at 22.00 = gross 1760.00, withholding 10% = 176.00, net before deductions 1584.00.
Period 2025-12-15: no deduction yet, net 1584.00. Period 2026-06-15: 75.00, net 1509.00.
Period 2026-07-01: 60.00, net 1524.00.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from app.services.drafts import payroll_store as PS

KW = {"overtime_multiplier": "1.5", "withholding_pct": "10", "employer_pct": "7.65"}


def _setup(db):
    e = PS.add_employee(db, "Cara Synthetic")
    PS.set_rate(db, e.id, date(2025, 1, 1), D("22.00"))
    PS.set_deduction(db, e.id, "health", D("75.00"), date(2026, 1, 1))
    PS.set_deduction(db, e.id, "health", D("60.00"), date(2026, 7, 1))
    return e


def _net(db, e, period):
    run = PS.create_run(db, f"P-{period.isoformat()}", "Preparer")
    line = PS.add_pay(db, run, e.id, period, "80", "0", **KW)
    return line.net


def test_standing_deductions_apply_from_their_effective_date(db_session):
    e = _setup(db_session)
    assert _net(db_session, e, date(2025, 12, 15)) == D("1584.00")
    assert _net(db_session, e, date(2026, 6, 15)) == D("1509.00")
    assert _net(db_session, e, date(2026, 7, 1)) == D("1524.00")


def test_a_second_deduction_on_the_same_day_is_refused(db_session):
    e = _setup(db_session)
    with pytest.raises(ValueError):
        PS.set_deduction(db_session, e.id, "health", D("10.00"), date(2026, 7, 1))
    with pytest.raises(ValueError):
        PS.set_deduction(db_session, e.id, "dental", D("-1"), date(2026, 7, 1))


def test_employee_route_reads_back_effective_dated_rates_and_deductions(client, db_session):
    r = client.post("/api/payroll-drafts/employees", json={"name": "Dora Synthetic"})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    assert client.post(f"/api/payroll-drafts/employees/{eid}/rates",
                       json={"effective_date": "2026-01-01", "hourly_rate": "22.00"}).status_code == 200
    assert client.post(f"/api/payroll-drafts/employees/{eid}/rates",
                       json={"effective_date": "2026-07-01", "hourly_rate": "23.50"}).status_code == 200
    r = client.post(f"/api/payroll-drafts/employees/{eid}/deductions",
                    json={"name": "health", "amount": "75.00", "effective_date": "2026-01-01"})
    assert r.status_code == 200, r.text
    view = client.get(f"/api/payroll-drafts/employees/{eid}").json()
    assert view["name"] == "Dora Synthetic"
    assert [(x["effective_date"], x["hourly_rate"]) for x in view["rates"]] == [("2026-01-01", "22.00"), ("2026-07-01", "23.50")]
    assert view["deductions"] == [{"name": "health", "amount": "75.00", "effective_date": "2026-01-01"}]
    bad = client.post(f"/api/payroll-drafts/employees/{eid}/rates",
                      json={"effective_date": "2026-07-01", "hourly_rate": "1.00"})
    assert bad.status_code == 400
    assert client.get("/api/payroll-drafts/employees/999999").status_code == 404

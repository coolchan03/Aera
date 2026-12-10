"""M10.03 (partial): cash and accrual across a year-end partial settlement.

An invoice dated 2025-12-01 for 1000.00, paid 400.00 on 2026-01-15, is 1000.00
of accrual income in 2025, nothing on the 2025 cash basis, and 400.00 of cash
income in 2026. Credits, prepayments, inventory and fees are not covered here.
"""

from app.models.contacts import Customer


def _sale_then_partial_payment(client, db_session):
    c = Customer(name="Partial Co", is_active=True)
    db_session.add(c)
    db_session.commit()
    inv = client.post("/api/invoices", json={
        "customer_id": c.id, "date": "2025-12-01",
        "lines": [{"description": "Cake", "quantity": 1, "rate": 1000}],
    })
    assert inv.status_code == 201, inv.text
    pay = client.post("/api/payments", json={
        "customer_id": c.id, "date": "2026-01-15", "amount": 400,
        "method": "Check", "allocations": [{"invoice_id": inv.json()["id"], "amount": 400}],
    })
    assert pay.status_code == 201, pay.text


def _income(client, year, basis):
    pl = client.get(f"/api/reports/profit-loss?start_date={year}-01-01&end_date={year}-12-31&basis={basis}").json()
    return round(pl["net_operating_income"], 2)


def test_partial_settlement_across_year_end_on_both_bases(client, db_session, seed_accounts):
    _sale_then_partial_payment(client, db_session)
    assert _income(client, 2025, "accrual") == 1000.0
    assert _income(client, 2026, "accrual") == 0.0
    assert _income(client, 2025, "cash") == 0.0
    assert _income(client, 2026, "cash") == 400.0

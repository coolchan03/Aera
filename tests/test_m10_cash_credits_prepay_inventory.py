"""M10.03: cash and accrual for credits, prepayments and inventory cost.

Hand-computed expectations (rules from docs/design/cash-basis.md):

Credit: invoice 2025-12-01 for 1000.00. Credit memo 2026-02-01 for 200.00
applied to it. Payment 2026-03-01 for 800.00 settles the remaining balance.
- accrual: 2025 income 1000; 2026 income -200 (the memo), payment none.
- cash: 2025 income 0; 2026 income 800 (the paid share over the invoice's
  total, applied 800 / 1000 of 1000 = 800). The credited 200 is never cash.

Prepayment: invoice 2025-12-01 for 1000.00. Payment 2026-03-01 for 300.00
with no invoice chosen, then applied to the invoice on 2026-04-01.
- cash: 2025 income 0; 2026 income 300 (unapplied income on the payment
  date, moved to the invoice's income on apply, same date-year).
- accrual: 2025 income 1000.

Inventory: bill 2025-12-02, 2 units at 40.00 (stock on hand). Invoice
2025-12-10, 2 units at 100.00, cost of goods 80.00. Payment 2026-01-20 for
200.00 settles it.
- accrual: 2025 income 200, cost of goods 80, net 120.
- cash: 2025 nothing; 2026 income 200, cost of goods 80, net 120.
Merchant fees and the cash treatment of fees are not covered: the design
doc names no cash rule for them.
"""

from app.models.contacts import Customer


def _customer(db_session, name):
    c = Customer(name=name, is_active=True)
    db_session.add(c)
    db_session.commit()
    return c


def _invoice(client, cust_id, when, amount):
    r = client.post("/api/invoices", json={
        "customer_id": cust_id, "date": when,
        "lines": [{"description": "Work", "quantity": 1, "rate": amount}],
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _pl(client, year, basis):
    return client.get(f"/api/reports/profit-loss?start_date={year}-01-01&end_date={year}-12-31&basis={basis}").json()


def _income(client, year, basis):
    return round(_pl(client, year, basis)["total_operating_income"], 2)


def test_credit_memo_applied_then_paid_on_both_bases(client, db_session, seed_accounts):
    c = _customer(db_session, "Credit Co")
    inv_id = _invoice(client, c.id, "2025-12-01", 1000)
    cm = client.post("/api/credit-memos", json={
        "customer_id": c.id, "date": "2026-02-01", "original_invoice_id": inv_id,
        "tax_rate": 0, "lines": [{"description": "Credit", "quantity": 1, "rate": 200}],
    })
    assert cm.status_code == 201, cm.text
    app = client.post(f"/api/credit-memos/{cm.json()['id']}/apply", json={"invoice_id": inv_id, "amount": 200})
    assert app.status_code in (200, 201), app.text
    pay = client.post("/api/payments", json={
        "customer_id": c.id, "date": "2026-03-01", "amount": 800, "method": "Check",
        "allocations": [{"invoice_id": inv_id, "amount": 800}],
    })
    assert pay.status_code == 201, pay.text

    assert _income(client, 2025, "accrual") == 1000.0
    assert _income(client, 2026, "accrual") == -200.0
    assert _income(client, 2025, "cash") == 0.0
    assert _income(client, 2026, "cash") == 800.0


def test_prepayment_then_applied_on_both_bases(client, db_session, seed_accounts):
    c = _customer(db_session, "Prepay Co")
    inv_id = _invoice(client, c.id, "2025-12-01", 1000)
    pay = client.post("/api/payments", json={
        "customer_id": c.id, "date": "2026-03-01", "amount": 300, "method": "Check",
    })
    assert pay.status_code == 201, pay.text
    applied = client.post(f"/api/payments/{pay.json()['id']}/apply", json={
        "allocations": [{"invoice_id": inv_id, "amount": 300}],
    })
    assert applied.status_code in (200, 201), applied.text

    assert _income(client, 2025, "cash") == 0.0
    assert _income(client, 2026, "cash") == 300.0
    assert _income(client, 2025, "accrual") == 1000.0


def test_inventory_cost_lands_with_income_on_cash_basis(client, db_session, seed_accounts):
    from tests.test_inventory import _mk_tracked_item, _seed_vendor

    vendor = _seed_vendor(db_session)
    item = _mk_tracked_item(db_session, seed_accounts, rate="100.00")
    c = _customer(db_session, "Stock Co")
    bill = client.post("/api/bills", json={
        "vendor_id": vendor.id, "bill_number": "B-cash", "date": "2025-12-02", "terms": "Net 30",
        "tax_rate": "0", "lines": [{"item_id": item.id, "description": "Stock", "quantity": "2", "rate": "40.00"}],
    })
    assert bill.status_code == 201, bill.text
    inv_json = client.post("/api/invoices", json={
        "customer_id": c.id, "date": "2025-12-10", "terms": "Net 30", "tax_rate": "0",
        "lines": [{"item_id": item.id, "description": "Sold", "quantity": "2", "rate": "100.00"}],
    })
    assert inv_json.status_code == 201, inv_json.text
    pay = client.post("/api/payments", json={
        "customer_id": c.id, "date": "2026-01-20", "amount": 200, "method": "Check",
        "allocations": [{"invoice_id": inv_json.json()["id"], "amount": 200}],
    })
    assert pay.status_code == 201, pay.text

    acc = _pl(client, 2025, "accrual")
    assert round(acc["total_operating_income"], 2) == 200.0
    assert round(acc["total_cogs"], 2) == 80.0
    assert round(acc["net_operating_income"], 2) == 120.0

    assert round(_pl(client, 2025, "cash")["total_operating_income"], 2) == 0.0
    cash26 = _pl(client, 2026, "cash")
    assert round(cash26["total_operating_income"], 2) == 200.0
    assert round(cash26["total_cogs"], 2) == 80.0
    assert round(cash26["net_operating_income"], 2) == 120.0

"""M08.03: estimates and purchase orders leave the journals unchanged.

Creating an estimate for 500.00 and a purchase order for 300.00 must not add a
transaction or a journal line, and the trial balance must be identical before
and after. Expected: 0 new transactions, 0 new lines, same balances.
"""

from decimal import Decimal

from app.models.contacts import Customer, Vendor
from app.models.transactions import Transaction, TransactionLine


def _snapshot(client, db_session):
    tb = client.get("/api/reports/trial-balance?start_date=2000-01-01&end_date=2026-12-31").json()
    balances = {i["account_number"]: str(i["net_balance"]) for i in tb["items"]}
    return db_session.query(Transaction).count(), db_session.query(TransactionLine).count(), balances


def test_estimate_and_purchase_order_do_not_touch_the_journals(client, db_session, seed_accounts):
    cust = Customer(name="Estimate Customer", is_active=True)
    vend = Vendor(name="PO Vendor", is_active=True)
    db_session.add_all([cust, vend])
    db_session.commit()

    before = _snapshot(client, db_session)

    est = client.post("/api/estimates", json={
        "customer_id": cust.id, "date": "2026-07-01", "tax_rate": 0,
        "lines": [{"description": "Quote", "quantity": 1, "rate": 500}],
    })
    assert est.status_code == 201, est.text
    po = client.post("/api/purchase-orders", json={
        "vendor_id": vend.id, "date": "2026-07-02", "tax_rate": 0,
        "lines": [{"description": "Order", "quantity": 1, "rate": 300}],
    })
    assert po.status_code == 201, po.text

    after = _snapshot(client, db_session)
    assert after == before
    assert Decimal(str(est.json()["total"])) == Decimal("500.00")
    assert Decimal(str(po.json()["total"])) == Decimal("300.00")

"""DRAFT M23.03: 25 invoices of 10.00 each through the API.
Expected: 25 completed, 0 failed, and the A/R ledger balance is exactly 250.00."""

from decimal import Decimal

from app.models.contacts import Customer
from app.services.stress_draft import run_batch


def test_batch_of_invoices_completes_and_ledger_matches(client, db_session, seed_accounts):
    cust = Customer(name="Stress Customer", is_active=True)
    db_session.add(cust)
    db_session.commit()

    def one_invoice(i):
        r = client.post("/api/invoices", json={
            "customer_id": cust.id, "date": "2026-07-01", "tax_rate": 0,
            "lines": [{"description": f"Item {i}", "quantity": 1, "rate": 10}],
        })
        assert r.status_code == 201, r.text

    result = run_batch(one_invoice, 25)
    assert result["completed"] == 25 and result["failed"] == 0, result["failures"]
    tb = client.get("/api/reports/trial-balance?start_date=2000-01-01&end_date=2026-12-31").json()
    ar = [Decimal(str(i["net_balance"])) for i in tb["items"] if i["account_number"] == "1100"]
    assert ar == [Decimal("250.00")]

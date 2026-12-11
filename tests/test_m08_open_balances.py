"""M08.01: customers, vendors, invoices and bills reconcile their open balances.

Hand-computed fixture (dated 2026-07):
- invoice 100.00 to a customer, paid 40.00 on 07-15 -> customer open 60.00
- bill 60.00 from a vendor, paid 25.00 on 07-20 -> vendor open 35.00

Expected: A/R ledger balance 60.00 (debit), A/P ledger balance 35.00 (credit),
and the AR and AP aging reports total the same open amounts.
"""

from decimal import Decimal

from app.models.contacts import Customer, Vendor


def _trial_balance(client, end):
    tb = client.get(f"/api/reports/trial-balance?start_date=2000-01-01&end_date={end}").json()
    return {i["account_number"]: Decimal(str(i["net_balance"])) for i in tb["items"]}


def test_open_balances_reconcile_to_the_ledger_and_the_aging(client, db_session, seed_accounts):
    cust = Customer(name="Open Balance Customer", is_active=True)
    vend = Vendor(name="Open Balance Vendor", is_active=True)
    db_session.add_all([cust, vend])
    db_session.commit()

    inv = client.post("/api/invoices", json={
        "customer_id": cust.id, "date": "2026-07-01", "tax_rate": 0,
        "lines": [{"description": "Work", "quantity": 1, "rate": 100}],
    })
    assert inv.status_code == 201, inv.text
    pay = client.post("/api/payments", json={
        "customer_id": cust.id, "date": "2026-07-15", "amount": 40,
        "allocations": [{"invoice_id": inv.json()["id"], "amount": 40}],
    })
    assert pay.status_code == 201, pay.text

    bill = client.post("/api/bills", json={
        "vendor_id": vend.id, "date": "2026-07-02", "terms": "Net 30", "tax_rate": 0,
        "lines": [{"description": "Supplies", "amount": 60, "account_id": seed_accounts["6000"].id}],
    })
    assert bill.status_code == 201, bill.text
    bpay = client.post("/api/bill-payments", json={
        "vendor_id": vend.id, "date": "2026-07-20", "amount": 25, "method": "Check",
        "allocations": [{"bill_id": bill.json()["id"], "amount": 25}],
    })
    assert bpay.status_code == 201, bpay.text

    # the customer and vendor each show the open amount on their own record
    inv_after = client.get(f"/api/invoices/{inv.json()['id']}").json()
    assert Decimal(str(inv_after["balance_due"])) == Decimal("60.00")
    bill_after = client.get(f"/api/bills/{bill.json()['id']}").json()
    assert Decimal(str(bill_after["balance_due"])) == Decimal("35.00")

    # the ledger: A/R 1100 debit 60, A/P 2000 credit 35 (net_balance is debit-positive)
    tb = _trial_balance(client, "2026-12-31")
    assert tb["1100"] == Decimal("60.00")
    assert tb["2000"] == Decimal("-35.00")

    # the aging reports total the same open amounts
    ar = client.get("/api/reports/ar-aging?as_of_date=2026-12-31").json()
    ap = client.get("/api/reports/ap-aging?as_of_date=2026-12-31").json()
    assert Decimal(str(ar["totals"]["total"])) == Decimal("60.00")
    assert Decimal(str(ap["totals"]["total"])) == Decimal("35.00")

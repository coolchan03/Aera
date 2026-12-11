"""M08.02 (partial): partial and multiple payments and a credit keep their lineage.

Hand-computed fixture: invoice 100.00 (2026-07-01).
- payment 30.00 on 07-05, allocated to the invoice
- payment 50.00 on 07-10, allocated to the invoice
- credit memo 20.00 on 07-12, applied to the invoice
Expected: invoice paid in full (balance 0.00, status paid); payments 30.00 and
50.00 each link to the invoice; the invoice's amount_paid is 100.00 (80.00 cash plus the 20.00 credit) and the credit memo shows 20.00 applied with 0.00 remaining;
A/R nets 0.00 at year end.

Not covered here: refunds (the app issues them as credit memos, not checked
here) and customer deposits. M08.02 stays open until those are verified.
"""

from decimal import Decimal

from app.models.contacts import Customer


def _trial_balance(client, end):
    tb = client.get(f"/api/reports/trial-balance?start_date=2000-01-01&end_date={end}").json()
    return {i["account_number"]: Decimal(str(i["net_balance"])) for i in tb["items"]}


def test_partial_multiple_payments_and_a_credit_keep_lineage(client, db_session, seed_accounts):
    cust = Customer(name="Lineage Customer", is_active=True)
    db_session.add(cust)
    db_session.commit()
    inv = client.post("/api/invoices", json={
        "customer_id": cust.id, "date": "2026-07-01", "tax_rate": 0,
        "lines": [{"description": "Work", "quantity": 1, "rate": 100}],
    })
    assert inv.status_code == 201, inv.text
    inv_id = inv.json()["id"]

    p1 = client.post("/api/payments", json={
        "customer_id": cust.id, "date": "2026-07-05", "amount": 30, "method": "Check",
        "allocations": [{"invoice_id": inv_id, "amount": 30}],
    })
    p2 = client.post("/api/payments", json={
        "customer_id": cust.id, "date": "2026-07-10", "amount": 50, "method": "Check",
        "allocations": [{"invoice_id": inv_id, "amount": 50}],
    })
    assert p1.status_code == 201 and p2.status_code == 201, (p1.text, p2.text)

    cm = client.post("/api/credit-memos", json={
        "customer_id": cust.id, "date": "2026-07-12", "tax_rate": 0,
        "lines": [{"description": "Allowance", "quantity": 1, "rate": 20}],
    })
    assert cm.status_code == 201, cm.text
    applied = client.post(f"/api/credit-memos/{cm.json()['id']}/apply",
                          json={"invoice_id": inv_id, "amount": 20})
    assert applied.status_code == 200, applied.text

    invoice = client.get(f"/api/invoices/{inv_id}").json()
    assert Decimal(str(invoice["balance_due"])) == Decimal("0.00")
    assert invoice["status"] == "paid"
    # the app counts an applied credit in amount_paid: 80.00 cash + 20.00 credit
    assert Decimal(str(invoice["amount_paid"])) == Decimal("100.00")
    memo = client.get(f"/api/credit-memos/{cm.json()['id']}").json()
    assert Decimal(str(memo["amount_applied"])) == Decimal("20.00")
    assert Decimal(str(memo["balance_remaining"])) == Decimal("0.00")

    # each payment's allocation names the invoice, for its own amount
    for pay, amount in ((p1, "30.00"), (p2, "50.00")):
        body = client.get(f"/api/payments/{pay.json()['id']}").json()
        links = [(a["invoice_id"], Decimal(str(a["amount"]))) for a in body["allocations"]]
        assert links == [(inv_id, Decimal(amount))]

    assert _trial_balance(client, "2026-12-31")["1100"] == Decimal("0.00")

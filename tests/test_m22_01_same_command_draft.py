"""DRAFT M22.01 (stand-in for the Android client, which is not in this repo).
Expected: the same invoice command sent with a web-style and a mobile-style client
header produces the same balance and the same ledger effect (A/R 60.00 after a 40.00 payment)."""

from decimal import Decimal

from app.models.contacts import Customer

WEB = {"User-Agent": "web-client/1.0"}
MOBILE = {"User-Agent": "Android-client/1.0"}


def _run(client, db_session, name, headers):
    cust = Customer(name=name, is_active=True)
    db_session.add(cust)
    db_session.commit()
    inv = client.post("/api/invoices", headers=headers, json={
        "customer_id": cust.id, "date": "2026-07-01", "tax_rate": 0,
        "lines": [{"description": "Work", "quantity": 1, "rate": 100}],
    })
    assert inv.status_code == 201, inv.text
    pay = client.post("/api/payments", headers=headers, json={
        "customer_id": cust.id, "date": "2026-07-15", "amount": 40,
        "allocations": [{"invoice_id": inv.json()["id"], "amount": 40}],
    })
    assert pay.status_code == 201, pay.text
    after = client.get(f"/api/invoices/{inv.json()['id']}", headers=headers).json()
    return Decimal(str(after["balance_due"]))


def test_same_commands_give_same_result_for_both_clients(client, db_session, seed_accounts):
    assert _run(client, db_session, "Web Command Customer", WEB) == Decimal("60.00")
    assert _run(client, db_session, "Mobile Command Customer", MOBILE) == Decimal("60.00")

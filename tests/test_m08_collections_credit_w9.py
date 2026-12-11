"""M08.04: customer collections and credit, and vendor W-9 and 1099 records.

Hand-computed:
- Customer with a 500.00 credit limit. Invoice A 400.00 is allowed (owed 400.00).
- Invoice B 200.00 would take owed to 600.00 and is refused with 409 (code
  credit_limit, would_owe 600.00). No invoice is saved by the refused request.
- A 300.00 collection on invoice A leaves owed at 100.00; invoice B 200.00 then
  gives owed 300.00 and is accepted.
- A sub vendor with no W-9 is on the compliance list; with a W-9 on file it is
  not. The vendor's 1099 vendor flag round-trips through the API.
"""

from decimal import Decimal

from app.models.contacts import Customer, Vendor
from app.models.invoices import Invoice
from app.services.compliance import compliance_report


def _invoice(client, cid, amount, allow=False):
    body = {"customer_id": cid, "date": "2026-07-01", "tax_rate": 0,
            "lines": [{"description": "Work", "quantity": 1, "rate": amount}]}
    if allow:
        body["allow_over_credit_limit"] = True
    return client.post("/api/invoices", json=body)


def test_credit_limit_and_collections(client, db_session, seed_accounts):
    cust = Customer(name="Limit Customer", is_active=True, credit_limit=Decimal("500.00"))
    db_session.add(cust)
    db_session.commit()

    a = _invoice(client, cust.id, 400)
    assert a.status_code == 201, a.text

    b = _invoice(client, cust.id, 200)
    assert b.status_code == 409, b.text
    detail = b.json()["detail"]
    assert detail["code"] == "credit_limit"
    assert Decimal(str(detail["would_owe"])) == Decimal("600.00")
    assert db_session.query(Invoice).filter(Invoice.customer_id == cust.id).count() == 1

    pay = client.post("/api/payments", json={
        "customer_id": cust.id, "date": "2026-07-10", "amount": 300,
        "allocations": [{"invoice_id": a.json()["id"], "amount": 300}],
    })
    assert pay.status_code == 201, pay.text

    b2 = _invoice(client, cust.id, 200)
    assert b2.status_code == 201, b2.text
    open_now = client.get(f"/api/invoices/{a.json()['id']}").json()
    assert Decimal(str(open_now["balance_due"])) == Decimal("100.00")
    assert Decimal(str(client.get(f"/api/invoices/{b2.json()['id']}").json()["balance_due"])) == Decimal("200.00")


def test_vendor_w9_and_1099_records(client, db_session, seed_accounts):
    sub = Vendor(name="Sub Without W9", is_active=True, vendor_type="sub", w9_on_file=False,
                 is_1099_vendor=True, is_1099_eligible=True)
    db_session.add(sub)
    db_session.commit()

    flagged = [r for r in compliance_report(db_session, None)["rows"] if r["vendor_id"] == sub.id]
    assert any(r["issue_key"] == "no_w9" for r in flagged)

    r = client.put(f"/api/vendors/{sub.id}", json={"w9_on_file": True})
    assert r.status_code == 200, r.text
    got = client.get(f"/api/vendors/{sub.id}").json()
    assert got["w9_on_file"] is True
    # the API carries is_1099_vendor; is_1099_eligible is a model flag the API does
    # not expose yet (noted in the M08.04 status)
    assert got["is_1099_vendor"] is True
    db_session.expire_all()
    flagged_after = [r for r in compliance_report(db_session, None)["rows"] if r["vendor_id"] == sub.id]
    assert not any(r["issue_key"] == "no_w9" for r in flagged_after)

"""3.5: the A/R Aging drills down from a customer to the invoices that make it up.

GET /api/reports/ar-aging/detail?customer_id=&as_of_date= lists each open invoice
with its age and bucket; `other` is the credits and journal lines the aging nets
off, so the invoices and `other` add up to the customer's total on the report.
"""

from app.models.contacts import Customer

AS_OF = "2026-12-31"


def _invoice(client, cid, number_date, due, amount):
    r = client.post(
        "/api/invoices",
        json={
            "customer_id": cid,
            "date": number_date,
            "due_date": due,
            "tax_rate": 0,
            "lines": [{"description": "Sign", "quantity": 1, "rate": amount}],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_the_detail_lists_each_open_invoice_with_age_and_bucket(
    client, db_session, seed_accounts
):
    cust = Customer(name="Drill Customer One", is_active=True)
    db_session.add(cust)
    db_session.commit()
    past = _invoice(client, cust.id, "2026-09-01", "2026-12-01", "100.00")  # 30 days past due
    current = _invoice(client, cust.id, "2026-12-20", "2027-01-19", "40.00")  # not yet due

    r = client.get(
        f"/api/reports/ar-aging/detail?customer_id={cust.id}&as_of_date={AS_OF}"
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["customer_name"] == "Drill Customer One"
    by_id = {i["invoice_id"]: i for i in body["invoices"]}
    assert by_id[past["id"]]["bucket"] == "over_30"
    assert by_id[past["id"]]["days_past_due"] == 30
    assert by_id[current["id"]]["bucket"] == "current"
    invoices_sum = sum(i["balance"] for i in body["invoices"])
    assert round(invoices_sum, 2) == 140.00
    assert round(body["total"], 2) == 140.00
    assert round(body["other"], 2) == 0.00


def test_the_detail_for_an_unknown_customer_is_404(client, seed_accounts):
    r = client.get(f"/api/reports/ar-aging/detail?customer_id=999999&as_of_date={AS_OF}")
    assert r.status_code == 404

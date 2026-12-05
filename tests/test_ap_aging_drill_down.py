"""4.5: the A/P Aging drills down from a vendor to the bills that make it up
(checklist 4.5).

GET /api/reports/ap-aging/detail?vendor_id=&as_of_date= lists each open bill
of the vendor with its age and the bucket it falls in. Credits and other
items that the aging nets off are one line, so the bills and that line add up
to the vendor's total on the A/P Aging report.
"""

from datetime import date, timedelta
from decimal import Decimal

from app.models.bills import Bill, BillStatus
from app.models.contacts import Vendor

AS_OF = date(2026, 9, 26)


def _bill(db_session, vendor, number, days_ago_dated, due_days_ago, amount):
    b = Bill(
        vendor_id=vendor.id,
        bill_number=number,
        date=AS_OF - timedelta(days=days_ago_dated),
        due_date=AS_OF - timedelta(days=due_days_ago),
        terms="Net 30",
        subtotal=Decimal(amount),
        tax_amount=Decimal("0"),
        total=Decimal(amount),
        amount_paid=Decimal("0"),
        balance_due=Decimal(amount),
        status=BillStatus.UNPAID,
    )
    db_session.add(b)
    db_session.flush()
    return b


def _vendor_row(client, name):
    body = client.get(f"/api/reports/ap-aging?as_of_date={AS_OF.isoformat()}").json()
    return next(x for x in body["items"] if x["vendor_name"] == name)


def test_the_detail_lists_each_open_bill_with_its_age_and_bucket(
    client, db_session, seed_accounts
):
    vendor = Vendor(name="Drill Vendor One", is_active=True)
    db_session.add(vendor)
    db_session.flush()
    _bill(db_session, vendor, "DRL-1", 75, 45, "100.00")  # 45 days past due
    _bill(db_session, vendor, "DRL-2", 10, -5, "40.00")  # not yet due
    db_session.commit()

    r = client.get(
        f"/api/reports/ap-aging/detail?vendor_id={vendor.id}"
        f"&as_of_date={AS_OF.isoformat()}"
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["vendor_name"] == "Drill Vendor One"
    by_number = {b["bill_number"]: b for b in body["bills"]}
    assert by_number["DRL-1"]["bucket"] == "over_60"
    assert by_number["DRL-1"]["days_past_due"] == 45
    assert Decimal(str(by_number["DRL-1"]["balance"])) == Decimal("100.00")
    assert by_number["DRL-2"]["bucket"] == "current"


def test_the_bills_and_other_items_add_up_to_the_vendors_total(
    client, db_session, seed_accounts
):
    vendor = Vendor(name="Drill Vendor Two", is_active=True)
    db_session.add(vendor)
    db_session.flush()
    _bill(db_session, vendor, "DRL-3", 75, 45, "777.24")
    db_session.commit()

    detail = client.get(
        f"/api/reports/ap-aging/detail?vendor_id={vendor.id}"
        f"&as_of_date={AS_OF.isoformat()}"
    ).json()
    row = _vendor_row(client, "Drill Vendor Two")
    bills_total = sum(Decimal(str(b["balance"])) for b in detail["bills"])
    other = Decimal(str(detail["other"]))
    assert bills_total + other == Decimal(str(row["total"]))


def test_a_vendor_id_is_required(client, seed_accounts):
    r = client.get(f"/api/reports/ap-aging/detail?as_of_date={AS_OF.isoformat()}")
    assert r.status_code == 422, r.text

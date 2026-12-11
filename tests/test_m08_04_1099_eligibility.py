"""M08.04: vendor 1099 eligibility and W-9 records feed the 1099 data.

Expected values are hand-computed from the scenario below. Amounts are far
above and below any reporting threshold, so the test does not depend on the
year's threshold figure.
"""

from decimal import Decimal

from app.models.contacts import Vendor
from app.services.form_1099 import compute_1099_data


def _vendor(client, name, **flags):
    r = client.post("/api/vendors", json={"name": name, **flags})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _paid(client, account_id, vendor_id, amount, day):
    bill = client.post(
        "/api/bills",
        json={
            "vendor_id": vendor_id,
            "bill_number": f"V{vendor_id}-{day}",
            "date": f"2026-05-{day:02d}",
            "lines": [{"account_id": account_id, "description": "Services", "quantity": 1, "rate": str(amount)}],
        },
    )
    assert bill.status_code == 201, bill.text
    pay = client.post(
        "/api/bill-payments",
        json={
            "vendor_id": vendor_id,
            "date": f"2026-05-{day:02d}",
            "amount": str(amount),
            "allocations": [{"bill_id": bill.json()["id"], "amount": str(amount)}],
        },
    )
    assert pay.status_code == 201, pay.text


def test_1099_data_carries_eligibility_and_the_w9_record(client, db_session, seed_accounts):
    acct = seed_accounts["6000"].id
    with_w9 = _vendor(client, "Acme Electric", is_1099_vendor=True, vendor_1099_type="NEC", w9_on_file=True)
    no_w9 = _vendor(client, "Birch Hauling", is_1099_vendor=True, vendor_1099_type="NEC", w9_on_file=False)
    not_1099 = _vendor(client, "Cedar Printing")
    _paid(client, acct, with_w9, Decimal("5000.00"), 4)
    _paid(client, acct, no_w9, Decimal("4000.00"), 5)
    _paid(client, acct, not_1099, Decimal("6000.00"), 6)

    rows = compute_1099_data(db_session, 2026)
    by_vendor = {r["vendor_id"]: r for r in rows}

    # the non-1099 vendor is never on the 1099 data
    assert not_1099 not in by_vendor
    assert by_vendor[with_w9]["w9_on_file"] is True
    assert by_vendor[with_w9]["reportable"] is True
    assert Decimal(str(by_vendor[with_w9]["total_paid"])) == Decimal("5000.00")
    assert by_vendor[no_w9]["w9_on_file"] is False
    assert by_vendor[no_w9]["reportable"] is True
    assert Decimal(str(by_vendor[no_w9]["total_paid"])) == Decimal("4000.00")


def test_a_vendor_loses_its_1099_flag_when_it_is_unset(client, db_session):
    vid = _vendor(client, "Flag Co", is_1099_vendor=True, vendor_1099_type="NEC", w9_on_file=True)
    r = client.put(f"/api/vendors/{vid}", json={"is_1099_vendor": False, "name": "Flag Co"})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    v = db_session.get(Vendor, vid)
    assert v.is_1099_vendor is False
    assert v.vendor_1099_type in (None, "")

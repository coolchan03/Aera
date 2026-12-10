"""M10.03 (extension): cash and accrual for a bill settled across year-end.

A bill dated 2025-12-01 for 600.00 expense, paid 250.00 on 2026-01-20 and
the balance 350.00 on 2026-02-10. Expected independently:
- accrual: 600.00 expense in 2025, 0 in 2026;
- cash: 0 expense in 2025, 250.00 in 2026 (January) + 350.00 in 2026 (February) = 600.00 in 2026.
Credits, prepayments, inventory and fees are not covered here.
"""

from app.models.contacts import Vendor
from app.models.accounts import Account


def _expense_account_id(db_session):
    acct = db_session.query(Account).filter(Account.name == "Office Supplies").first()
    return acct.id if acct else None


def test_bill_settled_across_year_end_on_both_bases(client, db_session, seed_accounts):
    v = Vendor(name="Settle Vendor", is_active=True)
    db_session.add(v)
    db_session.commit()
    bill = client.post("/api/bills", json={
        "vendor_id": v.id, "date": "2025-12-01", "terms": "Net 30",
        "lines": [{"description": "Supplies", "amount": 600, "account_id": seed_accounts["6000"].id}],
    })
    assert bill.status_code == 201, bill.text
    bid = bill.json()["id"]
    for when, amt in (("2026-01-20", 250), ("2026-02-10", 350)):
        pay = client.post("/api/bill-payments", json={
            "vendor_id": v.id, "date": when, "amount": amt, "method": "Check",
            "allocations": [{"bill_id": bid, "amount": amt}],
        })
        assert pay.status_code == 201, pay.text

    def expense(year, basis):
        pl = client.get(f"/api/reports/profit-loss?start_date={year}-01-01&end_date={year}-12-31&basis={basis}").json()
        return round(pl["total_expenses"], 2)

    assert expense(2025, "accrual") == 600.0
    assert expense(2026, "accrual") == 0.0
    assert expense(2025, "cash") == 0.0
    assert expense(2026, "cash") == 600.0

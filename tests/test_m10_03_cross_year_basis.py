"""M10.03: cash and accrual across a year-end partial settlement.

An invoice dated in one year and paid in part in the next is income in the
year it was billed on the accrual basis and income in the year the cash came
in on the cash basis. Expected figures are hand-computed from the scenario.
"""

from decimal import Decimal

from tests.test_cash_basis import _amount, _invoice, _item, _payment, _pl

D = Decimal


def test_a_partial_payment_across_the_year_end_moves_income_by_basis(
    client, db_session, seed_accounts, seed_customer
):
    cust = seed_customer.id
    service = _item(client, "Service", "4000")
    # billed 20 Dec 2025: 1000.00 of 4000 Service income
    inv = _invoice(client, cust, "2025-12-20", [{"rate": 1000, "item_id": service["id"]}])
    assert D(str(inv["total"])) == D("1000.00")
    # 400.00 comes in 15 Jan 2026; 600.00 is still owed
    _payment(client, cust, "2026-01-15", 400, [(inv["id"], 400)])

    # accrual: all 1000.00 belongs to 2025, nothing to 2026
    assert _amount(_pl(client, "2025-01-01", "2025-12-31"), "4000") == D("1000.00")
    assert _amount(_pl(client, "2026-01-01", "2026-12-31"), "4000") == D("0.00")

    # cash: 2025 had no cash; 2026 has the 400.00 that landed
    assert _amount(_pl(client, "2025-01-01", "2025-12-31", basis="cash"), "4000") == D("0.00")
    assert _amount(_pl(client, "2026-01-01", "2026-12-31", basis="cash"), "4000") == D("400.00")

    # the invoice still shows 600.00 open after the year end
    open_inv = client.get(f"/api/invoices/{inv['id']}").json()
    assert D(str(open_inv["balance_due"])) == D("600.00")

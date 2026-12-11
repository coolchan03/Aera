"""M08.01: customers, vendors, invoices and bills reconcile to the open
balances in the general ledger.

Expected values are hand-computed from the scenario below. The general-ledger
side is summed from the transaction lines, not read from the aging reports.
"""

from decimal import Decimal

from app.models.accounts import Account
from app.models.transactions import TransactionLine
from app.services.control_accounts import PAYABLE, RECEIVABLE

EXPENSE = "6300"  # Insurance


def _customer(client, name):
    r = client.post("/api/customers", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _vendor(client, name):
    r = client.post("/api/vendors", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _invoice(client, cid, amount, day):
    r = client.post(
        "/api/invoices",
        json={
            "customer_id": cid,
            "date": day,
            "tax_rate": 0,
            "lines": [{"description": "work", "quantity": 1, "rate": amount, "line_order": 0}],
        },
    )
    assert r.status_code == 201, r.text


def _bill(client, vid, amount, day, number, account_id):
    r = client.post(
        "/api/bills",
        json={
            "vendor_id": vid,
            "bill_number": number,
            "date": day,
            "terms": "Net 30",
            "tax_rate": 0,
            "lines": [{"description": "service", "account_id": account_id, "quantity": 1, "rate": amount}],
        },
    )
    assert r.status_code == 201, r.text


def _gl_balance(db, number):
    acct = db.query(Account).filter(Account.account_number == number).one()
    db.expire_all()
    lines = db.query(TransactionLine).filter(TransactionLine.account_id == acct.id).all()
    return sum((Decimal(str(ln.debit or 0)) - Decimal(str(ln.credit or 0))) for ln in lines)


def test_open_balances_tie_to_the_general_ledger(client, db_session, seed_accounts):
    expense_id = seed_accounts[EXPENSE].id

    alpha = _customer(client, "Alpha Co")
    beta = _customer(client, "Beta Co")
    _invoice(client, alpha, "500.00", "2026-01-05")
    _invoice(client, alpha, "250.00", "2026-02-10")
    _invoice(client, beta, "125.00", "2026-02-20")

    gamma = _vendor(client, "Gamma Supply")
    delta = _vendor(client, "Delta Parts")
    _bill(client, gamma, "300.00", "2026-02-01", "G-100", expense_id)
    _bill(client, delta, "80.00", "2026-02-15", "D-200", expense_id)

    # Open A/R: 500 + 250 + 125 = 875.00 (Alpha 750.00, Beta 125.00)
    ar = client.get("/api/reports/ar-aging").json()
    assert Decimal(str(ar["totals"]["total"])) == Decimal("875.00")
    assert _gl_balance(db_session, RECEIVABLE) == Decimal("875.00")

    # Open A/P: 300 + 80 = 380.00
    ap = client.get("/api/reports/ap-aging", params={"as_of_date": "2026-12-31"}).json()
    assert Decimal(str(ap["totals"]["total"])) == Decimal("380.00")
    assert _gl_balance(db_session, PAYABLE) == Decimal("-380.00")

    # the whole ledger still balances
    tb = client.get(
        "/api/reports/trial-balance?start_date=2020-01-01&end_date=2030-12-31"
    ).json()
    assert Decimal(str(tb["total_debit"])) == Decimal(str(tb["total_credit"]))

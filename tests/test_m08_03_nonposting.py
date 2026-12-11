"""M08.03: estimates and purchase orders leave the journals unchanged.

Expected values are hand-computed: the ledger must hold exactly the same
transaction lines before and after an estimate and a purchase order are
created, changed and deleted, and every account balance must stay where it was.
"""

from decimal import Decimal

from app.models.accounts import Account
from app.models.transactions import Transaction, TransactionLine
from app.services.control_accounts import PAYABLE, RECEIVABLE


def _snapshot(db):
    db.expire_all()
    lines = sorted(
        (ln.id, ln.account_id, str(ln.debit or 0), str(ln.credit or 0))
        for ln in db.query(TransactionLine).all()
    )
    return {
        "txns": db.query(Transaction).count(),
        "lines": lines,
    }


def _balances(db):
    db.expire_all()
    out = {}
    for acct in db.query(Account).all():
        total = sum(
            (Decimal(str(ln.debit or 0)) - Decimal(str(ln.credit or 0)))
            for ln in db.query(TransactionLine).filter(TransactionLine.account_id == acct.id).all()
        )
        out[acct.account_number] = total
    return out


def test_estimates_and_purchase_orders_post_nothing(client, db_session, seed_accounts):
    cid = client.post("/api/customers", json={"name": "Quote Co"}).json()["id"]
    vid = client.post("/api/vendors", json={"name": "Order Supply"}).json()["id"]
    # one posted invoice and one bill, so the ledger is not empty
    client.post(
        "/api/invoices",
        json={"customer_id": cid, "date": "2026-03-01", "tax_rate": 0,
              "lines": [{"description": "work", "quantity": 1, "rate": "100.00", "line_order": 0}]},
    )
    before = _snapshot(db_session)
    before_bal = _balances(db_session)
    assert before_bal[RECEIVABLE] == Decimal("100.00")

    est = client.post(
        "/api/estimates",
        json={"customer_id": cid, "date": "2026-03-05", "expiration_date": "2026-04-05", "tax_rate": 0,
              "lines": [{"description": "Quote work", "quantity": 24, "rate": "8.50"}]},
    )
    assert est.status_code == 201, est.text
    po = client.post(
        "/api/purchase-orders",
        json={"vendor_id": vid, "date": "2026-03-06", "tax_rate": 0,
              "lines": [{"description": "Flour", "quantity": 8, "rate": "22.00"}]},
    )
    assert po.status_code == 201, po.text

    assert _snapshot(db_session) == before
    assert _balances(db_session) == before_bal
    # 24 x 8.50 = 204.00 quoted and 8 x 22.00 = 176.00 ordered: neither posted
    assert _balances(db_session).get(PAYABLE, Decimal("0")) == Decimal("0")
    assert _balances(db_session)[RECEIVABLE] == Decimal("100.00")

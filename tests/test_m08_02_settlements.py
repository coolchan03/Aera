"""M08.02: partial and multiple payments, an unapplied remainder applied later,
with settlement lineage on each payment.

Expected values are hand-computed from the scenario below. The ledger side is
summed from the transaction lines, not read from the payment or invoice rows.
"""

from decimal import Decimal

from app.models.credit_memos import CreditApplication, CreditMemo
from app.models.payments import Payment, PaymentAllocation
from app.models.transactions import Transaction, TransactionLine
from app.models.accounts import Account
from app.services.control_accounts import RECEIVABLE

CASH = "1000"


def _money(v):
    return Decimal(str(v))


def _gl(db, number):
    acct = db.query(Account).filter(Account.account_number == number).one()
    db.expire_all()
    lines = db.query(TransactionLine).filter(TransactionLine.account_id == acct.id).all()
    return sum((Decimal(str(ln.debit or 0)) - Decimal(str(ln.credit or 0))) for ln in lines)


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
    return r.json()["id"]


def _pay(client, cid, amount, day, allocations, cash_id):
    r = client.post(
        "/api/payments",
        json={
            "customer_id": cid,
            "date": day,
            "amount": amount,
            "method": "check",
            "deposit_to_account_id": cash_id,
            "allocations": [{"invoice_id": i, "amount": a} for i, a in allocations],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_partial_and_multiple_payments_settle_an_invoice_and_keep_the_lineage(
    client, db_session, seed_accounts
):
    cash_id = seed_accounts[CASH].id
    cid = client.post("/api/customers", json={"name": "Settle Co"}).json()["id"]
    inv1 = _invoice(client, cid, "500.00", "2026-01-05")
    inv2 = _invoice(client, cid, "80.00", "2026-01-06")

    p1 = _pay(client, cid, "200.00", "2026-01-20", [(inv1, "200.00")], cash_id)
    p2 = _pay(client, cid, "150.00", "2026-02-01", [(inv1, "150.00")], cash_id)
    # 200 received, 150 to invoice 1 and 50 held back as a credit
    p3 = _pay(client, cid, "200.00", "2026-02-10", [(inv1, "150.00")], cash_id)
    assert _money(p3["unapplied"]) == Decimal("50.00")

    # invoice 1: 500 - 200 - 150 - 150 = 0, paid in full by three payments
    inv = client.get(f"/api/invoices/{inv1}").json()
    assert _money(inv["balance_due"]) == Decimal("0.00")
    assert _money(inv["amount_paid"]) == Decimal("500.00")

    # apply the held 50 to invoice 2 (80): 80 - 50 = 30 still open
    r = client.post(
        f"/api/payments/{p3['id']}/apply",
        json={"allocations": [{"invoice_id": inv2, "amount": "50.00"}]},
    )
    assert r.status_code == 200, r.text
    assert _money(r.json()["unapplied"]) == Decimal("0.00")
    assert _money(client.get(f"/api/invoices/{inv2}").json()["balance_due"]) == Decimal("30.00")

    # the ledger: cash in 200 + 150 + 200 = 550; A/R 580 billed less 550 received = 30 open
    assert _gl(db_session, CASH) == Decimal("550.00")
    assert _gl(db_session, RECEIVABLE) == Decimal("30.00")

    # lineage: each payment names the invoices it settled, and in what amounts
    lineage = {
        p["id"]: sorted((a["invoice_id"], _money(a["amount"])) for a in p["allocations"])
        for p in (
            client.get(f"/api/payments/{p1['id']}").json(),
            client.get(f"/api/payments/{p2['id']}").json(),
            client.get(f"/api/payments/{p3['id']}").json(),
        )
    }
    assert lineage[p1["id"]] == [(inv1, Decimal("200.00"))]
    assert lineage[p2["id"]] == [(inv1, Decimal("150.00"))]
    assert lineage[p3["id"]] == sorted([(inv1, Decimal("150.00")), (inv2, Decimal("50.00"))])


def test_credit_memo_payment_and_bank_deposit_share_the_authoritative_records(
    client, db_session, seed_accounts, seed_customer
):
    """Credits live in credit memo/application rows; deposits link payment GL lines."""
    invoice_id = _invoice(client, seed_customer.id, "200.00", "2026-03-01")
    memo_response = client.post(
        "/api/credit-memos",
        json={
            "customer_id": seed_customer.id,
            "original_invoice_id": invoice_id,
            "date": "2026-03-05",
            "tax_rate": 0,
            "lines": [{"description": "Returned work", "quantity": 1, "rate": 40}],
        },
    )
    assert memo_response.status_code == 201, memo_response.text
    memo_id = memo_response.json()["id"]
    assert _money(memo_response.json()["balance_remaining"]) == Decimal("40.00")

    applied = client.post(
        f"/api/credit-memos/{memo_id}/apply",
        json={"invoice_id": invoice_id, "amount": "40.00"},
    )
    assert applied.status_code == 200, applied.text
    payment = _pay(
        client,
        seed_customer.id,
        "160.00",
        "2026-03-10",
        [(invoice_id, "160.00")],
        seed_accounts["1200"].id,
    )

    pending = client.get("/api/deposits/pending")
    assert pending.status_code == 200, pending.text
    payment_line = next(
        row
        for row in pending.json()
        if row["transaction_id"] == db_session.get(Payment, payment["id"]).transaction_id
    )
    deposit = client.post(
        "/api/deposits",
        json={
            "deposit_to_account_id": seed_accounts["1000"].id,
            "date": "2026-03-12",
            "total": "160.00",
            "reference": "BANK-DEP-1",
            "line_ids": [payment_line["transaction_line_id"]],
        },
    )
    assert deposit.status_code == 200, deposit.text

    db_session.expire_all()
    memo = db_session.get(CreditMemo, memo_id)
    credit_application = (
        db_session.query(CreditApplication).filter_by(credit_memo_id=memo_id).one()
    )
    saved_payment = db_session.get(Payment, payment["id"])
    payment_application = (
        db_session.query(PaymentAllocation)
        .filter_by(payment_id=saved_payment.id, invoice_id=invoice_id)
        .one()
    )
    deposit_transaction_id = deposit.json()["transaction_id"]
    deposited_line = db_session.get(TransactionLine, payment_line["transaction_line_id"])
    assert memo.balance_remaining == Decimal("0.00")
    assert credit_application.amount == Decimal("40.00")
    assert payment_application.amount == Decimal("160.00")
    assert deposited_line.deposit_transaction_id == deposit_transaction_id
    assert db_session.get(Transaction, deposit_transaction_id).source_type == "deposit"

    assert _money(client.get(f"/api/invoices/{invoice_id}").json()["balance_due"]) == 0
    assert _gl(db_session, "1200") == Decimal("0.00")
    assert _gl(db_session, "1000") == Decimal("160.00")
    assert _gl(db_session, RECEIVABLE) == Decimal("0.00")

"""Merchant fees on the cash basis (docs/design/cash-basis.md, "Merchant fees").

Hand-computed fixture: a 200.00 Stripe payment captured in July 2026 with a
6.30 processor fee, paid out in August 2026 as 193.70 net.
- Gross is income at face value (200.00); the fee is not netted into revenue.
- The fee is an expense of the payout's period: 0 in July, 6.30 in August.
- Recorded July gross for Stripe is 200.00 (a voided 100.00 and a Square 50.00
  are excluded). A reported 1099-K gross of 200.00 is ok; 210.00 is an exception
  of 10.00, with nothing adjusted on either side.
"""

from datetime import date
from decimal import Decimal

import pytest

from app.models.contacts import Customer
from app.models.invoices import Invoice, InvoiceStatus
from app.models.payments import Payment
from app.models.transactions import Transaction, TransactionLine
from app.services.payments.clearing import clearing_account_id, fee_account_id
from app.services.payments.recorder import record_provider_payment
from app.services.settings_service import set_setting


def _invoice(client, db_session, number, total):
    """An invoice posted through the API, so its income reaches the ledger."""
    c = Customer(name=f"Fee {number}", is_active=True)
    db_session.add(c)
    db_session.commit()
    r = client.post("/api/invoices", json={
        "customer_id": c.id, "date": "2026-07-01", "terms": "Net 30", "tax_rate": "0",
        "lines": [{"description": f"Sale {number}", "quantity": 1, "rate": total}],
    })
    assert r.status_code == 201, r.text
    return db_session.get(Invoice, r.json()["id"])


def _capture(db_session, inv, ref, amount, fee=None, provider="stripe", when=None):
    record_provider_payment(
        db_session, provider, provider.title(), inv.id, ref, Decimal(amount),
        fee=Decimal(fee) if fee else None,
    )
    payment = db_session.query(Payment).filter(Payment.reference == ref).one()
    if when is not None:
        payment.date = when
        payment.transaction.date = when
        db_session.commit()
    return payment


def _fee_net(db_session, provider="stripe"):
    fee_id = fee_account_id(db_session, provider)
    lines = db_session.query(TransactionLine).filter(TransactionLine.account_id == fee_id).all()
    return sum((ln.debit or Decimal("0")) - (ln.credit or Decimal("0")) for ln in lines)


def _expenses(client, start, end):
    r = client.get(f"/api/reports/profit-loss?start_date={start}&end_date={end}&basis=accrual").json()
    return round(r["total_expenses"], 2)


def test_gross_is_income_and_the_fee_waits_for_the_payout_period(client, db_session, seed_accounts):
    set_setting(db_session, "stripe_clearing_enabled", "true")
    db_session.commit()
    inv = _invoice(client, db_session, "FEE-1", "200.00")
    _capture(db_session, inv, "cs_fee_1", "200.00", fee="6.30", when=date(2026, 7, 10))

    # July (capture): gross on clearing at face value, no fee yet
    clearing_id = clearing_account_id(db_session, "stripe")
    assert _fee_net(db_session) == Decimal("0")
    assert _expenses(client, "2026-07-01", "2026-07-31") == 0.0

    # August payout: net 193.70 to the bank, fee 6.30 booked in the payout entry
    r = client.post("/api/payments/stripe/payout", json={
        "date": "2026-08-05", "bank_account_id": seed_accounts["1000"].id,
        "net": "193.70", "fee": "6.30",
    })
    assert r.status_code == 200, r.text
    assert _fee_net(db_session) == Decimal("6.30")
    assert _expenses(client, "2026-08-01", "2026-08-31") == 6.30
    assert _expenses(client, "2026-07-01", "2026-07-31") == 0.0

    # gross stays whole on the clearing account until the payout clears it
    clearing = db_session.query(TransactionLine).filter(TransactionLine.account_id == clearing_id).all()
    assert sum((ln.debit or 0) - (ln.credit or 0) for ln in clearing) == Decimal("0.00")

    # the 200.00 face value is income on the invoice, not reduced by the fee
    pl = client.get("/api/reports/profit-loss?start_date=2026-07-01&end_date=2026-07-31&basis=accrual").json()
    assert round(pl["total_operating_income"], 2) == 200.0


def test_processor_gross_matches_recorded_gross(client, db_session, seed_accounts):
    set_setting(db_session, "stripe_clearing_enabled", "true")
    db_session.commit()
    inv = _invoice(client, db_session, "FEE-2", "200.00")
    _capture(db_session, inv, "cs_rec_1", "200.00", when=date(2026, 7, 10))
    inv2 = _invoice(client, db_session, "FEE-3", "100.00")
    voided = _capture(db_session, inv2, "cs_rec_void", "100.00", when=date(2026, 7, 12))
    voided.is_voided = True
    db_session.commit()
    inv3 = _invoice(client, db_session, "FEE-5", "50.00")
    _capture(db_session, inv3, "sq_rec_1", "50.00", provider="square", when=date(2026, 7, 12))

    ok = client.get("/api/payments/processor-reconciliation?provider=stripe"
                    "&start_date=2026-07-01&end_date=2026-07-31&reported_gross=200.00").json()
    assert ok["recorded_gross"] == "200.00"
    assert ok["difference"] == "0.00" and ok["status"] == "ok"


def test_a_1099k_difference_is_an_exception_with_no_adjustment(client, db_session, seed_accounts):
    set_setting(db_session, "stripe_clearing_enabled", "true")
    db_session.commit()
    inv = _invoice(client, db_session, "FEE-4", "200.00")
    _capture(db_session, inv, "cs_exc_1", "200.00", when=date(2026, 7, 10))

    def ledger_lines():
        return db_session.query(TransactionLine).count()

    before = ledger_lines()
    bad = client.get("/api/payments/processor-reconciliation?provider=stripe"
                     "&start_date=2026-07-01&end_date=2026-07-31&reported_gross=210.00").json()
    assert bad["recorded_gross"] == "200.00"
    assert bad["reported_gross"] == "210.00"
    assert bad["difference"] == "10.00"
    assert bad["status"] == "exception"
    assert bad["adjusted"] is False
    assert ledger_lines() == before


def test_reconciliation_refuses_an_unknown_provider(client):
    r = client.get("/api/payments/processor-reconciliation?provider=bogus"
                   "&start_date=2026-07-01&end_date=2026-07-31&reported_gross=0")
    assert r.status_code == 400

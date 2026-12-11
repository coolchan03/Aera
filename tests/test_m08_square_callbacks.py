"""M08.05(b): Square callbacks are verified, and a repeated delivery posts once.

Hand-computed fixture: invoice 123.45 with a Square order. One verified
callback for 123.45 records one payment and one ledger entry. A second, identical
delivery returns already_processed and adds nothing. A callback with a tampered
body is refused and records nothing.
"""

import json
from datetime import date
from decimal import Decimal

from app.models.contacts import Customer
from app.models.invoices import Invoice, InvoiceStatus
from app.models.payments import Payment
from app.models.transactions import Transaction
from app.services.payments.square import webhook_signature
from app.services.settings_service import set_setting

URL = "https://books.example/api/payments/square/webhook"
KEY = "sig-key-dup"


def _settings(db_session):
    for key, value in {
        "square_enabled": "true", "square_environment": "sandbox",
        "square_access_token": "sq-token", "square_location_id": "LOC9",
        "square_webhook_signature_key": KEY, "square_notification_url": URL,
        "square_clearing_enabled": "false",
    }.items():
        set_setting(db_session, key, value)
    db_session.commit()


def _invoice(db_session):
    c = Customer(name="Square Dup", is_active=True)
    db_session.add(c)
    db_session.flush()
    inv = Invoice(
        invoice_number="SQ-DUP", customer_id=c.id, date=date(2026, 7, 1),
        status=InvoiceStatus.SENT, subtotal=Decimal("123.45"), tax_rate=Decimal("0"),
        tax_amount=Decimal("0"), total=Decimal("123.45"), amount_paid=Decimal("0"),
        balance_due=Decimal("123.45"), payment_token="tok-sq-dup",
        checkout_provider="square", checkout_external_id="ORDER-DUP",
    )
    db_session.add(inv)
    db_session.commit()
    return inv


def _body(amount=12345):
    return json.dumps({
        "type": "payment.updated",
        "data": {"object": {"payment": {
            "status": "COMPLETED", "order_id": "ORDER-DUP",
            "amount_money": {"amount": amount, "currency": "USD"},
        }}},
    }).encode()


def _post(client, body, sig=None):
    sig = sig or webhook_signature(KEY, URL, body)
    return client.post("/api/payments/square/webhook", content=body,
                       headers={"x-square-hmacsha256-signature": sig})


def test_verified_duplicate_callback_records_once(client, db_session, seed_accounts):
    _settings(db_session)
    inv = _invoice(db_session)
    body = _body()

    first = _post(client, body)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "payment_recorded"
    second = _post(client, body)
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "already_processed"

    payments = db_session.query(Payment).filter(Payment.reference == "ORDER-DUP").all()
    assert len(payments) == 1
    assert payments[0].amount == Decimal("123.45")
    assert db_session.query(Transaction).filter(Transaction.source_type == "payment",
                                                Transaction.source_id == payments[0].id).count() == 1
    db_session.refresh(inv)
    assert inv.balance_due == Decimal("0.00")


def test_tampered_callback_is_refused_and_records_nothing(client, db_session, seed_accounts):
    _settings(db_session)
    inv = _invoice(db_session)
    body = _body()
    sig = webhook_signature(KEY, URL, body)
    tampered = _body(amount=99999)  # a larger amount than the signed body
    r = _post(client, tampered, sig=sig)
    assert r.status_code in (400, 401, 403), r.text
    assert db_session.query(Payment).filter(Payment.reference == "ORDER-DUP").count() == 0
    db_session.refresh(inv)
    assert inv.balance_due == Decimal("123.45")

"""Customer and vendor filters reach the P&L and Balance Sheet totals (Section 17)."""

from datetime import date
from decimal import Decimal

from app.models.contacts import Customer, Vendor
from app.models.transactions import Transaction, TransactionLine


def _sale(db_session, a, amount, customer_id=None, vendor_id=None):
    txn = Transaction(date=date(2026, 3, 1), description="sale", source_type="manual", vendor_id=vendor_id)
    db_session.add(txn)
    db_session.flush()
    amt = Decimal(amount)
    db_session.add(TransactionLine(transaction_id=txn.id, account_id=a["1000"].id, debit=amt, credit=Decimal("0"), customer_id=customer_id))
    db_session.add(TransactionLine(transaction_id=txn.id, account_id=a["4000"].id, debit=Decimal("0"), credit=amt, customer_id=customer_id))
    db_session.commit()


PL = "/api/reports/profit-loss?start_date=2026-01-01&end_date=2026-12-31"


def test_profit_loss_filters_by_customer(client, db_session, seed_accounts):
    c = Customer(name="Tenant A")
    db_session.add(c)
    db_session.commit()
    _sale(db_session, seed_accounts, "100.00", customer_id=c.id)
    _sale(db_session, seed_accounts, "40.00", customer_id=None)
    assert client.get(PL).json()["net_operating_income"] == 140.0
    only = client.get(f"{PL}&customer_id={c.id}").json()
    assert only["net_operating_income"] == 100.0


def test_profit_loss_filters_by_vendor_on_the_header(client, db_session, seed_accounts):
    v = Vendor(name="Acme Supplies")
    db_session.add(v)
    db_session.commit()
    _sale(db_session, seed_accounts, "25.00", vendor_id=None)
    _sale(db_session, seed_accounts, "60.00", vendor_id=v.id)
    assert client.get(f"{PL}&vendor_id={v.id}").json()["net_operating_income"] == 60.0


def test_balance_sheet_filters_by_customer(client, db_session, seed_accounts):
    c = Customer(name="Tenant B")
    db_session.add(c)
    db_session.commit()
    _sale(db_session, seed_accounts, "70.00", customer_id=c.id)
    _sale(db_session, seed_accounts, "30.00", customer_id=None)
    bs = client.get(f"/api/reports/balance-sheet?as_of_date=2026-12-31&customer_id={c.id}").json()
    assert bs["total_assets"] == 70.0


def test_bad_customer_id_is_refused(client):
    assert client.get(f"{PL}&customer_id=0").status_code == 422

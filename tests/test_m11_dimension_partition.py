"""M11.02: each split dimension filters and groups the P&L so the parts add back to the total.

Sales are tagged by class, customer and job on their lines. Filtering by one
value gives that part; the parts plus the untagged remainder equal the total.
"""

from datetime import date
from decimal import Decimal

from app.models.classes import TxnClass
from app.models.contacts import Customer
from app.models.transactions import Transaction, TransactionLine

PL = "/api/reports/profit-loss?start_date=2026-01-01&end_date=2026-12-31"


def _sale(db_session, a, amount, class_id=None, customer_id=None):
    t = Transaction(date=date(2026, 5, 1), description="sale", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["1000"].id, debit=Decimal(amount), credit=Decimal("0"),
                                   class_id=class_id, customer_id=customer_id))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["4000"].id, debit=Decimal("0"), credit=Decimal(amount),
                                   class_id=class_id, customer_id=customer_id))
    db_session.commit()


def test_class_and_customer_partitions_add_back_to_the_total(client, db_session, seed_accounts):
    north = TxnClass(name="North")
    c1 = Customer(name="Alpha", is_active=True)
    c2 = Customer(name="Beta", is_active=True)
    db_session.add_all([north, c1, c2])
    db_session.commit()
    _sale(db_session, seed_accounts, "100", class_id=north.id, customer_id=c1.id)
    _sale(db_session, seed_accounts, "60", class_id=None, customer_id=c2.id)
    _sale(db_session, seed_accounts, "40", class_id=None, customer_id=None)

    total = client.get(PL).json()["net_operating_income"]
    assert total == 200.0

    by_class = client.get(f"{PL}&class_id={north.id}").json()["net_operating_income"]
    assert by_class == 100.0

    by_customer = [client.get(f"{PL}&customer_id={c.id}").json()["net_operating_income"] for c in (c1, c2)]
    assert by_customer == [100.0, 60.0]
    assert sum(by_customer) + 40.0 == total


def test_vendor_partition_on_the_header(client, db_session, seed_accounts):
    from app.models.contacts import Vendor
    v = Vendor(name="Supplier One")
    db_session.add(v)
    db_session.commit()
    t = Transaction(date=date(2026, 5, 2), description="bill", source_type="manual", vendor_id=v.id)
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=seed_accounts["6000"].id, debit=Decimal("25"), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=seed_accounts["1000"].id, debit=Decimal("0"), credit=Decimal("25")))
    db_session.commit()
    only = client.get(f"{PL}&vendor_id={v.id}").json()["net_operating_income"]
    assert only == -25.0

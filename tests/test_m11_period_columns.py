"""M11.01: the P&L renders annual 2022-2025, monthly, quarterly and arbitrary comparative periods.

Each column's total equals the plain P&L for that column's dates, so the grids
agree with the statements.
"""

from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine


def _sale(db_session, a, when, amount):
    t = Transaction(date=when, description="sale", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["1000"].id, debit=Decimal(amount), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["4000"].id, debit=Decimal("0"), credit=Decimal(amount)))
    db_session.commit()


def _total(pl):
    return round(pl["net_operating_income"], 2)


def test_annual_columns_for_2022_to_2025(client, db_session, seed_accounts):
    for year, amount in ((2022, "100"), (2023, "200"), (2024, "300"), (2025, "400")):
        _sale(db_session, seed_accounts, date(year, 6, 1), amount)
    pl = client.get("/api/reports/profit-loss?start_date=2022-01-01&end_date=2025-12-31&columns=selected_years&years=2022,2023,2024,2025").json()
    labels = [c.get("label") or c.get("key") for c in pl["columns"]]
    assert len(labels) == 4
    sales = [a for a in pl["accounts"]["income"] if a["account_number"] == "4000"][0]
    assert sales["amounts"] == [100.0, 200.0, 300.0, 400.0]
    assert sales["total"] == 1000.0


def test_monthly_and_quarterly_columns_match_the_plain_statement(client, db_session, seed_accounts):
    _sale(db_session, seed_accounts, date(2026, 1, 10), "50")
    _sale(db_session, seed_accounts, date(2026, 2, 10), "70")
    _sale(db_session, seed_accounts, date(2026, 4, 10), "30")
    for basis in ("month", "quarter"):
        pl = client.get(f"/api/reports/profit-loss?start_date=2026-01-01&end_date=2026-06-30&columns={basis}").json()
        sales = [a for a in pl["accounts"]["income"] if a["account_number"] == "4000"][0]
        assert round(sum(sales["amounts"]), 2) == sales["total"] == 150.0
    plain = client.get("/api/reports/profit-loss?start_date=2026-01-01&end_date=2026-06-30").json()
    assert _total(plain) == 150.0


def test_arbitrary_comparative_period_matches_its_own_statement(client, db_session, seed_accounts):
    _sale(db_session, seed_accounts, date(2025, 3, 5), "120")
    _sale(db_session, seed_accounts, date(2026, 3, 5), "90")
    cur = client.get("/api/reports/profit-loss?start_date=2026-03-01&end_date=2026-03-31").json()
    prior = client.get("/api/reports/profit-loss?start_date=2025-03-01&end_date=2025-03-31").json()
    assert _total(cur) == 90.0
    assert _total(prior) == 120.0
    grid = client.get("/api/reports/profit-loss?start_date=2025-03-01&end_date=2026-03-31&columns=selected_years&years=2025,2026").json()
    sales = [a for a in grid["accounts"]["income"] if a["account_number"] == "4000"][0]
    assert sales["amounts"] == [120.0, 90.0]

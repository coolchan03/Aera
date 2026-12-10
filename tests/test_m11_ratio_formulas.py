"""M11.03: ratios and safe formulas evaluate over real P&L rows; invalid formulas are rejected."""

from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine


def test_gross_margin_ratio_from_real_pl_rows(client, db_session, seed_accounts):
    a = seed_accounts
    t = Transaction(date=date(2026, 4, 1), description="sale", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["1000"].id, debit=Decimal("200"), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["4000"].id, debit=Decimal("0"), credit=Decimal("200")))
    db_session.commit()
    pl = client.get("/api/reports/profit-loss?start_date=2026-01-01&end_date=2026-12-31").json()
    rows = {"income": pl["total_operating_income"], "cogs": pl["total_cogs"], "expenses": pl["total_operating_expenses"]}
    r = client.post("/api/reports/formulas/evaluate", json={"formula": "(income - cogs) / income * 100", "rows": rows})
    assert r.status_code == 200
    assert r.json()["value"] == 100.0


def test_zero_denominator_ratio_is_null_not_an_error(client):
    r = client.post("/api/reports/formulas/evaluate", json={"formula": "income / expenses", "rows": {"income": 5, "expenses": 0}})
    assert r.status_code == 200 and r.json()["value"] is None


def test_invalid_and_unsafe_formulas_are_rejected(client):
    for bad in ("__import__('os').system('x')", "income ** 2", "a and b", "income.real"):
        r = client.post("/api/reports/formulas/evaluate", json={"formula": bad, "rows": {"income": 1}})
        assert r.status_code == 422, bad

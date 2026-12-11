"""M12.06: profitability, minimum-balance and ROI goals, checked against
hand-computed values.

Fixture (cash account 1000, sales 4000, expense 6000, manual entries):
- 2026-01-15 sale 1000.00; 2026-01-20 expense 300.00 -> month-end cash 700.00
- 2026-02-10 sale 500.00;  2026-02-25 expense 800.00 -> month-end cash 400.00
- 2026-03-05 sale 200.00 -> month-end cash 600.00
Q1 2026 net income 600.00 (1700.00 income less 1100.00 expenses).
Lowest month-end bank balance 400.00.

Goals and expected results:
- profit: baseline 300, target 500. Progress (600-300)/(500-300) = 150.00%, met.
- min balance: baseline 0, target 500. Actual 400, progress 400/500 = 80.00%, not met.
- ROI: investment 400, net income 600 -> (600-400)/400 = 50.00%. Target 40%: met;
  progress 50/40 = 125.00%.
"""

from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine


def _post(db_session, a, when, dr, cr, amt):
    t = Transaction(date=when, description="m12 goal", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a[dr].id, debit=Decimal(amt), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a[cr].id, debit=Decimal("0"), credit=Decimal(amt)))
    db_session.commit()


def _fixture(db_session, a):
    _post(db_session, a, date(2026, 1, 15), "1000", "4000", "1000")
    _post(db_session, a, date(2026, 1, 20), "6000", "1000", "300")
    _post(db_session, a, date(2026, 2, 10), "1000", "4000", "500")
    _post(db_session, a, date(2026, 2, 25), "6000", "1000", "800")
    _post(db_session, a, date(2026, 3, 5), "1000", "4000", "200")


def _goal(client, **body):
    base = {"name": "g", "entity": "Synthetic Co", "period_start": "2026-01-01", "period_end": "2026-03-31"}
    base.update(body)
    return client.post("/api/goals", json=base)


def test_profit_goal_progress_is_150_percent(client, db_session, seed_accounts):
    _fixture(db_session, seed_accounts)
    r = _goal(client, goal_type="profit", baseline="300.00", target="500.00")
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["actual"] == "600.00"
    assert g["progress_percent"] == "150.00"
    assert g["met"] is True
    assert g["source"]["report"] == "profit-loss" and g["source"]["basis"] == "accrual"


def test_minimum_balance_goal_is_not_met_at_80_percent(client, db_session, seed_accounts):
    _fixture(db_session, seed_accounts)
    r = _goal(client, goal_type="min_balance", baseline="0.00", target="500.00")
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["actual"] == "400.00"
    assert g["progress_percent"] == "80.00"
    assert g["met"] is False
    assert g["source"]["month_end_balances"] == {"2026-01-31": "700.00", "2026-02-28": "400.00", "2026-03-31": "600.00"}


def test_roi_goal_is_50_percent_and_met_against_40(client, db_session, seed_accounts):
    _fixture(db_session, seed_accounts)
    r = _goal(client, goal_type="roi", baseline="400.00", target="40.00")
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["actual"] == "50.00"
    assert g["progress_percent"] == "125.00"
    assert g["met"] is True
    assert g["net_income"] == "600.00" and g["investment"] == "400.00"


def test_goal_progress_route_matches_the_created_goal(client, db_session, seed_accounts):
    _fixture(db_session, seed_accounts)
    gid = _goal(client, goal_type="profit", baseline="300.00", target="500.00").json()["id"]
    r = client.get(f"/api/goals/{gid}/progress")
    assert r.status_code == 200
    assert r.json()["progress_percent"] == "150.00"
    assert client.get("/api/goals").json()[0]["id"] == gid


def test_invalid_goals_are_refused(client, db_session, seed_accounts):
    assert _goal(client, goal_type="bogus", baseline="0", target="1").status_code == 400
    assert _goal(client, goal_type="roi", baseline="0", target="10").status_code == 400
    assert _goal(client, goal_type="profit", baseline="0", target="1",
                 period_start="2026-03-31", period_end="2026-01-01").status_code == 400
    assert client.get("/api/goals/999999/progress").status_code == 404

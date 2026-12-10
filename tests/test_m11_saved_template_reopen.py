"""M11.04: a saved report template reopens and gives identical results.

The Save Template body from app.services.report_templates is stored, read back,
and run; its P&L figures equal the same report run directly.
"""

from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine
from app.services.report_templates import build_template


def test_saved_template_reopens_to_the_same_figures(client, db_session, seed_accounts):
    a = seed_accounts
    t = Transaction(date=date(2026, 6, 1), description="sale", source_type="manual")
    db_session.add(t)
    db_session.flush()
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["1000"].id, debit=Decimal("250"), credit=Decimal("0")))
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["4000"].id, debit=Decimal("0"), credit=Decimal("250")))
    db_session.commit()

    body = build_template("H1 P&L", "profit-loss",
                          {"start_date": "2026-01-01", "end_date": "2026-06-30", "basis": "accrual", "hide_zero": True})
    saved = client.post("/api/saved-reports", json=body)
    assert saved.status_code == 201, saved.text
    sid = saved.json()["id"]

    reopened = client.get(f"/api/saved-reports/{sid}").json()
    assert reopened["report_type"] == "profit_loss"
    p = reopened["parameters"]
    assert p == body["parameters"]

    from_template = client.get(
        f"/api/reports/profit-loss?start_date={p['start_date']}&end_date={p['end_date']}"
        f"&basis={p['basis']}&hide_zero={'true' if p['hide_zero'] else 'false'}").json()
    direct = client.get("/api/reports/profit-loss?start_date=2026-01-01&end_date=2026-06-30&basis=accrual&hide_zero=true").json()
    assert from_template["net_operating_income"] == direct["net_operating_income"] == 250.0
    assert from_template["tree"] == direct["tree"]

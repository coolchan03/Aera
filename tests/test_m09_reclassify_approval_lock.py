"""M09.01 (reclassification): a move is previewed, approved by an explicit
non-dry-run request, refused in a locked period, and shows in the trial balance.

Hand-computed fixture: expense 200.00 posted on 2026-05-10 to account 6000
(Advertising & Marketing), paid from cash 1000.
- dry run to 6200 changes nothing: 6000 nets 200.00, 6200 nets 0.00.
- approved move to 6200: 6000 nets 0.00, 6200 nets 200.00.
- with the closing date at 2026-06-30, the same move of a May line is refused
  and leaves both balances as they were.
"""

from datetime import date
from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine
from app.services.settings_service import set_setting


def _trial_balance(client, end):
    """Net balance by account number; an account with no activity reads 0."""
    from collections import defaultdict

    tb = client.get(f"/api/reports/trial-balance?start_date=2000-01-01&end_date={end}").json()
    out = defaultdict(lambda: Decimal("0.00"))
    for i in tb["items"]:
        out[i["account_number"]] = Decimal(str(i["net_balance"]))
    return out


def _expense_line(db_session, a):
    t = Transaction(date=date(2026, 5, 10), description="m09 reclass", source_type="manual")
    db_session.add(t)
    db_session.flush()
    dr = TransactionLine(transaction_id=t.id, account_id=a["6000"].id, debit=Decimal("200"), credit=Decimal("0"))
    db_session.add(dr)
    db_session.add(TransactionLine(transaction_id=t.id, account_id=a["1000"].id, debit=Decimal("0"), credit=Decimal("200")))
    db_session.commit()
    return dr.id


def test_dry_run_then_approved_move_then_locked_period(client, db_session, seed_accounts):
    a = seed_accounts
    line_id = _expense_line(db_session, a)

    preview = client.post("/api/reclassify", json={"line_ids": [line_id], "account_id": a["6200"].id, "dry_run": True})
    assert preview.status_code == 200, preview.text
    tb = _trial_balance(client, "2026-12-31")
    assert tb["6000"] == Decimal("200.00") and tb["6200"] == Decimal("0.00")

    move = client.post("/api/reclassify", json={"line_ids": [line_id], "account_id": a["6200"].id, "dry_run": False})
    assert move.status_code == 200, move.text
    tb = _trial_balance(client, "2026-12-31")
    assert tb["6000"] == Decimal("0.00") and tb["6200"] == Decimal("200.00")

    # move it back in a locked period: the May line can no longer change
    set_setting(db_session, "closing_date", "2026-06-30")
    db_session.commit()
    locked = client.post("/api/reclassify", json={"line_ids": [line_id], "account_id": a["6000"].id, "dry_run": False})
    assert locked.status_code >= 400, locked.text
    tb = _trial_balance(client, "2026-12-31")
    assert tb["6000"] == Decimal("0.00") and tb["6200"] == Decimal("200.00")

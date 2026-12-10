"""M10.04: toggling a bank line's cleared status does not change recognition.

Profit & Loss and Balance Sheet figures are the same whether the line is
cleared or not; only the cleared flag moves.
"""

from app.models.contacts import Customer
from app.models.transactions import TransactionLine


def test_cleared_toggle_keeps_recognition(client, db_session, seed_accounts):
    c = Customer(name="Clear Co", is_active=True)
    db_session.add(c)
    db_session.commit()
    inv = client.post("/api/invoices", json={"customer_id": c.id, "date": "2026-02-01",
        "lines": [{"description": "Cake", "quantity": 1, "rate": 300}]})
    assert inv.status_code == 201, inv.text
    bank = seed_accounts["1000"].id
    pay = client.post("/api/payments", json={"customer_id": c.id, "date": "2026-02-10", "amount": 300,
        "method": "Check", "deposit_to_account_id": bank,
        "allocations": [{"invoice_id": inv.json()["id"], "amount": 300}]})
    assert pay.status_code == 201, pay.text

    line = (db_session.query(TransactionLine)
            .filter(TransactionLine.account_id == bank, TransactionLine.debit == 300)
            .order_by(TransactionLine.id.desc()).first())
    assert line is not None

    period = "start_date=2026-01-01&end_date=2026-12-31"
    pl_before = client.get(f"/api/reports/profit-loss?{period}").json()["net_operating_income"]
    bs_before = client.get("/api/reports/balance-sheet?as_of_date=2026-12-31").json()["total_assets"]

    url = f"/api/banking/registers/{bank}/lines/{line.id}/cleared"
    on = client.post(url, json={"cleared": True})
    assert on.status_code == 200, on.text
    assert on.json()["cleared"] is True
    assert client.get(f"/api/reports/profit-loss?{period}").json()["net_operating_income"] == pl_before
    assert client.get("/api/reports/balance-sheet?as_of_date=2026-12-31").json()["total_assets"] == bs_before

    off = client.post(url, json={"cleared": False})
    assert off.status_code == 200, off.text
    assert off.json()["cleared"] is False
    assert client.get(f"/api/reports/profit-loss?{period}").json()["net_operating_income"] == pl_before
    assert client.get("/api/reports/balance-sheet?as_of_date=2026-12-31").json()["total_assets"] == bs_before

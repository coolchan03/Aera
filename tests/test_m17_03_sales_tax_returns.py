"""M17.03: compare filed returns and payments to location snapshots and books."""

from decimal import Decimal

from app.models.transactions import Transaction, TransactionLine


def test_filed_return_reconciles_estimate_and_partial_ledger_payments(
    client, db_session, seed_accounts, seed_customer
):
    location_class = client.post("/api/classes", json={"name": "Return Location"})
    class_id = location_class.json()["id"]
    location = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Return Location",
            "class_id": class_id,
            "jurisdiction_code": "OH-RETURN",
            "state": "OH",
            "nexus_registered": True,
            "nexus_effective_from": "2026-01-01",
            "nexus_source": "Ohio registration certificate",
        },
    )
    assert location.status_code == 201, location.text
    location_id = location.json()["id"]
    for component, rate in (("state", "0.05"), ("local", "0.03")):
        response = client.post(
            f"/api/reports/sales-tax/locations/{location_id}/rules",
            json={
                "component": component,
                "rate": rate,
                "effective_from": "2026-01-01",
                "rule_version": "OH-RETURN-2026",
                "source": "Ohio tax authority rate notice",
            },
        )
        assert response.status_code == 201, response.text
    invoice = client.post(
        "/api/invoices",
        json={
            "customer_id": seed_customer.id,
            "date": "2026-07-10",
            "tax_rate": "0.08",
            "lines": [
                {"description": "Taxable service", "quantity": 1, "rate": 100, "class_id": class_id}
            ],
        },
    )
    assert invoice.status_code == 201, invoice.text
    package = client.post(
        "/api/reports/sales-tax/by-location/filings",
        json={"start_date": "2026-07-01", "end_date": "2026-07-31"},
    ).json()
    assert package["payload"]["totals"]["estimated_tax"] == "8.00"
    approved = client.post(f"/api/reports/sales-tax/filings/{package['id']}/approve")
    assert approved.status_code == 200, approved.text

    filed = client.post(
        "/api/reports/sales-tax/returns",
        json={
            "filing_id": package["id"],
            "location_id": location_id,
            "taxable_sales": "90.00",
            "tax_due": "7.20",
            "filed_on": "2026-08-15",
            "confirmation_number": "OH-ACK-991",
        },
    )
    assert filed.status_code == 201, filed.text
    return_id = filed.json()["id"]
    assert filed.json()["estimated_tax"] == "8.00"
    assert filed.json()["reported_tax"] == "7.20"
    assert filed.json()["variance_from_estimate"] == "-0.80"
    assert filed.json()["balance_due"] == "7.20"

    first = client.post(
        f"/api/reports/sales-tax/returns/{return_id}/payments",
        json={
            "date": "2026-08-20",
            "amount": "3.00",
            "pay_from_account_id": seed_accounts["1000"].id,
            "reference": "OH-PAY-1",
        },
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"/api/reports/sales-tax/returns/{return_id}/payments",
        json={
            "date": "2026-08-25",
            "amount": "4.20",
            "pay_from_account_id": seed_accounts["1000"].id,
            "reference": "OH-PAY-2",
        },
    )
    assert second.status_code == 201, second.text
    assert client.post(
        f"/api/reports/sales-tax/returns/{return_id}/payments",
        json={
            "date": "2026-08-26",
            "amount": "0.01",
            "pay_from_account_id": seed_accounts["1000"].id,
        },
    ).status_code == 409

    reconciled = client.get(f"/api/reports/sales-tax/returns/{return_id}")
    assert reconciled.status_code == 200, reconciled.text
    data = reconciled.json()
    assert data["paid"] == "7.20"
    assert data["balance_due"] == "0.00"
    assert [row["amount"] for row in data["payments"]] == ["3.00", "4.20"]
    payment_ids = [row["transaction_id"] for row in data["payments"]]
    posted = (
        db_session.query(TransactionLine)
        .join(Transaction, Transaction.id == TransactionLine.transaction_id)
        .filter(Transaction.id.in_(payment_ids))
        .all()
    )
    sums = {}
    for line in posted:
        account_number = line.account.account_number
        debit, credit = sums.get(account_number, (Decimal("0"), Decimal("0")))
        sums[account_number] = (debit + Decimal(line.debit), credit + Decimal(line.credit))
    assert sums["2200"] == (Decimal("7.20"), Decimal("0"))
    assert sums["1000"] == (Decimal("0"), Decimal("7.20"))
    tax_report = client.get(
        "/api/reports/sales-tax?start_date=2026-07-01&end_date=2026-08-31"
    ).json()
    assert tax_report["ledger"]["payments"] == 7.2
    assert tax_report["ledger"]["tax_posted"] == 8.0
    assert tax_report["ledger"]["balance"] == 0.8

"""M17.03: customer exemptions need an approved, retained certificate."""

from app.models.contacts import Customer


def test_customer_exemption_is_reported_only_with_an_approved_certificate(
    client, db_session, seed_accounts, seed_customer
):
    seed_customer.is_taxable = False
    db_session.commit()
    category = client.post("/api/classes", json={"name": "Exempt Sales Location"})
    tax_location = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Exempt Sales Location",
            "class_id": category.json()["id"],
            "jurisdiction_code": "OH-EXEMPT-TEST",
            "state": "OH",
            "nexus_registered": True,
            "nexus_effective_from": "2026-01-01",
            "nexus_source": "Ohio registration certificate",
        },
    )
    location_id = tax_location.json()["id"]
    rate = client.post(
        f"/api/reports/sales-tax/locations/{location_id}/rules",
        json={
            "component": "combined",
            "rate": "0.08",
            "effective_from": "2026-01-01",
            "rule_version": "OH-EXEMPT-2026",
        },
    )
    assert rate.status_code == 201, rate.text
    invoice = client.post(
        "/api/invoices",
        json={
            "customer_id": seed_customer.id,
            "date": "2026-07-10",
            "tax_rate": "0.08",
            "lines": [
                {"description": "Exempt wholesale sale", "quantity": 1, "rate": 200, "class_id": category.json()["id"]}
            ],
        },
    )
    assert invoice.status_code == 201, invoice.text
    assert invoice.json()["tax_amount"] == "0.00"

    other_class = client.post("/api/classes", json={"name": "Uncovered Location"})
    other_location = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Uncovered Location",
            "class_id": other_class.json()["id"],
            "jurisdiction_code": "OH-OTHER-TEST",
            "state": "OH",
            "nexus_registered": True,
            "nexus_effective_from": "2026-01-01",
            "nexus_source": "Ohio registration certificate",
        },
    )
    assert other_location.status_code == 201, other_location.text

    period = "start_date=2026-07-01&end_date=2026-07-31"
    before = client.get(f"/api/reports/sales-tax/by-location?{period}").json()
    row = next(item for item in before["locations"] if item["location"] == "Exempt Sales Location")
    assert row["total_sales"] == 200
    assert row["taxable_sales"] == 0
    assert row["estimated_tax"] == 0
    assert "missing_exemption_certificate" in row["flags"]

    certificate = client.post(
        "/api/reports/sales-tax/exemption-certificates",
        json={
            "customer_id": seed_customer.id,
            "location_id": location_id,
            "certificate_number": "EX-2026-001",
            "valid_from": "2026-01-01",
            "valid_to": "2026-12-31",
        },
    )
    assert certificate.status_code == 201, certificate.text
    cert_id = certificate.json()["id"]
    approve_path = f"/api/reports/sales-tax/exemption-certificates/{cert_id}/approve"
    assert client.post(approve_path).status_code == 409
    receipt = client.post(
        f"/api/attachments/sales_tax_exemption/{cert_id}",
        files={"file": ("exemption.pdf", b"%PDF-1.4 approved certificate", "application/pdf")},
    )
    assert receipt.status_code == 201, receipt.text
    approved = client.post(approve_path)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert client.delete(f"/api/attachments/{receipt.json()['id']}").status_code == 409
    assert client.post(
        f"/api/attachments/sales_tax_exemption/{cert_id}",
        files={"file": ("second.pdf", b"%PDF-1.4 second", "application/pdf")},
    ).status_code == 409

    after = client.get(f"/api/reports/sales-tax/by-location?{period}").json()
    row = next(item for item in after["locations"] if item["location"] == "Exempt Sales Location")
    assert row["flags"] == []
    assert after["totals"]["taxable_sales"] == 0

    # Revocation is effective on its stated date, and the certificate must
    # match both the customer and the assigned sale location.
    revoked = client.post(
        f"/api/reports/sales-tax/exemption-certificates/{cert_id}/revoke",
        json={"effective_date": "2026-07-15", "reason": "Customer's exemption ended"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "revoked"
    later_invoice = client.post(
        "/api/invoices",
        json={
            "customer_id": seed_customer.id,
            "date": "2026-07-15",
            "tax_rate": "0.08",
            "lines": [
                {"description": "Sale after revocation", "quantity": 1, "rate": 50, "class_id": category.json()["id"]}
            ],
        },
    )
    assert later_invoice.status_code == 201, later_invoice.text
    after_revocation = client.get(f"/api/reports/sales-tax/by-location?{period}").json()
    row = next(item for item in after_revocation["locations"] if item["location"] == "Exempt Sales Location")
    assert "missing_exemption_certificate" in row["flags"]
    exception = next(
        item for item in after_revocation["exceptions"]
        if item["source_id"] == f"invoice:{later_invoice.json()['id']}"
    )
    assert exception["amount"] == 50
    assert client.post(approve_path).status_code == 409

    other_customer = Customer(name="Non-taxable customer without this certificate", is_taxable=False)
    db_session.add(other_customer)
    db_session.commit()
    unrelated_invoice = client.post(
        "/api/invoices",
        json={
            "customer_id": other_customer.id,
            "date": "2026-07-10",
            "tax_rate": "0.08",
            "lines": [
                {"description": "Unrelated exempt sale", "quantity": 1, "rate": 25, "class_id": category.json()["id"]}
            ],
        },
    )
    assert unrelated_invoice.status_code == 201, unrelated_invoice.text
    mismatch_report = client.get(f"/api/reports/sales-tax/by-location?{period}").json()
    assert any(
        item["source_id"] == f"invoice:{unrelated_invoice.json()['id']}"
        and item["flag"] == "missing_exemption_certificate"
        for item in mismatch_report["exceptions"]
    )
    same_customer_other_location = client.post(
        "/api/invoices",
        json={
            "customer_id": seed_customer.id,
            "date": "2026-07-10",
            "tax_rate": "0.08",
            "lines": [
                {"description": "Sale in another location", "quantity": 1, "rate": 30, "class_id": other_class.json()["id"]}
            ],
        },
    )
    assert same_customer_other_location.status_code == 201, same_customer_other_location.text
    location_report = client.get(f"/api/reports/sales-tax/by-location?{period}").json()
    assert any(
        item["source_id"] == f"invoice:{same_customer_other_location.json()['id']}"
        and item["flag"] == "missing_exemption_certificate"
        for item in location_report["exceptions"]
    )

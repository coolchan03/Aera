"""M17.05: filing reports are frozen, approved and retained with receipts."""

import hashlib
import json


def _filing(client, customer_id, location_id):
    invoice = client.post(
        "/api/invoices",
        json={
            "customer_id": customer_id,
            "date": "2026-07-10",
            "tax_rate": "0.08",
            "lines": [
                {
                    "description": "July taxable sale",
                    "quantity": 1,
                    "rate": 100,
                    "class_id": location_id,
                }
            ],
        },
    )
    assert invoice.status_code == 201, invoice.text
    return client.post(
        "/api/reports/sales-tax/by-location/filings",
        json={"start_date": "2026-07-01", "end_date": "2026-07-31"},
    )


def test_clean_package_is_snapshotted_approved_exported_and_keeps_receipt(
    client, db_session, seed_accounts, seed_customer
):
    location = client.post("/api/classes", json={"name": "Filed Location"})
    assert location.status_code == 201, location.text
    class_id = location.json()["id"]
    configured = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Filed Location",
            "class_id": class_id,
            "jurisdiction_code": "OH-EXAMPLE-CITY",
            "state": "OH",
            "county": "Example County",
            "city": "Example City",
            "nexus_registered": True,
            "nexus_effective_from": "2026-01-01",
            "nexus_source": "Ohio registration certificate",
        },
    )
    assert configured.status_code == 201, configured.text
    tax_location_id = configured.json()["id"]
    for component, rate in (("state", "0.05"), ("county", "0.02"), ("city", "0.01")):
        rule = client.post(
            f"/api/reports/sales-tax/locations/{tax_location_id}/rules",
            json={
                "component": component,
                "rate": rate,
                "effective_from": "2026-01-01",
                "rule_version": "OH-2026-A",
                "source": "Test rule schedule",
            },
        )
        assert rule.status_code == 201, rule.text
    response = _filing(client, seed_customer.id, class_id)
    assert response.status_code == 201, response.text
    package = response.json()
    assert package["status"] == "draft"
    assert package["payload"]["totals"]["estimated_tax"] == "8.00"
    assert package["payload"]["exceptions"] == []
    assert package["payload"]["locations"][0]["jurisdiction"] == "OH-EXAMPLE-CITY"
    assert package["payload"]["locations"][0]["state"] == "OH"
    serialized = json.dumps(package["payload"], sort_keys=True, separators=(",", ":"))
    assert package["digest"] == hashlib.sha256(serialized.encode()).hexdigest()

    path = f"/api/reports/sales-tax/filings/{package['id']}"
    assert client.get(f"{path}/csv").status_code == 409
    approved = client.post(f"{path}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    from app.models.audit import AuditLog

    approval_event = (
        db_session.query(AuditLog)
        .filter_by(table_name="sales_tax_filings", record_id=package["id"], action="UPDATE")
        .one()
    )
    assert approval_event.new_values["status"] == "approved"
    assert approval_event.new_values["approved_by"] == approved.json()["approved_by"]
    export = client.get(f"{path}/csv")
    assert export.status_code == 200, export.text
    assert "100.00,100.00,8.00" in export.text

    receipt = client.post(
        f"/api/attachments/sales_tax_filing/{package['id']}",
        files={"file": ("filing-receipt.pdf", b"%PDF-1.4 receipt", "application/pdf")},
    )
    assert receipt.status_code == 201, receipt.text
    attachment_id = receipt.json()["id"]
    assert len(client.get(f"/api/attachments/sales_tax_filing/{package['id']}").json()) == 1
    assert client.delete(f"/api/attachments/{attachment_id}").status_code == 409


def test_package_with_exceptions_cannot_be_approved(
    client, seed_accounts, seed_customer
):
    invoice = client.post(
        "/api/invoices",
        json={
            "customer_id": seed_customer.id,
            "date": "2026-07-10",
            "tax_rate": "0.08",
            "lines": [{"description": "Unassigned sale", "quantity": 1, "rate": 50}],
        },
    )
    assert invoice.status_code == 201, invoice.text
    package = client.post(
        "/api/reports/sales-tax/by-location/filings",
        json={"start_date": "2026-07-01", "end_date": "2026-07-31"},
    ).json()
    path = f"/api/reports/sales-tax/filings/{package['id']}/approve"
    rejected = client.post(path, json={})
    assert rejected.status_code == 409, rejected.text
    assert "Correct them" in rejected.json()["detail"]
    assert client.get(f"/api/reports/sales-tax/filings/{package['id']}").json()["status"] == "draft"

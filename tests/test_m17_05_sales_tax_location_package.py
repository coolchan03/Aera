"""M17.05: a location filing package reconciles sales, taxable sales and tax."""

import csv
import io


PERIOD = "start_date=2026-07-01&end_date=2026-07-31"


def _class(client, name):
    response = client.post("/api/classes", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _tax_location(client, name, class_id, jurisdiction, state):
    response = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": name,
            "class_id": class_id,
            "jurisdiction_code": jurisdiction,
            "state": state,
            "nexus_registered": True,
            "nexus_effective_from": "2026-01-01",
            "nexus_source": "State registration records",
        },
    )
    assert response.status_code == 201, response.text
    location_id = response.json()["id"]
    rule = client.post(
        f"/api/reports/sales-tax/locations/{location_id}/rules",
        json={
            "component": "combined",
            "rate": "0.0825",
            "effective_from": "2026-01-01",
            "rule_version": f"{state}-2026-A",
            "source": f"{state} tax authority rate notice",
        },
    )
    assert rule.status_code == 201, rule.text
    return response.json()


def _invoice(client, customer_id, lines, tax_rate="0.0825"):
    response = client.post(
        "/api/invoices",
        json={
            "customer_id": customer_id,
            "date": "2026-07-10",
            "tax_rate": tax_rate,
            "lines": lines,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _location_report(client, customer):
    north = _class(client, "Sales North")
    south = _class(client, "Sales South")
    _tax_location(client, "Sales North", north, "OH-CUYAHOGA-CLEVELAND", "OH")
    _tax_location(client, "Sales South", south, "TX-TRAVIS-AUSTIN", "TX")
    _invoice(
        client,
        customer.id,
        [
            {"description": "North taxable", "quantity": 1, "rate": 60, "class_id": north},
            {"description": "South taxable", "quantity": 1, "rate": 40, "class_id": south},
            {"description": "North exempt", "quantity": 1, "rate": 20, "class_id": north, "is_taxable": False},
        ],
    )
    memo = client.post(
        "/api/credit-memos",
        json={
            "customer_id": customer.id,
            "date": "2026-07-15",
            "tax_rate": "0.0825",
            "lines": [
                {"description": "North return", "quantity": 1, "rate": 10, "class_id": north},
                {"description": "North exempt return", "quantity": 1, "rate": 5, "class_id": north, "is_taxable": False},
            ],
        },
    )
    assert memo.status_code == 201, memo.text
    _invoice(
        client,
        customer.id,
        [{"description": "No class", "quantity": 1, "rate": 5}],
    )
    return client.get(f"/api/reports/sales-tax/by-location?{PERIOD}")


def test_location_report_splits_taxable_and_exempt_sales_and_offsets_returns(
    client, seed_accounts, seed_customer
):
    response = _location_report(client, seed_customer)
    assert response.status_code == 200, response.text
    data = response.json()
    rows = {row["location"]: row for row in data["locations"]}

    assert {
        key: rows["Sales North"][key]
        for key in ("location", "total_sales", "taxable_sales", "estimated_tax", "documents")
    } == {
        "location": "Sales North",
        "total_sales": 65.0,
        "taxable_sales": 50.0,
        "estimated_tax": 4.12,
        "documents": 2,
    }
    assert rows["Sales North"]["jurisdiction"] == "OH-CUYAHOGA-CLEVELAND"
    assert rows["Sales North"]["state"] == "OH"
    assert rows["Sales North"]["flags"] == []
    assert rows["Sales South"]["total_sales"] == 40.0
    assert rows["Sales South"]["taxable_sales"] == 40.0
    assert rows["Sales South"]["estimated_tax"] == 3.3
    assert rows["Sales South"]["jurisdiction"] == "TX-TRAVIS-AUSTIN"
    assert rows["Sales South"]["flags"] == []
    assert rows["Unassigned"]["total_sales"] == 5.0
    assert rows["Unassigned"]["taxable_sales"] == 5.0
    assert rows["Unassigned"]["estimated_tax"] == 0.41
    assert "missing_location" in rows["Unassigned"]["flags"]
    assert any(
        exception["flag"] == "missing_location"
        and exception["source_id"].startswith("invoice:")
        for exception in data["exceptions"]
    )
    assert data["totals"] == {
        "total_sales": 110.0,
        "taxable_sales": 95.0,
        "estimated_tax": 7.83,
    }
    ledger_report = client.get(
        f"/api/reports/sales-tax?{PERIOD}&basis=accrual"
    )
    assert ledger_report.status_code == 200, ledger_report.text
    assert ledger_report.json()["total_tax"] == data["totals"]["estimated_tax"]


def test_location_filing_csv_exports_the_same_hand_computed_totals(
    client, seed_accounts, seed_customer
):
    _location_report(client, seed_customer)
    response = client.get(f"/api/reports/sales-tax/by-location/csv?{PERIOD}")
    assert response.status_code == 200, response.text
    assert "sales-tax-by-location_2026-07-01_2026-07-31.csv" in response.headers[
        "content-disposition"
    ]
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[4] == [
        "Jurisdiction", "State", "Location", "Sales", "Taxable sales", "Estimated sales tax", "Source documents", "Exceptions"
    ]
    body = {row[2]: row[3:6] for row in rows[5:] if row and row[2] != "TOTAL"}
    assert body["Sales North"] == ["65.00", "50.00", "4.12"]
    assert body["Sales South"] == ["40.00", "40.00", "3.30"]
    assert body["Unassigned"] == ["5.00", "5.00", "0.41"]
    exceptions = {row[2]: row[7] for row in rows[5:] if row and row[2] != "TOTAL"}
    assert "missing_location" in exceptions["Unassigned"]
    assert rows[-1][:6] == ["", "", "TOTAL", "110.00", "95.00", "7.83"]


def test_taxable_sales_with_no_recorded_rate_are_flagged_as_missing_rule(
    client, seed_accounts, seed_customer
):
    location = _class(client, "Sales Missing Rate")
    _invoice(
        client,
        seed_customer.id,
        [{"description": "Unruled taxable", "quantity": 1, "rate": 25, "class_id": location}],
        tax_rate="0",
    )
    response = client.get(f"/api/reports/sales-tax/by-location?{PERIOD}")
    assert response.status_code == 200, response.text
    data = response.json()
    row = next(item for item in data["locations"] if item["location"] == "Sales Missing Rate")
    assert row["total_sales"] == 25
    assert row["taxable_sales"] == 25
    assert row["estimated_tax"] == 0
    assert row["flags"] == ["missing_tax_rule", "unsupported_jurisdiction"]
    assert len(data["exceptions"]) == 2
    assert {exception["flag"] for exception in data["exceptions"]} == {
        "missing_tax_rule", "unsupported_jurisdiction"
    }
    assert all(exception["source_id"] == row["document_ids"][0] for exception in data["exceptions"])
    assert all(exception["location"] == "Sales Missing Rate" for exception in data["exceptions"])
    assert all(exception["amount"] == 25 for exception in data["exceptions"])

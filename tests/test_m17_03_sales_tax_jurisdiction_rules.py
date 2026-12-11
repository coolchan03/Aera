"""M17.03-M17.04: jurisdiction, nexus and effective-dated rate history."""


def test_location_setup_and_effective_rate_history_reject_overlaps(client):
    category = client.post("/api/classes", json={"name": "Tax Jurisdiction Class"})
    assert category.status_code == 201, category.text
    location_response = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Cleveland Shop",
            "class_id": category.json()["id"],
            "jurisdiction_code": "OH-CUYAHOGA-CLEVELAND",
            "state": "oh",
            "county": "Cuyahoga",
            "city": "Cleveland",
            "nexus_registered": False,
            "nexus_effective_from": "2026-01-01",
        },
    )
    assert location_response.status_code == 201, location_response.text
    location = location_response.json()
    assert location["state"] == "OH"
    assert location["nexus_registered"] is False

    enabled = client.patch(
        f"/api/reports/sales-tax/locations/{location['id']}/nexus",
        json={"nexus_registered": True, "effective_from": "2026-02-01", "source": "Registration lookup"},
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["nexus_registered"] is True

    path = f"/api/reports/sales-tax/locations/{location['id']}/rules"
    first = client.post(
        path,
        json={
            "component": "state",
            "rate": "0.0575",
            "effective_from": "2026-01-01",
            "rule_version": "OH-2026-A",
            "source": "State revenue bulletin",
        },
    )
    assert first.status_code == 201, first.text
    assert client.post(
        path,
        json={
            "component": "state",
            "rate": "0.06",
            "effective_from": "2026-06-01",
            "rule_version": "OH-2026-B",
        },
    ).status_code == 409

    closed = client.post(
        f"{path}/{first.json()['id']}/close",
        json={"effective_to": "2026-06-30"},
    )
    assert closed.status_code == 200, closed.text
    second = client.post(
        path,
        json={
            "component": "state",
            "rate": "0.06",
            "effective_from": "2026-07-01",
            "rule_version": "OH-2026-B",
            "source": "State revenue bulletin revision",
        },
    )
    assert second.status_code == 201, second.text
    rules = client.get(path)
    assert rules.status_code == 200, rules.text
    state_rules = [rule for rule in rules.json() if rule["component"] == "state"]
    assert [(rule["rule_version"], rule["effective_to"]) for rule in state_rules] == [
        ("OH-2026-A", "2026-06-30"),
        ("OH-2026-B", None),
    ]
    assert client.get("/api/reports/sales-tax/locations").json()[0]["id"] == location["id"]


def test_location_assignment_is_unique_and_rates_are_bounded(client):
    category = client.post("/api/classes", json={"name": "Tax Class Unique"})
    location = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Unique Shop",
            "class_id": category.json()["id"],
            "jurisdiction_code": "WA-EXAMPLE",
            "state": "WA",
        },
    )
    assert location.status_code == 201, location.text
    duplicate = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Duplicate Shop",
            "class_id": category.json()["id"],
            "jurisdiction_code": "WA-EXAMPLE",
            "state": "WA",
        },
    )
    assert duplicate.status_code == 409
    bad = client.post(
        f"/api/reports/sales-tax/locations/{location.json()['id']}/rules",
        json={
            "component": "state",
            "rate": "1.01",
            "effective_from": "2026-01-01",
            "rule_version": "WA-2026-A",
        },
    )
    assert bad.status_code == 422
    precise_bad = client.post(
        f"/api/reports/sales-tax/locations/{location.json()['id']}/rules",
        json={
            "component": "county",
            "rate": "0.1234567",
            "effective_from": "2026-01-01",
            "rule_version": "WA-2026-A",
        },
    )
    assert precise_bad.status_code == 422


def test_report_flags_unregistered_nexus_and_a_mismatched_historical_rate(
    client, seed_accounts, seed_customer
):
    category = client.post("/api/classes", json={"name": "Sales Tax Audit Class"})
    location = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Audit Shop",
            "class_id": category.json()["id"],
            "jurisdiction_code": "OH-AUDIT-CITY",
            "state": "OH",
            "nexus_registered": False,
            "nexus_effective_from": "2026-01-01",
        },
    )
    tax_location_id = location.json()["id"]
    invoice = client.post(
        "/api/invoices",
        json={
            "customer_id": seed_customer.id,
            "date": "2026-07-10",
            "tax_rate": "0.08",
            "lines": [
                {"description": "Tax review", "quantity": 1, "rate": 100, "class_id": category.json()["id"]}
            ],
        },
    )
    assert invoice.status_code == 201, invoice.text
    report = client.get(
        "/api/reports/sales-tax/by-location?start_date=2026-07-01&end_date=2026-07-31"
    ).json()
    row = report["locations"][0]
    assert row["estimated_tax"] == 8
    assert "no_nexus_registration" in row["flags"]
    assert "missing_tax_rule" in row["flags"]

    enabled = client.patch(
        f"/api/reports/sales-tax/locations/{tax_location_id}/nexus",
        json={"nexus_registered": True, "effective_from": "2026-07-01", "source": "Registration certificate"},
    )
    assert enabled.status_code == 200
    rule = client.post(
        f"/api/reports/sales-tax/locations/{tax_location_id}/rules",
        json={
            "component": "combined",
            "rate": "0.075",
            "effective_from": "2026-01-01",
            "rule_version": "OH-AUDIT-2026",
            "source": "Ohio tax authority rate notice",
        },
    )
    assert rule.status_code == 201, rule.text
    report = client.get(
        "/api/reports/sales-tax/by-location?start_date=2026-07-01&end_date=2026-07-31"
    ).json()
    row = report["locations"][0]
    assert row["estimated_tax"] == 8
    assert row["flags"] == ["recorded_rate_mismatch"]

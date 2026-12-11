"""M17.04: nexus decisions and support evidence must survive later changes."""


def test_nexus_history_is_effective_dated_and_used_for_historical_reports(
    client, seed_accounts, seed_customer
):
    category = client.post("/api/classes", json={"name": "Nexus History Location"})
    class_id = category.json()["id"]
    location = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Nexus History Location",
            "class_id": class_id,
            "jurisdiction_code": "OH-NEXUS-HISTORY",
            "state": "OH",
            "nexus_registered": False,
            "nexus_effective_from": "2026-01-01",
            "nexus_source": "Ohio registration review",
        },
    )
    assert location.status_code == 201, location.text
    location_id = location.json()["id"]
    for when in ("2026-06-30", "2026-07-10"):
        invoice = client.post(
            "/api/invoices",
            json={
                "customer_id": seed_customer.id,
                "date": when,
                "tax_rate": "0.08",
                "lines": [
                    {"description": "Historical nexus sale", "quantity": 1, "rate": 100, "class_id": class_id}
                ],
            },
        )
        assert invoice.status_code == 201, invoice.text
    enabled = client.patch(
        f"/api/reports/sales-tax/locations/{location_id}/nexus",
        json={
            "nexus_registered": True,
            "effective_from": "2026-07-01",
            "source": "Ohio registration certificate REG-42",
        },
    )
    assert enabled.status_code == 200, enabled.text
    rule = client.post(
        f"/api/reports/sales-tax/locations/{location_id}/rules",
        json={
            "component": "combined",
            "rate": "0.08",
            "effective_from": "2026-01-01",
            "rule_version": "OH-2026-REG-42",
            "source": "Ohio Department of Taxation rate notice",
        },
    )
    assert rule.status_code == 201, rule.text

    before = client.get(
        "/api/reports/sales-tax/by-location?start_date=2026-06-01&end_date=2026-06-30"
    ).json()
    before_flags = next(row for row in before["locations"] if row["class_id"] == class_id)["flags"]
    assert "no_nexus_registration" in before_flags
    assert "missing_nexus_history" not in before_flags

    after = client.get(
        "/api/reports/sales-tax/by-location?start_date=2026-07-01&end_date=2026-07-31"
    ).json()
    after_flags = next(row for row in after["locations"] if row["class_id"] == class_id)["flags"]
    assert after_flags == []
    history = client.get(f"/api/reports/sales-tax/locations/{location_id}/nexus-history")
    assert history.status_code == 200, history.text
    assert [row["nexus_registered"] for row in history.json()] == [False, True]
    assert history.json()[0]["effective_to"] == "2026-06-30"
    assert history.json()[1]["source"] == "Ohio registration certificate REG-42"
    backdated = client.patch(
        f"/api/reports/sales-tax/locations/{location_id}/nexus",
        json={
            "nexus_registered": False,
            "effective_from": "2026-06-01",
            "source": "late correction",
        },
    )
    assert backdated.status_code == 409


def test_pre_setup_period_and_undocumented_rule_cannot_be_filed(
    client, seed_accounts, seed_customer
):
    category = client.post("/api/classes", json={"name": "Unsupported Coverage Location"})
    class_id = category.json()["id"]
    location = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Unsupported Coverage Location",
            "class_id": class_id,
            "jurisdiction_code": "OH-UNSUPPORTED",
            "state": "OH",
            "nexus_registered": True,
            "nexus_effective_from": "2026-07-01",
            "nexus_source": "Ohio registration certificate REG-43",
        },
    )
    assert location.status_code == 201, location.text
    location_id = location.json()["id"]
    invoice = client.post(
        "/api/invoices",
        json={
            "customer_id": seed_customer.id,
            "date": "2026-06-10",
            "tax_rate": "0.08",
            "lines": [
                {"description": "Sale before configured history", "quantity": 1, "rate": 50, "class_id": class_id}
            ],
        },
    )
    assert invoice.status_code == 201, invoice.text
    package = client.post(
        "/api/reports/sales-tax/by-location/filings",
        json={"start_date": "2026-06-01", "end_date": "2026-06-30"},
    ).json()
    assert "missing_nexus_history" in package["payload"]["locations"][0]["flags"]
    assert client.post(f"/api/reports/sales-tax/filings/{package['id']}/approve").status_code == 409

    late_rule = client.post(
        f"/api/reports/sales-tax/locations/{location_id}/rules",
        json={
            "component": "combined",
            "rate": "0.08",
            "effective_from": "2026-06-01",
            "rule_version": "OH-UNDOCUMENTED",
        },
    )
    assert late_rule.status_code == 201, late_rule.text
    report = client.get(
        "/api/reports/sales-tax/by-location?start_date=2026-06-01&end_date=2026-06-30"
    ).json()
    assert "missing_nexus_history" in report["locations"][0]["flags"]
    assert "missing_tax_rule_source" in report["locations"][0]["flags"]
    unsupported_package = client.post(
        "/api/reports/sales-tax/by-location/filings",
        json={"start_date": "2026-06-01", "end_date": "2026-06-30"},
    ).json()
    assert client.post(
        f"/api/reports/sales-tax/filings/{unsupported_package['id']}/approve"
    ).status_code == 409
    unknown_state = client.post(
        "/api/reports/sales-tax/locations",
        json={
            "name": "Unknown State Coverage",
            "class_id": class_id,
            "jurisdiction_code": "ZZ-UNKNOWN",
            "state": "ZZ",
        },
    )
    assert unknown_state.status_code == 422

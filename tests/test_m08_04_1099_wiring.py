"""M08.04 wiring: vendor 1099 eligibility is set through the vendor API and read back.
Hand-set values: create with is_1099_eligible True (W-9 not on file), then PUT to False.
Expected: create response True, GET True, summary True; after PUT, GET False and the
summary reports False. is_1099_vendor is untouched by the eligibility change."""

from app.models.contacts import Vendor  # noqa: F401  (registers the model)


def test_create_and_update_1099_eligibility_through_api(client):
    created = client.post("/api/vendors", json={"name": "Wiring Sub", "is_1099_eligible": True})
    assert created.status_code == 201, created.text
    vid = created.json()["id"]
    assert created.json()["is_1099_eligible"] is True

    assert client.get(f"/api/vendors/{vid}").json()["is_1099_eligible"] is True
    assert client.get(f"/api/vendors/{vid}/summary").json()["is_1099_eligible"] is True

    before = client.get(f"/api/vendors/{vid}").json()["is_1099_vendor"]
    updated = client.put(f"/api/vendors/{vid}", json={"is_1099_eligible": False})
    assert updated.status_code == 200, updated.text
    assert updated.json()["is_1099_eligible"] is False
    assert client.get(f"/api/vendors/{vid}/summary").json()["is_1099_eligible"] is False
    assert client.get(f"/api/vendors/{vid}").json()["is_1099_vendor"] == before

"""12.4: changes to records leave an audit trail a person can read (checklist 12.4).

Creating, editing and deleting a vendor each write a row to the audit log,
with the action, the record, the values before and after, and the fields
that changed. The Audit Log route lists them, newest first, and can narrow
them to one record.
"""

from app.models.contacts import Vendor


def _vendor_rows(client, vendor_id):
    r = client.get(f"/api/audit?table_name=vendors&record_id={vendor_id}")
    assert r.status_code == 200, r.text
    return r.json()


def test_creating_a_vendor_is_logged_with_its_new_values(client):
    r = client.post("/api/vendors", json={"name": "Audit Vendor One"})
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    rows = _vendor_rows(client, vid)
    created = [x for x in rows if x["action"] == "INSERT"]
    assert created, rows
    assert created[0]["new_values"]["name"] == "Audit Vendor One"
    assert created[0]["old_values"] in (None, {})


def test_editing_a_vendor_is_logged_with_the_fields_that_changed(client):
    vid = client.post("/api/vendors", json={"name": "Audit Vendor Two"}).json()["id"]
    r = client.put(f"/api/vendors/{vid}", json={"name": "Audit Vendor Renamed"})
    assert r.status_code == 200, r.text
    updates = [x for x in _vendor_rows(client, vid) if x["action"] == "UPDATE"]
    assert updates, "no update row was written"
    latest = updates[0]
    assert latest["old_values"]["name"] == "Audit Vendor Two"
    assert latest["new_values"]["name"] == "Audit Vendor Renamed"
    assert "name" in (latest["changed_fields"] or [])


def test_the_log_is_newest_first_and_can_be_narrowed_by_action(client):
    vid = client.post("/api/vendors", json={"name": "Audit Vendor Three"}).json()["id"]
    client.put(f"/api/vendors/{vid}", json={"name": "Audit Vendor Three B"})
    rows = client.get(
        f"/api/audit?table_name=vendors&record_id={vid}&action=UPDATE"
    ).json()
    assert rows and all(x["action"] == "UPDATE" for x in rows)
    everything = _vendor_rows(client, vid)
    stamps = [x["timestamp"] for x in everything if x["timestamp"]]
    assert stamps == sorted(stamps, reverse=True)

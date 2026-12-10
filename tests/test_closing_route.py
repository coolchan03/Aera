"""Closing-center status route (spec 19, rough draft)."""


def test_status_for_each_activity_and_lock_readiness(client):
    body = {"facts": {
        "bank_reconciliations": {"has_data": True, "open_items": 0, "reviewed": True},
        "ar_review": {"has_data": True, "open_items": 2},
    }}
    r = client.post("/api/closing/status", json=body)
    assert r.status_code == 200
    out = r.json()
    by_id = {a["id"]: a for a in out["activities"]}
    assert by_id["bank_reconciliations"]["status"] == "completed"
    assert by_id["ar_review"]["status"] == "in_progress"
    assert by_id["ap_review"]["status"] == "not_started"
    assert out["ready_to_lock"] is False


def test_period_is_ready_only_when_every_other_activity_is_completed(client):
    from app.services.closing_status import ACTIVITIES
    facts = {n: {"has_data": True, "reviewed": True} for n in ACTIVITIES if n != "period_lock"}
    out = client.post("/api/closing/status", json={"facts": facts}).json()
    assert out["ready_to_lock"] is True


def test_unknown_activity_is_refused(client):
    r = client.post("/api/closing/status", json={"facts": {"made_up": {"has_data": True}}})
    assert r.status_code == 422


def test_negative_open_items_are_refused(client):
    r = client.post("/api/closing/status", json={"facts": {"ar_review": {"has_data": True, "open_items": -1}}})
    assert r.status_code == 422

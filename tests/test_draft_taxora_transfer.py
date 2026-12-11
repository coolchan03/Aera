"""DRAFT M20.03: transfer sections are complete and evidence is authorized. Synthetic data."""

from app.services.drafts import taxora_packet as TP


def _payload(evidence_ids):
    secs = {s: {"count": 1, "items": [{"id": f"{s}-1"}]} for s in TP.SECTIONS}
    secs["evidence"] = {"count": len(evidence_ids), "items": [{"id": i} for i in evidence_ids]}
    return secs


def test_a_complete_payload_with_authorized_evidence_passes():
    res = TP.transfer_check(_payload(["R-1"]), authorized={"R-1"})
    assert res == {"ok": True, "problems": []}


def test_a_missing_section_and_unauthorized_evidence_are_named():
    p = _payload(["R-2"])
    del p["vehicles"]
    res = TP.transfer_check(p, authorized={"R-1"})
    assert "section vehicles is missing" in res["problems"]
    assert "evidence R-2 is not authorized for transfer" in res["problems"]


def test_a_count_that_disagrees_with_its_items_is_named():
    p = _payload([])
    p["expenses"]["count"] = 5
    assert "section expenses count does not match its items" in TP.transfer_check(p, set())["problems"]

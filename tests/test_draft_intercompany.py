"""DRAFT M19.05: intercompany matching. Each case is hand-checked in its line."""

from app.services.drafts import intercompany as IC


def side(pid, frm, to, amount, cur="USD", d="2026-03-10"):
    return {"pair_id": pid, "from_entity": frm, "to_entity": to, "amount": amount, "currency": cur, "date": d}


def test_mirror_sides_with_the_same_amount_currency_and_timing_match():
    res = IC.match([side("P1", "Alpha", "Beta", "500.00"), side("P1", "Beta", "Alpha", "500.00", d="2026-03-12")])
    assert res == {"matched": ["P1"], "problems": []}   # 2 days apart, within 3


def test_each_way_mismatch_is_named():
    cases = {
        "P2": ([side("P2", "Alpha", "Beta", "500.00"), side("P2", "Beta", "Alpha", "450.00")], "amounts differ"),
        "P3": ([side("P3", "Alpha", "Beta", "500.00", cur="USD"), side("P3", "Beta", "Alpha", "500.00", cur="EUR")], "currency differs"),
        "P4": ([side("P4", "Alpha", "Beta", "500.00"), side("P4", "Alpha", "Beta", "500.00")], "entities are not mirror images"),
        "P5": ([side("P5", "Alpha", "Beta", "500.00", d="2026-03-10"), side("P5", "Beta", "Alpha", "500.00", d="2026-03-20")], "outside the timing window"),
        "P6": ([side("P6", "Alpha", "Beta", "500.00")], "needs exactly two sides"),
    }
    for pid, (sides, reason) in cases.items():
        res = IC.match(sides)
        assert res["matched"] == []
        assert any(p["pair_id"] == pid and p["problem"] == reason for p in res["problems"]), (pid, res)

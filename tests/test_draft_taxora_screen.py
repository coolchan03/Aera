"""DRAFT M20.04: stale, mixed-company, unapproved and closed-period proposals are rejected."""

from datetime import date

from app.services.drafts import taxora_packet as TP

LEDGER = {"company_id": "CO-1", "latest_version": "3", "closed_through": date(2026, 3, 31)}


def _prop(**over):
    p = {"header": {"company_id": "CO-1", "packet_version": "3", "period_end": "2026-12-31"}, "approved": True}
    p.update(over)
    return p


def test_a_current_approved_open_period_proposal_is_accepted():
    assert TP.screen_proposal(_prop(), LEDGER) == []


def test_each_refusal_is_named():
    assert TP.screen_proposal(_prop(header={"company_id": "CO-2", "packet_version": "3", "period_end": "2026-12-31"}), LEDGER)[0].startswith("mixed company")
    assert any(r.startswith("stale") for r in TP.screen_proposal(_prop(header={"company_id": "CO-1", "packet_version": "2", "period_end": "2026-12-31"}), LEDGER))
    assert TP.screen_proposal(_prop(approved=False), LEDGER) == ["unapproved proposal"]
    assert any(r.startswith("closed period") for r in TP.screen_proposal(_prop(header={"company_id": "CO-1", "packet_version": "3", "period_end": "2026-03-31"}), LEDGER))

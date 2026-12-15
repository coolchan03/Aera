"""DRAFT M20.01: exact ids, version, period, basis, currency and committed source hash.

The hash of the canonical header and payload is compared to a value computed here from the
same bytes by an independent hashlib call, so the test does not trust the module's own helper.
"""

import hashlib
import json
from datetime import date
from decimal import Decimal as D

from app.services.drafts import taxora_packet as TP

HEADER = {"company_id": "CO-1", "packet_version": "3", "period_start": date(2026, 1, 1),
          "period_end": date(2026, 12, 31), "basis": "accrual", "currency": "USD"}
PAYLOAD = {"accounts": {"6300": "100.00"}}


def _independent_hash():
    body = {"header": {"company_id": "CO-1", "packet_version": "3", "period_start": "2026-01-01",
                       "period_end": "2026-12-31", "basis": "accrual", "currency": "USD"},
            "payload": {"accounts": {"6300": "100.00"}}}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def test_the_hash_matches_an_independent_computation():
    pkt = TP.build(HEADER, PAYLOAD)
    assert pkt["source_hash"] == _independent_hash()


def test_a_packet_with_the_expected_ids_validates():
    pkt = TP.build(HEADER, PAYLOAD)
    expected = {"company_id": "CO-1", "packet_version": "3", "period_start": "2026-01-01",
                "period_end": "2026-12-31", "basis": "accrual", "currency": "USD",
                "source_hash": _independent_hash()}
    assert TP.validate_ids(pkt, expected) == []


def test_any_changed_id_period_basis_or_currency_is_named():
    pkt = TP.build(HEADER, PAYLOAD)
    exp = {"company_id": "CO-1", "packet_version": "3", "period_start": "2026-01-01",
           "period_end": "2026-12-31", "basis": "accrual", "currency": "USD"}
    bad = TP.validate_ids(pkt, dict(exp, company_id="co-1", basis="cash", currency="EUR", period_end="2026-06-30"))
    assert any("company_id" in p for p in bad)
    assert any("basis" in p for p in bad)
    assert any("currency" in p for p in bad)
    assert any("period_end" in p for p in bad)


def test_a_payload_changed_after_commit_fails_the_hash_check():
    pkt = TP.build(HEADER, PAYLOAD)
    committed = pkt["source_hash"]
    pkt["payload"]["accounts"]["6300"] = "999.00"
    probs = TP.validate_ids(pkt, {"source_hash": committed})
    assert probs == ["source hash does not match the committed hash"]

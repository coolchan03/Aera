"""DRAFT M13.04: revised terms keep history.

Revision 1: 1000 at 12%, 2 periods (payment 507.51; period 1 closing 502.49).
Revision 2 from period 2: rate 24% (2%/month), 1 period left.
  Period 2 opening 502.49, interest 502.49 x 2% = 10.0498 -> 10.05,
  final payment 502.49 + 10.05 = 512.54, closing 0.00.
Period 1 must be the revision-1 row, unchanged.
"""

from decimal import Decimal as D

import pytest

from app.services.drafts import loan_history as lh


def _history():
    return [
        {"from_period": 1, "principal": "1000", "n": 2, "rate_changes": [(1, D("0.12"))]},
        {"from_period": 2, "n": 2, "rate_changes": [(2, D("0.24"))]},
    ]


def test_revised_terms_apply_from_the_revision_point():
    out = lh.build(_history())
    rev2 = out[1]["rows"]
    assert rev2[1]["annual_rate"] == D("0.24")
    assert rev2[1]["interest"] == D("10.05")
    assert rev2[1]["payment"] == D("512.54")
    assert rev2[-1]["closing"] == D("0.00")


def test_the_earlier_period_is_kept_exactly_as_first_scheduled():
    out = lh.build(_history())
    first = out[0]["rows"][0]
    assert out[1]["rows"][0] == first
    assert first["closing"] == D("502.49")


def test_the_original_revision_is_still_in_the_history():
    out = lh.build(_history())
    assert [r["revision"] for r in out] == [1, 2]
    assert out[0]["rows"][1]["payment"] == D("507.51")  # revision 1 unchanged after revision 2


def test_a_first_revision_must_start_at_period_one():
    with pytest.raises(ValueError):
        lh.build([{"from_period": 2, "principal": "1000", "n": 2, "rate_changes": [(1, D("0.12"))]}])

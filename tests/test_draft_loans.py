"""DRAFT M13.01: simple and compound schedules, fixed and variable rates.

Hand-computed values are in the comments.
"""

from decimal import Decimal as D

import pytest

from app.services.drafts import loans


def test_compound_fixed_two_periods_hand_computed():
    # 1000 at 12% APR = 1% a month, 2 periods.
    # payment = 1000 x 0.01 / (1 - 1.01^-2) = 507.5124... -> 507.51
    # p1 interest 10.00, principal 497.51, closing 502.49
    # p2 interest 502.49 x 1% = 5.0249 -> 5.02, final payment 502.49 + 5.02 = 507.51, closing 0.00
    rows = loans.schedule(D("1000"), 2, [(1, D("0.12"))], "compound")
    assert [r["payment"] for r in rows] == [D("507.51"), D("507.51")]
    assert [r["interest"] for r in rows] == [D("10.00"), D("5.02")]
    assert [r["principal"] for r in rows] == [D("497.51"), D("502.49")]
    assert rows[-1]["closing"] == D("0.00")


def test_simple_interest_only_with_balloon_hand_computed():
    # 1000 at 12%: interest 10.00 each month; principal 1000 returned at the end
    rows = loans.schedule(D("1000"), 2, [(1, D("0.12"))], "simple")
    assert [r["interest"] for r in rows] == [D("10.00"), D("10.00")]
    assert [r["payment"] for r in rows] == [D("10.00"), D("1010.00")]
    assert rows[-1]["closing"] == D("0")


def test_variable_rate_change_applies_from_its_period():
    # 1000 for 3 periods: 12% for periods 1-1, 24% from period 2.
    rows = loans.schedule(D("1000"), 3, [(1, D("0.12")), (2, D("0.24"))], "compound")
    # p1 at 1%: interest 10.00, closing 1000 - (level payment - 10.00)
    assert rows[0]["interest"] == D("10.00")
    # p2 at 2%: interest = round(opening x 0.02), not 1%
    assert rows[1]["interest"] == (rows[1]["opening"] * D("0.02")).quantize(D("0.01"))
    assert rows[1]["annual_rate"] == D("0.24")
    assert rows[-1]["closing"] == D("0.00")
    # every dollar of principal is repaid exactly once
    assert sum(r["principal"] for r in rows) == D("1000.00")


def test_a_zero_rate_loan_pays_principal_evenly():
    rows = loans.schedule(D("300"), 3, [(1, D("0"))], "compound")
    assert [r["payment"] for r in rows] == [D("100.00")] * 3


def test_bad_inputs_are_refused():
    with pytest.raises(ValueError):
        loans.schedule(D("1000"), 0, [(1, D("0.1"))])
    with pytest.raises(ValueError):
        loans.schedule(D("1000"), 2, [(2, D("0.1"))])  # no rate from period 1
    with pytest.raises(ValueError):
        loans.schedule(D("1000"), 2, [(1, D("0.1"))], "daily")

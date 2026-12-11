"""DRAFT M13.03: manual, suggested and approved-automatic splits vs a lender statement.

Expected figures from the M13.01 schedule: period 1 of 1000 at 12%, 2 periods,
interest 10.00, principal 497.51. The lender statement used here agrees.
"""

from decimal import Decimal as D

import pytest

from app.services.drafts import loan_splits as ls
from app.services.drafts import loans

STATEMENT = {"interest": D("10.00"), "principal": D("497.51")}


def _row1():
    return loans.schedule(D("1000"), 2, [(1, D("0.12"))])[0]


def test_a_suggested_split_matches_the_statement_but_is_not_posted_alone():
    s = ls.suggested_split(_row1())
    assert ls.compare_to_statement(s, STATEMENT)["matches"] is True
    assert ls.can_post(s) is False


def test_an_approved_automatic_split_posts_only_with_a_named_approver():
    with pytest.raises(ValueError):
        ls.make_split("approved_auto", D("10.00"), D("497.51"), approved_by="  ")
    s = ls.make_split("approved_auto", D("10.00"), D("497.51"), approved_by="Reviewer A")
    assert ls.can_post(s) is True


def test_a_manual_split_with_a_keying_error_is_reported_cent_for_cent():
    # typed interest 9.99 (should be 10.00) and principal 497.52 (should be 497.51)
    s = ls.make_split("manual", D("9.99"), D("497.52"))
    cmp = ls.compare_to_statement(s, STATEMENT)
    assert cmp["interest_diff"] == D("-0.01")
    assert cmp["principal_diff"] == D("0.01")
    assert cmp["matches"] is False
    assert ls.can_post(s) is True  # manual entries are posted by the person who keyed them


def test_an_unknown_split_kind_is_refused():
    with pytest.raises(ValueError):
        ls.make_split("guess", D("10.00"), D("497.51"))

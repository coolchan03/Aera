"""Closing-center status rules (redesign spec 19). Draft tests."""

import pytest

from app.services.closing_status import (
    ACTIVITIES,
    COMPLETED,
    IN_PROGRESS,
    NOT_STARTED,
    REQUIRES_REVIEW,
    ActivityFacts,
    activity_status,
    closing_status,
    period_ready_to_lock,
)


def test_no_data_is_not_started_even_if_ticked():
    assert activity_status(ActivityFacts(has_data=False, reviewed=True)) == NOT_STARTED


def test_open_items_mean_in_progress():
    facts = ActivityFacts(has_data=True, open_items=2, reviewed=True)
    assert activity_status(facts) == IN_PROGRESS


def test_data_with_nothing_open_but_no_review_needs_review():
    assert activity_status(ActivityFacts(has_data=True)) == REQUIRES_REVIEW


def test_completed_needs_explicit_review_and_nothing_open():
    assert activity_status(ActivityFacts(has_data=True, reviewed=True)) == COMPLETED


def test_negative_open_items_are_refused():
    with pytest.raises(ValueError):
        activity_status(ActivityFacts(has_data=True, open_items=-1))


def test_unknown_activity_is_refused():
    with pytest.raises(ValueError, match="bogus"):
        closing_status({"bogus": ActivityFacts()})


def test_activities_without_facts_are_not_started_never_completed():
    statuses = closing_status({})
    assert set(statuses) == set(ACTIVITIES)
    assert set(statuses.values()) == {NOT_STARTED}


def test_lock_is_ready_only_when_everything_else_is_completed():
    done = {name: ActivityFacts(has_data=True, reviewed=True) for name in ACTIVITIES if name != "period_lock"}
    assert period_ready_to_lock(closing_status(done)) is True
    done["ar_review"] = ActivityFacts(has_data=True)  # one not ticked
    assert period_ready_to_lock(closing_status(done)) is False

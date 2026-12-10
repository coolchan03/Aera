"""Section 17 report customisation options (rough draft): checks and split."""

import pytest

from app.services.report_options import normalize


def test_supported_options_are_applied_and_tidied():
    out = normalize({
        "start_date": "2025-01-01", "end_date": "2025-06-30", "basis": "cash",
        "class_id": 4, "columns": "month", "compare": "prior_year",
        "hide_zero": 1, "accounts": [7, 9],
    })
    assert out["applied"] == {
        "start_date": "2025-01-01", "end_date": "2025-06-30", "basis": "cash",
        "class_id": 4, "columns": "month", "compare": "prior_year",
        "hide_zero": True, "accounts": [7, 9],
    }
    assert out["planned"] == []


def test_planned_options_are_reported_not_applied():
    out = normalize({"customer_id": 3, "notes": "x", "as_of_date": "2025-12-31"})
    assert out["applied"] == {"as_of_date": "2025-12-31"}
    assert out["planned"] == ["customer_id", "notes"]


def test_unknown_option_is_refused():
    with pytest.raises(ValueError, match="unknown option"):
        normalize({"bogus": 1})


@pytest.mark.parametrize("bad", [
    {"start_date": "2025-13-01", "end_date": "2025-12-31"},
    {"start_date": "2025-06-01", "end_date": "2025-01-01"},
    {"basis": "mixed"},
    {"columns": "week"},
    {"compare": "prior_month"},
    {"class_id": 0},
    {"job_id": True},
    {"accounts": "7"},
    {"accounts": [1] * 501},
])
def test_bad_values_are_refused(bad):
    with pytest.raises(ValueError):
        normalize(bad)


def test_options_must_be_an_object():
    with pytest.raises(ValueError):
        normalize(["start_date"])

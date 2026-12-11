"""DRAFT M17.01: validation of a federal form against the dated 2025 Form 1040 fixture.

The fixture's line identifiers were extracted from federal/irs/2025/f1040--2025.pdf
(created 2025-09-05). Expected results below are fixed in the tests.
"""

import copy

from app.services.drafts import federal_forms as F

FIX = F.load_fixture("f1040_2025_lines.json")


def _form(**over):
    lines = {k: "0" for k in FIX["required_lines"]}
    base = {"form": "1040", "tax_year": 2025, "lines": lines, "correction_of": None, "form_date": "2026-02-01"}
    base.update(over)
    return base


def test_a_complete_2025_form_is_valid():
    assert F.validate(_form(), FIX) == {"valid": True, "problems": []}


def test_a_missing_and_an_unknown_line_are_named():
    f = _form()
    del f["lines"]["11a"]
    f["lines"]["99z"] = "1"
    res = F.validate(f, FIX)
    assert res["valid"] is False
    assert "missing lines: 11a" in res["problems"]
    assert "unknown lines: 99z" in res["problems"]


def test_a_form_for_another_year_is_refused_against_this_fixture():
    res = F.validate(_form(tax_year=2024), FIX)
    assert any("fixture is 2025" in p for p in res["problems"])


def test_a_correction_must_name_its_original_and_follow_the_source_date():
    res = F.validate(_form(correction_of=""), FIX)
    assert any("names the original" in p for p in res["problems"])
    res = F.validate(_form(correction_of="orig-1", form_date="2025-01-01"), FIX)
    assert any("before the source form" in p for p in res["problems"])
    assert F.validate(_form(correction_of="orig-1"), FIX)["valid"] is True


def test_the_fixture_says_it_is_a_draft_and_names_its_source():
    assert FIX["source_file"].endswith("f1040--2025.pdf")
    assert FIX["status"].startswith("DRAFT")

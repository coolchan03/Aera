"""DRAFT (M17.01): validate a federal form and its correction against a dated fixture.

A form is {"form", "tax_year", "lines": {line_id: value}, "correction_of": None | str,
"form_date": "YYYY-MM-DD"}. The fixture records which line identifiers the dated
source requires. Missing, unknown or out-of-year data is refused with the reason.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def validate(form: dict, fixture: dict) -> dict:
    problems = []
    if form.get("form") != fixture["form"]:
        problems.append("wrong form")
    if int(form.get("tax_year", 0)) != fixture["tax_year"]:
        problems.append(f"form is for {form.get('tax_year')}, fixture is {fixture['tax_year']}")
    required = set(fixture["required_lines"])
    given = set((form.get("lines") or {}).keys())
    missing = sorted(required - given)
    unknown = sorted(given - required)
    if missing:
        problems.append("missing lines: " + ", ".join(missing))
    if unknown:
        problems.append("unknown lines: " + ", ".join(unknown))
    if form.get("correction_of") is not None:  # "" is a correction with no original named
        if not isinstance(form["correction_of"], str) or not form["correction_of"].strip():
            problems.append("a correction names the original it corrects")
        fd = form.get("form_date")
        if fd is None or date.fromisoformat(fd) < date.fromisoformat(fixture["source_created"]):
            problems.append("a correction is dated before the source form it uses")
    return {"valid": not problems, "problems": problems}

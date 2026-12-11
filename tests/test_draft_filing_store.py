"""DRAFT persisted filing records (M17.02-M17.04), real database session. Synthetic rules and amounts.

Rules: CityA version A-2026a from 2026-01-01, A-2026b from 2026-07-01.
Filing March 35.00 on 2026-04-20 (A-2026a). Amendment to 40.00 on 2026-08-01 (A-2026b).
Live amount for March = 40.00; history keeps both rows.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from app.services.drafts import filing_store as FS

RULES = {"CityA": [(date(2026, 1, 1), {"version": "A-2026a"}), (date(2026, 7, 1), {"version": "A-2026b"})]}


def test_a_filing_is_stored_under_the_rule_in_force_and_an_amendment_replaces_it(db_session):
    f1 = FS.file_return(db_session, RULES, "CityA", "2026-03", "35.00", date(2026, 4, 20))
    f2 = FS.file_return(db_session, RULES, "CityA", "2026-03", "40.00", date(2026, 8, 1), replaces_id=f1.id)
    db_session.commit()
    assert (f1.rule_version, f2.rule_version) == ("A-2026a", "A-2026b")
    assert FS.live_amount(db_session, "CityA", "2026-03") == D("40.00")
    assert [h["amount"] for h in FS.history(db_session, "CityA", "2026-03")] == [D("35.00"), D("40.00")]


def test_unsupported_coverage_and_a_mismatched_amendment_are_refused(db_session):
    with pytest.raises(LookupError):
        FS.file_return(db_session, RULES, "StateZ", "2026-03", "1.00", date(2026, 4, 20))
    with pytest.raises(LookupError):
        FS.file_return(db_session, RULES, "CityA", "2025-12", "1.00", date(2025, 6, 1))
    f1 = FS.file_return(db_session, RULES, "CityA", "2026-03", "35.00", date(2026, 4, 20))
    with pytest.raises(LookupError):
        FS.file_return(db_session, RULES, "CityA", "2026-04", "9.00", date(2026, 5, 1), replaces_id=f1.id)


def test_no_filing_means_no_live_amount(db_session):
    assert FS.live_amount(db_session, "CityA", "2026-09") is None

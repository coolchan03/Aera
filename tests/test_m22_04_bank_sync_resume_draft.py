"""DRAFT M22.04. Expected: no sync without consent; a sync interrupted after page 1 of 3
resumes at page 2 and ends with exactly the 4 unique transactions of the full feed, with no
duplicates even when page 1 is delivered again."""

import pytest

from app.services.bank_sync_resume import ConsentMissing, ResumableSync, run_sync

PAGES = [
    [{"provider_id": "t1", "amount": "10.00"}, {"provider_id": "t2", "amount": "-4.00"}],
    [{"provider_id": "t3", "amount": "7.25"}],
    [{"provider_id": "t4", "amount": "1.00"}],
]


def test_sync_without_consent_is_refused():
    with pytest.raises(ConsentMissing):
        ResumableSync(consent_granted=False)


def test_interrupted_sync_resumes_without_duplicates():
    sync = ResumableSync(consent_granted=True)
    with pytest.raises(ConnectionError):
        run_sync(sync, PAGES, fail_after=1)
    assert sync.cursor == 1 and len(sync.rows) == 2
    sync.commit_page(0, PAGES[0])  # re-delivery of an already-committed page
    run_sync(sync, PAGES)
    assert sorted(sync.rows) == ["t1", "t2", "t3", "t4"]
    assert sync.cursor == 3

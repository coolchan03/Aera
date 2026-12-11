"""DRAFT M20.05: retry, changed-content collision and persisted local approval.

Expected: a retry of the same proposal returns the stored record (retry True) and
keeps one record; changed content under the same id is refused; approval written
before a reload is still there after it, and a second approval does not overwrite it.
"""

import pytest

from app.services.taxora_proposals import ProposalCollision, ProposalNotFound, ProposalStore


def test_retry_returns_the_stored_record(tmp_path):
    store = ProposalStore(tmp_path / "proposals.json")
    first = store.submit("p-1", {"period": "2025", "amount": "12.50"})
    again = store.submit("p-1", {"amount": "12.50", "period": "2025"})  # same content, other key order
    assert first["retry"] is False and again["retry"] is True
    assert len(store.records) == 1
    assert again["digest"] == first["digest"]


def test_changed_content_under_the_same_id_is_a_collision(tmp_path):
    store = ProposalStore(tmp_path / "proposals.json")
    store.submit("p-2", {"amount": "10.00"})
    with pytest.raises(ProposalCollision):
        store.submit("p-2", {"amount": "10.01"})
    assert store.records["p-2"]["content"] == {"amount": "10.00"}


def test_local_approval_persists_across_reload_and_is_not_overwritten(tmp_path):
    path = tmp_path / "proposals.json"
    store = ProposalStore(path)
    store.submit("p-3", {"amount": "5.00"})
    store.approve("p-3", "Alex Reviewer")
    reloaded = ProposalStore(path)
    assert reloaded.records["p-3"]["approved_by"] == "Alex Reviewer"
    reloaded.approve("p-3", "Second Person")
    assert ProposalStore(path).records["p-3"]["approved_by"] == "Alex Reviewer"


def test_approving_an_unknown_proposal_is_refused(tmp_path):
    store = ProposalStore(tmp_path / "proposals.json")
    with pytest.raises(ProposalNotFound):
        store.approve("missing", "Alex")

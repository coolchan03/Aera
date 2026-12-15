"""DRAFT M21.02. Expected: a proposal citing existing evidence resolves to each source
and hash; no citation, or a citation to missing evidence, is refused."""

import pytest

from app.services.ai_evidence_trace import UntraceableProposal, trace

INDEX = {
    "doc-1": {"source": "receipt-2025-03.pdf", "hash": "aa11"},
    "doc-2": {"source": "bank-feed-row-88", "hash": "bb22"},
}


def test_proposal_traces_to_each_cited_source():
    out = trace({"evidence_ids": ["doc-1", "doc-2"]}, INDEX)
    assert [r["source"] for r in out] == ["receipt-2025-03.pdf", "bank-feed-row-88"]
    assert [r["hash"] for r in out] == ["aa11", "bb22"]


def test_uncited_proposal_is_refused():
    with pytest.raises(UntraceableProposal):
        trace({"evidence_ids": []}, INDEX)


def test_proposal_citing_missing_evidence_is_refused():
    with pytest.raises(UntraceableProposal):
        trace({"evidence_ids": ["doc-1", "doc-404"]}, INDEX)

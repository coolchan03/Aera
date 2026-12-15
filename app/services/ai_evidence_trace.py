# DRAFT (M21.02): every AI proposal must cite evidence records that exist.
# A proposal whose cited evidence is missing, or that has no citation, is untraceable.

from __future__ import annotations


class UntraceableProposal(Exception):
    pass


def trace(proposal: dict, evidence_index: dict[str, dict]) -> list[dict]:
    cited = proposal.get("evidence_ids") or []
    if not cited:
        raise UntraceableProposal("proposal cites no evidence")
    resolved = []
    for eid in cited:
        record = evidence_index.get(eid)
        if record is None:
            raise UntraceableProposal(f"cited evidence {eid} does not exist")
        resolved.append({"evidence_id": eid, "source": record["source"], "hash": record["hash"]})
    return resolved

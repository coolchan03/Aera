"""Closing-center status route (spec 19), rough draft.

POST /api/closing/status takes the facts the caller gathered for each closing
activity and returns each activity's status and whether the period can lock.
It reads no ledger figures: the caller supplies the facts. Gathering them from
the books is not done yet.
"""

from fastapi import APIRouter, HTTPException
from pydantic import Field
from app.schemas.common import StrictModel

from app.services.closing_status import (
    ACTIVITIES,
    STATUS_LABELS,
    ActivityFacts,
    closing_status,
    period_ready_to_lock,
)

router = APIRouter(prefix="/api/closing", tags=["closing"])


class ActivityFactsIn(StrictModel):
    has_data: bool = False
    open_items: int = Field(default=0, ge=0, le=1_000_000)
    reviewed: bool = False


class ClosingStatusRequest(StrictModel):
    facts: dict[str, ActivityFactsIn] = Field(default_factory=dict)


@router.post("/status")
def closing_center_status(body: ClosingStatusRequest):
    try:
        statuses = closing_status({
            name: ActivityFacts(has_data=f.has_data, open_items=f.open_items, reviewed=f.reviewed)
            for name, f in body.facts.items()
        })
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "activities": [
            {"id": name, "status": statuses[name], "label": STATUS_LABELS[statuses[name]]}
            for name in ACTIVITIES
        ],
        "ready_to_lock": period_ready_to_lock(statuses),
    }

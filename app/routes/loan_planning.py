"""Nonposting schedule preview. Existing application middleware enforces access."""
from fastapi import APIRouter, HTTPException
from app.schemas.loan_planning import LoanPlanRequest
from app.services.loan_planning import plan

router = APIRouter(prefix='/api/loan-planning', tags=['loan-planning'])


@router.post('/preview')
def preview_loan_plan(terms: LoanPlanRequest):
    try:
        return plan(terms)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

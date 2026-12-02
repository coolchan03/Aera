"""Company-local loan forecasts; no route in this module posts to the ledger.

The application's existing middleware enforces authentication and role access.
Read-only users can load and regenerate an already-saved forecast via GET.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session
from sqlalchemy import and_

from app.database import get_db
from app.models.loan_plan_profiles import LoanPlanProfile, LoanPlanRevision, LoanStatementCheck
from app.schemas.loan_planning import LoanPlanRequest
from app.schemas.loan_plan_profiles import ProfileCreate, ProfileUpdate, ProfileArchive, StatementCheckCreate, BankPaymentProposal
from app.services import loan_plan_profiles as profiles

router = APIRouter(prefix="/api/loan-planning", tags=["loan-planning"])
Id = Annotated[int, Path(gt=0, le=2147483647)]
RevisionQuery = Annotated[int | None, Query(ge=1, le=2147483647)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1000000)]


@router.post("/preview")
def preview_loan_plan(terms: LoanPlanRequest):
    return profiles.checked_plan(terms)


@router.get("/principal-accounts")
def principal_accounts(db: Session = Depends(get_db)):
    return profiles.available_accounts(db)


@router.get("/profiles")
def list_profiles(include_archived: bool = False, limit: Limit = 50, offset: Offset = 0,
                  db: Session = Depends(get_db)):
    q = db.query(LoanPlanProfile, LoanPlanRevision).join(LoanPlanRevision,
        and_(LoanPlanRevision.profile_id == LoanPlanProfile.id,
             LoanPlanRevision.revision == LoanPlanProfile.revision))
    if not include_archived:
        q = q.filter(LoanPlanProfile.active.is_(True))
    rows = q.order_by(LoanPlanProfile.id.desc()).offset(offset).limit(limit + 1).all()
    return {"items": [profiles.revision_payload(p, r, detail=False) for p, r in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}


@router.post("/profiles", status_code=201)
def create_profile(body: ProfileCreate, db: Session = Depends(get_db)):
    return profiles.create_profile(db, body)


@router.get("/profiles/{profile_id}")
def get_profile(profile_id: Id, db: Session = Depends(get_db)):
    p = profiles.get_profile(db, profile_id)
    return profiles.revision_payload(p, profiles.get_revision(db, p))


@router.put("/profiles/{profile_id}")
def revise_profile(profile_id: Id, body: ProfileUpdate, db: Session = Depends(get_db)):
    return profiles.revise_profile(db, profile_id, body)


@router.post("/profiles/{profile_id}/archive")
def archive_profile(profile_id: Id, body: ProfileArchive, db: Session = Depends(get_db)):
    return profiles.archive_profile(db, profile_id, body)


@router.get("/profiles/{profile_id}/revisions")
def list_revisions(profile_id: Id, limit: Limit = 50, offset: Offset = 0,
                   db: Session = Depends(get_db)):
    p = profiles.get_profile(db, profile_id)
    rows = db.query(LoanPlanRevision).filter_by(profile_id=p.id).order_by(
        LoanPlanRevision.revision.desc()).offset(offset).limit(limit + 1).all()
    return {"items": [profiles.revision_payload(p, r, detail=False) for r in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}


@router.get("/profiles/{profile_id}/revisions/{revision}")
def get_revision(profile_id: Id, revision: Id, db: Session = Depends(get_db)):
    p = profiles.get_profile(db, profile_id)
    return profiles.revision_payload(p, profiles.get_revision(db, p, revision))


@router.get("/profiles/{profile_id}/schedule")
def regenerate_schedule(profile_id: Id, revision: RevisionQuery = None, db: Session = Depends(get_db)):
    return profiles.regenerate(db, profile_id, revision)


@router.get("/profiles/{profile_id}/statement-checks")
def list_statement_checks(profile_id: Id, limit: Limit = 50, offset: Offset = 0,
                          db: Session = Depends(get_db)):
    p = profiles.get_profile(db, profile_id)
    rows = db.query(LoanStatementCheck).filter_by(profile_id=p.id).order_by(
        LoanStatementCheck.statement_date.desc(), LoanStatementCheck.id.desc()).offset(offset).limit(limit + 1).all()
    return {"items": [profiles.check_payload(r) for r in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}


@router.post("/profiles/{profile_id}/statement-checks", status_code=201)
def save_statement_check(profile_id: Id, body: StatementCheckCreate, db: Session = Depends(get_db)):
    return profiles.save_statement_check(db, profile_id, body)


@router.get("/profiles/{profile_id}/statement-checks/{check_id}")
def statement_detail(profile_id: Id, check_id: Id, db: Session = Depends(get_db)):
    return profiles.statement_detail(db, profile_id, check_id)


@router.post("/profiles/{profile_id}/bank-payment-proposal")
def propose_bank_payment(profile_id: Id, body: BankPaymentProposal, db: Session = Depends(get_db)):
    return profiles.bank_payment_proposal(db, profile_id, body)

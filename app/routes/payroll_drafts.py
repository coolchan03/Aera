"""DRAFT HTTP routes for payroll employee records (M16.01): employees, effective-dated pay rates
and standing benefits or deductions. A read-only sign-in may read, not write."""

from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.draft_payroll import DraftDeduction, DraftEmployee, DraftPayRate
from app.models.users import ROLE_READONLY
from app.routes._roles import current_role
from app.schemas.common import StrictModel
from app.services.drafts import payroll_store as PS

router = APIRouter(prefix="/api/payroll-drafts", tags=["payroll drafts"])


class EmployeeIn(StrictModel):
    name: str


class RateIn(StrictModel):
    effective_date: date
    hourly_rate: str


class DeductionIn(StrictModel):
    name: str
    amount: str
    effective_date: date


def _write_allowed(request: Request) -> None:
    if current_role(request) == ROLE_READONLY:
        raise HTTPException(status_code=403, detail="A read-only sign-in cannot change payroll records.")


def _bad(e: Exception) -> HTTPException:
    if isinstance(e, LookupError):
        return HTTPException(status_code=404, detail=str(e))
    return HTTPException(status_code=400, detail=str(e))


def _dec(value: str) -> Decimal:
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError):
        raise ValueError("Amount must be a number")


def _employee_view(db: Session, employee_id: int) -> dict:
    emp = db.get(DraftEmployee, employee_id)
    if emp is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    rates = db.query(DraftPayRate).filter_by(employee_id=employee_id).order_by(DraftPayRate.effective_date).all()
    deds = db.query(DraftDeduction).filter_by(employee_id=employee_id).order_by(DraftDeduction.name, DraftDeduction.effective_date).all()
    return {
        "id": emp.id,
        "name": emp.name,
        "rates": [{"effective_date": r.effective_date.isoformat(), "hourly_rate": str(r.hourly_rate)} for r in rates],
        "deductions": [{"name": d.name, "amount": str(d.amount), "effective_date": d.effective_date.isoformat()} for d in deds],
    }


@router.post("/employees")
def post_employee(data: EmployeeIn, request: Request, db: Session = Depends(get_db)):
    _write_allowed(request)
    try:
        emp = PS.add_employee(db, data.name)
    except (ValueError, LookupError) as e:
        db.rollback()
        raise _bad(e)
    db.commit()
    return _employee_view(db, emp.id)


@router.get("/employees/{employee_id}")
def get_employee(employee_id: int, db: Session = Depends(get_db)):
    return _employee_view(db, employee_id)


@router.post("/employees/{employee_id}/rates")
def post_rate(employee_id: int, data: RateIn, request: Request, db: Session = Depends(get_db)):
    _write_allowed(request)
    try:
        PS.set_rate(db, employee_id, data.effective_date, _dec(data.hourly_rate))
    except (ValueError, LookupError) as e:
        db.rollback()
        raise _bad(e)
    db.commit()
    return _employee_view(db, employee_id)


@router.post("/employees/{employee_id}/deductions")
def post_deduction(employee_id: int, data: DeductionIn, request: Request, db: Session = Depends(get_db)):
    _write_allowed(request)
    try:
        PS.set_deduction(db, employee_id, data.name, _dec(data.amount), data.effective_date)
    except (ValueError, LookupError) as e:
        db.rollback()
        raise _bad(e)
    db.commit()
    return _employee_view(db, employee_id)

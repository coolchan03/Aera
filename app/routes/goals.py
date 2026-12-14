from datetime import date as dt_date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.goals import FinancialGoal
from app.schemas.common import BIGINT_MAX, BIGINT_MIN, StrictModel
from app.services import goals as goal_service

router = APIRouter(prefix="/api/goals", tags=["goals"])


class GoalCreate(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    goal_type: str
    entity: str = Field(min_length=1, max_length=200)
    period_start: dt_date
    period_end: dt_date
    baseline: str
    target: str


def _dec(value: str, label: str) -> Decimal:
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"{label} must be a decimal amount") from exc


@router.post("", status_code=201)
def create_goal(data: GoalCreate, db: Session = Depends(get_db)):
    baseline = _dec(data.baseline, "baseline")
    target = _dec(data.target, "target")
    try:
        goal_service.validate(data.goal_type, data.entity, data.period_start, data.period_end, baseline, target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    goal = FinancialGoal(
        name=data.name.strip(), goal_type=data.goal_type, entity=data.entity.strip(),
        period_start=data.period_start, period_end=data.period_end, baseline=baseline, target=target,
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)
    return goal_service.progress(db, goal)


@router.get("")
def list_goals(db: Session = Depends(get_db)):
    return [goal_service.progress(db, g) for g in db.query(FinancialGoal).order_by(FinancialGoal.id).all()]


@router.get("/{goal_id}/progress")
def goal_progress(goal_id: int = Path(ge=BIGINT_MIN, le=BIGINT_MAX), db: Session = Depends(get_db)):
    goal = db.get(FinancialGoal, goal_id)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    return goal_service.progress(db, goal)

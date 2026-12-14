"""HTTP routes for close records (M09.03): checklist ticks, workpapers and
notes, dimension assignment history. Read-only sign-ins may read, not write."""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.users import ROLE_READONLY
from app.routes._roles import current_role
from app.schemas.common import StrictModel
from app.services import close_records as cr

router = APIRouter(prefix="/api/close-records", tags=["close records"])


class TickIn(StrictModel):
    period_end: date
    activity: str
    ticked: bool
    note: Optional[str] = None


class WorkpaperIn(StrictModel):
    period_end: date
    name: str


class NoteIn(StrictModel):
    body: str


class DimensionIn(StrictModel):
    line_id: int
    dimension: str
    value_id: Optional[int] = None
    effective_date: date


def _actor(request: Request) -> str:
    try:
        return request.session.get("username") or "owner"
    except AssertionError:  # no SessionMiddleware (bare TestClient)
        return "owner"


def _write_allowed(request: Request) -> str:
    if current_role(request) == ROLE_READONLY:
        raise HTTPException(status_code=403, detail="A read-only sign-in cannot change close records.")
    return _actor(request)


def _bad(e: Exception) -> HTTPException:
    if isinstance(e, LookupError):
        return HTTPException(status_code=404, detail=str(e))
    return HTTPException(status_code=400, detail=str(e))


@router.get("/ticks")
def get_ticks(period_end: date, db: Session = Depends(get_db)):
    return cr.tick_state(db, period_end)


@router.post("/ticks")
def post_tick(data: TickIn, request: Request, db: Session = Depends(get_db)):
    actor = _write_allowed(request)
    try:
        state = cr.set_tick(
            db, data.period_end, data.activity, ticked=data.ticked, actor=actor, note=data.note
        )
    except (ValueError, LookupError) as e:
        db.rollback()
        raise _bad(e)
    db.commit()
    return state


@router.get("/workpapers")
def get_workpapers(period_end: date, db: Session = Depends(get_db)):
    return cr.list_workpapers(db, period_end)


@router.post("/workpapers", status_code=201)
def post_workpaper(data: WorkpaperIn, request: Request, db: Session = Depends(get_db)):
    actor = _write_allowed(request)
    try:
        wp = cr.create_workpaper(db, data.period_end, data.name, actor)
    except (ValueError, LookupError) as e:
        db.rollback()
        raise _bad(e)
    db.commit()
    return cr.workpaper_with_notes(db, wp.id)


@router.post("/workpapers/{workpaper_id}/notes", status_code=201)
def post_note(workpaper_id: int, data: NoteIn, request: Request, db: Session = Depends(get_db)):
    actor = _write_allowed(request)
    try:
        cr.add_note(db, workpaper_id, data.body, actor)
    except (ValueError, LookupError) as e:
        db.rollback()
        raise _bad(e)
    db.commit()
    return cr.workpaper_with_notes(db, workpaper_id)


@router.post("/dimensions", status_code=201)
def post_dimension(data: DimensionIn, request: Request, db: Session = Depends(get_db)):
    actor = _write_allowed(request)
    try:
        cr.record_dimension(
            db,
            data.line_id,
            data.dimension,
            data.value_id,
            effective_date=data.effective_date,
            actor=actor,
        )
    except (ValueError, LookupError) as e:
        db.rollback()
        raise _bad(e)
    db.commit()
    return {"line_id": data.line_id, "dimension": data.dimension, "value_id": data.value_id}


@router.get("/dimensions/as-of")
def get_dimension_as_of(line_id: int, dimension: str, as_of: date, db: Session = Depends(get_db)):
    try:
        found = cr.dimension_as_of(db, line_id, dimension, as_of)
    except ValueError as e:
        raise _bad(e)
    return {"line_id": line_id, "dimension": dimension, "as_of": as_of.isoformat(), "assignment": found}

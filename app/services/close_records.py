"""Close records (M09.03): checklist ticks, workpapers and notes, dimension
assignment history. Nothing here posts to the ledger."""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.models.classes import TxnClass
from app.models.close_records import (
    ClosingChecklistEvent,
    DimensionAssignmentHistory,
    Workpaper,
    WorkpaperNote,
)
from app.models.jobs import Job
from app.models.transactions import TransactionLine
from app.services.closing_status import ACTIVITIES

DIMENSIONS = ("class", "job")


def set_tick(
    db: Session,
    period_end: date,
    activity: str,
    *,
    ticked: bool,
    actor: str,
    note: str | None = None,
) -> dict:
    if activity not in ACTIVITIES:
        raise ValueError(f"Unknown closing activity: {activity}")
    if not (actor or "").strip():
        raise ValueError("A reviewer is named on every tick.")
    db.add(
        ClosingChecklistEvent(
            period_end=period_end,
            activity=activity,
            action="tick" if ticked else "untick",
            actor=actor.strip(),
            note=note,
        )
    )
    db.flush()
    return tick_state(db, period_end)


def tick_state(db: Session, period_end: date) -> dict:
    """Each activity's current state: the latest event decides. An activity
    with no event is not ticked."""
    events = (
        db.query(ClosingChecklistEvent)
        .filter(ClosingChecklistEvent.period_end == period_end)
        .order_by(ClosingChecklistEvent.id)
        .all()
    )
    latest: dict[str, ClosingChecklistEvent] = {}
    for ev in events:
        latest[ev.activity] = ev
    state = {}
    for activity in ACTIVITIES:
        ev = latest.get(activity)
        state[activity] = {
            "ticked": bool(ev and ev.action == "tick"),
            "actor": ev.actor if ev else None,
            "note": ev.note if ev else None,
        }
    return state


def create_workpaper(db: Session, period_end: date, name: str, actor: str) -> Workpaper:
    if not (name or "").strip():
        raise ValueError("A workpaper needs a name.")
    wp = Workpaper(period_end=period_end, name=name.strip(), created_by=actor.strip())
    db.add(wp)
    db.flush()
    return wp


def add_note(db: Session, workpaper_id: int, body: str, author: str) -> WorkpaperNote:
    if db.get(Workpaper, workpaper_id) is None:
        raise LookupError("Workpaper not found")
    if not (body or "").strip():
        raise ValueError("A note needs text.")
    note = WorkpaperNote(workpaper_id=workpaper_id, body=body.strip(), author=author.strip())
    db.add(note)
    db.flush()
    return note


def workpaper_with_notes(db: Session, workpaper_id: int) -> dict | None:
    wp = db.get(Workpaper, workpaper_id)
    if wp is None:
        return None
    notes = (
        db.query(WorkpaperNote)
        .filter(WorkpaperNote.workpaper_id == wp.id)
        .order_by(WorkpaperNote.id)
        .all()
    )
    return {
        "id": wp.id,
        "period_end": wp.period_end.isoformat(),
        "name": wp.name,
        "created_by": wp.created_by,
        "notes": [{"body": n.body, "author": n.author} for n in notes],
    }


def list_workpapers(db: Session, period_end: date) -> list[dict]:
    rows = (
        db.query(Workpaper.id)
        .filter(Workpaper.period_end == period_end)
        .order_by(Workpaper.id)
        .all()
    )
    return [workpaper_with_notes(db, r[0]) for r in rows]


def _check_value(db: Session, dimension: str, value_id: int | None) -> None:
    if value_id is None:
        return
    model = TxnClass if dimension == "class" else Job
    if db.get(model, value_id) is None:
        raise LookupError(f"That {dimension} does not exist")


def record_dimension(
    db: Session,
    line_id: int,
    dimension: str,
    value_id: int | None,
    *,
    effective_date: date,
    actor: str,
) -> DimensionAssignmentHistory:
    if dimension not in DIMENSIONS:
        raise ValueError("Dimension must be class or job")
    if db.get(TransactionLine, line_id) is None:
        raise LookupError("Transaction line not found")
    _check_value(db, dimension, value_id)
    row = DimensionAssignmentHistory(
        transaction_line_id=line_id,
        dimension=dimension,
        value_id=value_id,
        effective_date=effective_date,
        changed_by=actor.strip(),
    )
    db.add(row)
    db.flush()
    return row


def dimension_as_of(
    db: Session, line_id: int, dimension: str, as_of: date
) -> dict | None:
    """The assignment in force on `as_of`: the latest change whose effective
    date is on or before it. Changes recorded later with an earlier effective
    date still count for that date. None when nothing was in force yet."""
    if dimension not in DIMENSIONS:
        raise ValueError("Dimension must be class or job")
    row = (
        db.query(DimensionAssignmentHistory)
        .filter(
            DimensionAssignmentHistory.transaction_line_id == line_id,
            DimensionAssignmentHistory.dimension == dimension,
            DimensionAssignmentHistory.effective_date <= as_of,
        )
        .order_by(
            DimensionAssignmentHistory.effective_date.desc(),
            DimensionAssignmentHistory.id.desc(),
        )
        .first()
    )
    if row is None:
        return None
    return {"value_id": row.value_id, "effective_date": row.effective_date.isoformat()}

"""Close records (M09.03): reviewer ticks on the closing checklist, workpapers
with their notes, and the history of dimension (class, job) assignments on
journal lines.

Every table is append-only. A tick is an event (the latest event per activity
is the state), a note is never edited, and a dimension change is a new row
with its effective date, so a past assignment can be read back as it stood.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)

from app.database import Base


class ClosingChecklistEvent(Base):
    __tablename__ = "closing_checklist_events"
    __table_args__ = (
        CheckConstraint("action IN ('tick', 'untick')", name="ck_closing_event_action"),
    )
    id = Column(Integer, primary_key=True)
    period_end = Column(Date, nullable=False, index=True)
    activity = Column(String(64), nullable=False)
    action = Column(String(8), nullable=False)
    actor = Column(String(100), nullable=False)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Workpaper(Base):
    __tablename__ = "workpapers"
    id = Column(Integer, primary_key=True)
    period_end = Column(Date, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    created_by = Column(String(100), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WorkpaperNote(Base):
    __tablename__ = "workpaper_notes"
    id = Column(Integer, primary_key=True)
    workpaper_id = Column(
        Integer, ForeignKey("workpapers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    body = Column(Text, nullable=False)
    author = Column(String(100), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DimensionAssignmentHistory(Base):
    __tablename__ = "dimension_assignment_history"
    __table_args__ = (
        CheckConstraint("dimension IN ('class', 'job')", name="ck_dimension_history_kind"),
    )
    id = Column(Integer, primary_key=True)
    transaction_line_id = Column(
        Integer, ForeignKey("transaction_lines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    dimension = Column(String(16), nullable=False)
    # None means the line was taken off its class or job on this date.
    value_id = Column(Integer, nullable=True)
    effective_date = Column(Date, nullable=False)
    changed_by = Column(String(100), nullable=False)
    recorded_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

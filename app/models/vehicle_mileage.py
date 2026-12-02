"""Nonposting vehicle evidence stored in the active company database."""
from sqlalchemy import (Boolean, CheckConstraint, Column, Date, DateTime,
                        ForeignKey, Integer, Numeric, String, Text, UniqueConstraint,
                        func, true, false)

from app.database import Base

# Exact hundredths of a mile, not binary floating point. Bounded to fit a
# signed SQL INTEGER on SQLite and PostgreSQL.
MAX_ODOMETER = 999_999_999
TRIP_CATEGORIES = ('business', 'personal', 'commuting', 'other')
EXPENSE_CATEGORIES = ('fuel', 'maintenance', 'insurance', 'registration',
                      'interest', 'parking_tolls', 'lease', 'other')


class Vehicle(Base):
    __tablename__ = 'vehicles'
    id = Column(Integer, primary_key=True)
    record_id = Column(String(36), unique=True, nullable=False)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=False, default='')
    active = Column(Boolean, nullable=False, default=True, server_default=true())
    revision = Column(Integer, nullable=False, default=1, server_default='1')
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class VehicleTrip(Base):
    __tablename__ = 'vehicle_trips'
    __table_args__ = (
        CheckConstraint('start_units >= 0 AND end_units > start_units AND end_units <= 999999999', name='ck_vehicle_trip_odometer'),
        CheckConstraint("category IN ('business','personal','commuting','other')", name='ck_vehicle_trip_category'),
        CheckConstraint('revision >= 1', name='ck_vehicle_trip_revision'),
    )
    id = Column(Integer, primary_key=True)
    record_id = Column(String(36), unique=True, nullable=False)
    vehicle_id = Column(Integer, ForeignKey('vehicles.id', ondelete='RESTRICT'), nullable=False, index=True)
    trip_date = Column(Date, nullable=False, index=True)
    start_units = Column(Integer, nullable=False)
    end_units = Column(Integer, nullable=False)
    category = Column(String(12), nullable=False)
    purpose = Column(Text, nullable=False, default='')
    origin = Column(String(200), nullable=False, default='')
    destination = Column(String(200), nullable=False, default='')
    revision = Column(Integer, nullable=False, default=1, server_default='1')
    voided = Column(Boolean, nullable=False, default=False, server_default=false())
    void_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class VehicleAnnualOdometer(Base):
    __tablename__ = 'vehicle_annual_odometers'
    __table_args__ = (
        UniqueConstraint('vehicle_id', 'year', name='uq_vehicle_annual_year'),
        CheckConstraint('year >= 1900 AND year <= 2199', name='ck_vehicle_annual_year'),
        CheckConstraint('opening_units >= 0 AND closing_units >= opening_units AND closing_units <= 999999999', name='ck_vehicle_annual_odometer'),
        CheckConstraint('revision >= 1', name='ck_vehicle_annual_revision'),
    )
    id = Column(Integer, primary_key=True)
    vehicle_id = Column(Integer, ForeignKey('vehicles.id', ondelete='RESTRICT'), nullable=False, index=True)
    year = Column(Integer, nullable=False)
    opening_units = Column(Integer, nullable=False)
    closing_units = Column(Integer, nullable=False)
    revision = Column(Integer, nullable=False, default=1, server_default='1')


class VehicleExpenseLink(Base):
    """Evidence reference, not a journal. A retained snapshot is never summed
    when the linked accounting split is gone, changed, replaced or voided.

    No FK to the source split: existing ledger correction and void workflows
    must not be blocked by optional vehicle evidence. Revalidate its identity
    and values on every report. A split is assignable to at most one vehicle.
    """
    __tablename__ = 'vehicle_expense_links'
    __table_args__ = (
        CheckConstraint('(claimed_line_id IS NOT NULL AND claimed_line_id = source_line_id AND revoked_at IS NULL) OR (claimed_line_id IS NULL AND revoked_at IS NOT NULL)', name='ck_vehicle_expense_claim'),
        CheckConstraint("category IN ('fuel','maintenance','insurance','registration','interest','parking_tolls','lease','other')", name='ck_vehicle_expense_category'),
    )
    id = Column(Integer, primary_key=True)
    vehicle_id = Column(Integer, ForeignKey('vehicles.id', ondelete='RESTRICT'), nullable=False, index=True)
    record_id = Column(String(36), unique=True, nullable=False)
    source_line_id = Column(Integer, nullable=False)
    # NULL after unlinking; uniqueness is on the current claim only. Retain
    # the old identity/snapshot so a stale UI cannot remove a later link.
    claimed_line_id = Column(Integer, unique=True, nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    source_transaction_id = Column(Integer, nullable=False)
    source_date = Column(Date, nullable=False, index=True)
    source_hash = Column(String(64), nullable=False)
    source_amount = Column(Numeric(15, 2), nullable=False)
    category = Column(String(20), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

"""Nonposting tax workpaper evidence and links between registered assets."""
from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, DateTime, ForeignKey, Integer,
    JSON, String, Text, UniqueConstraint, func, false,
)

from app.database import Base

# The existing book register stores Numeric(15, 2). Store tax amounts as
# integer cents so SQLite cannot round large values through binary floats.
MAX_CENTS = 999_999_999_999_999


class FixedAssetTaxRecord(Base):
    """Append-only revisions of reviewed inputs, not computed tax returns."""

    __tablename__ = 'fixed_asset_tax_records'
    __table_args__ = (
        UniqueConstraint('asset_id', 'year', 'jurisdiction', 'revision', name='uq_asset_tax_revision'),
        UniqueConstraint('series_id', 'revision', name='uq_asset_tax_series_revision'),
        CheckConstraint('year BETWEEN 1900 AND 2199 AND revision >= 1', name='ck_asset_tax_year_revision'),
        CheckConstraint("classification IN ('depreciable','nondepreciable')", name='ck_asset_tax_class'),
        CheckConstraint('business_use_units BETWEEN 0 AND 10000', name='ck_asset_tax_business_use'),
        CheckConstraint(
            'opening_cents >= 0 AND increase_cents >= 0 AND decrease_cents >= 0 '
            'AND depreciation_cents >= 0 AND opening_cents + increase_cents <= 999999999999999 '
            'AND decrease_cents + depreciation_cents <= opening_cents + increase_cents',
            name='ck_asset_tax_amounts',
        ),
        CheckConstraint("depreciation_cents = 0 OR (classification = 'depreciable' AND business_use_units > 0)",
                        name='ck_asset_tax_depreciable'),
    )
    id = Column(Integer, primary_key=True)
    asset_id = Column(Integer, ForeignKey('fixed_assets.id', ondelete='RESTRICT'), nullable=False, index=True)
    year = Column(Integer, nullable=False)
    jurisdiction = Column(String(6), nullable=False)
    series_id = Column(String(36), nullable=False)
    record_id = Column(String(36), nullable=False, unique=True)
    revision = Column(Integer, nullable=False)
    withdrawn = Column(Boolean, nullable=False, default=False, server_default=false())
    classification = Column(String(14), nullable=False)
    classification_reason = Column(Text, nullable=False)
    business_use_units = Column(Integer, nullable=False)
    opening_cents = Column(BigInteger, nullable=False)
    increase_cents = Column(BigInteger, nullable=False)
    decrease_cents = Column(BigInteger, nullable=False)
    depreciation_cents = Column(BigInteger, nullable=False)
    source_reference = Column(Text, nullable=False)
    adjustment_explanation = Column(Text, nullable=False)
    correction_reason = Column(Text, nullable=False)
    # Keep the relevant register attributes as of review; do not treat a
    # changed acquisition or disposal as verified source for old tax inputs.
    asset_snapshot = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FixedAssetComponentLink(Base):
    """A component is an existing asset. No cost is copied or posted here."""

    __tablename__ = 'fixed_asset_component_links'
    __table_args__ = (
        CheckConstraint('parent_asset_id <> component_asset_id', name='ck_asset_component_distinct'),
        CheckConstraint(
            '(active_component_id IS NOT NULL AND active_component_id = component_asset_id '
            'AND retired_at IS NULL AND retirement_reason IS NULL) OR '
            '(active_component_id IS NULL AND retired_at IS NOT NULL AND retirement_reason IS NOT NULL)',
            name='ck_asset_component_active',
        ),
    )
    id = Column(Integer, primary_key=True)
    record_id = Column(String(36), nullable=False, unique=True)
    parent_asset_id = Column(Integer, ForeignKey('fixed_assets.id', ondelete='RESTRICT'), nullable=False, index=True)
    component_asset_id = Column(Integer, ForeignKey('fixed_assets.id', ondelete='RESTRICT'), nullable=False, index=True)
    # NULL after retirement. One current parent per component even when two
    # different operators try to assign the same asset at the same time.
    active_component_id = Column(Integer, nullable=True, unique=True)
    note = Column(Text, nullable=False)
    parent_snapshot = Column(JSON, nullable=False)
    component_snapshot = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    retired_at = Column(DateTime(timezone=True), nullable=True)
    retirement_reason = Column(Text, nullable=True)

"""Jurisdiction assignments and effective-dated sales-tax rules."""

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    false,
    func,
    true,
)

from app.database import Base


class SalesTaxLocation(Base):
    __tablename__ = "sales_tax_locations"
    __table_args__ = (UniqueConstraint("class_id", name="uq_sales_tax_location_class"),)

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="RESTRICT"), nullable=False)
    jurisdiction_code = Column(String(120), nullable=False)
    state = Column(String(2), nullable=False)
    county = Column(String(100), nullable=True)
    city = Column(String(100), nullable=True)
    nexus_registered = Column(Boolean, nullable=False, default=False, server_default=false())
    is_active = Column(Boolean, nullable=False, default=True, server_default=true())
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

class SalesTaxRule(Base):
    __tablename__ = "sales_tax_rules"
    __table_args__ = (
        UniqueConstraint(
            "location_id", "component", "effective_from", name="uq_sales_tax_rule_start"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    location_id = Column(
        Integer,
        ForeignKey("sales_tax_locations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    component = Column(String(64), nullable=False)
    rate = Column(Numeric(9, 6), nullable=False)
    effective_from = Column(Date, nullable=False)
    effective_to = Column(Date, nullable=True)
    rule_version = Column(String(64), nullable=False)
    source = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SalesTaxNexusPeriod(Base):
    __tablename__ = "sales_tax_nexus_periods"
    __table_args__ = (
        UniqueConstraint(
            "location_id", "effective_from", name="uq_sales_tax_nexus_location_start"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    location_id = Column(
        Integer,
        ForeignKey("sales_tax_locations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    nexus_registered = Column(Boolean, nullable=False)
    effective_from = Column(Date, nullable=False)
    effective_to = Column(Date, nullable=True)
    source = Column(String(500), nullable=True)
    created_by = Column(String(100), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SalesTaxExemptionCertificate(Base):
    __tablename__ = "sales_tax_exemption_certificates"

    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(
        Integer, ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    location_id = Column(
        Integer,
        ForeignKey("sales_tax_locations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    certificate_number = Column(String(100), nullable=False)
    valid_from = Column(Date, nullable=False)
    valid_to = Column(Date, nullable=True)
    status = Column(String(16), nullable=False, default="draft")
    approved_by = Column(String(100), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    revoked_on = Column(Date, nullable=True)
    revoked_by = Column(String(100), nullable=True)
    revocation_note = Column(String(300), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

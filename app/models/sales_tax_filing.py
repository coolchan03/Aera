"""Immutable sales-tax filing snapshots and their approval trail."""

from sqlalchemy import Column, Date, DateTime, Integer, String, Text, func

from app.database import Base


class SalesTaxFiling(Base):
    __tablename__ = "sales_tax_filings"

    id = Column(Integer, primary_key=True, index=True)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    company_name = Column(String(200), nullable=False, default="")
    payload_json = Column(Text, nullable=False)
    digest = Column(String(64), nullable=False, index=True)
    status = Column(String(24), nullable=False, default="draft")
    approved_by = Column(String(100), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

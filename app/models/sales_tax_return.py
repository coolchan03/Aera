"""Filed sales-tax returns and their ledger-backed payment history."""

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)

from app.database import Base


class SalesTaxReturn(Base):
    __tablename__ = "sales_tax_returns"
    __table_args__ = (
        UniqueConstraint("filing_id", "location_id", name="uq_sales_tax_return_snapshot_location"),
    )

    id = Column(Integer, primary_key=True, index=True)
    filing_id = Column(
        Integer, ForeignKey("sales_tax_filings.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    location_id = Column(
        Integer, ForeignKey("sales_tax_locations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    jurisdiction_code = Column(String(120), nullable=False)
    taxable_sales = Column(Numeric(15, 2), nullable=False)
    reported_tax = Column(Numeric(15, 2), nullable=False)
    filed_on = Column(Date, nullable=False)
    confirmation_number = Column(String(100), nullable=True)
    filed_by = Column(String(100), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SalesTaxReturnPayment(Base):
    __tablename__ = "sales_tax_return_payments"
    __table_args__ = (
        UniqueConstraint("transaction_id", name="uq_sales_tax_return_payment_transaction"),
    )

    id = Column(Integer, primary_key=True, index=True)
    return_id = Column(
        Integer, ForeignKey("sales_tax_returns.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    transaction_id = Column(
        Integer, ForeignKey("transactions.id", ondelete="RESTRICT"), nullable=False
    )
    amount = Column(Numeric(15, 2), nullable=False)
    paid_on = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

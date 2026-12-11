from sqlalchemy import Column, Date, DateTime, Integer, Numeric, String, func

from app.database import Base


class FinancialGoal(Base):
    """A profitability, minimum-balance or ROI goal over a period (M12.06)."""

    __tablename__ = "financial_goals"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    goal_type = Column(String(20), nullable=False, index=True)  # profit | min_balance | roi
    entity = Column(String(200), nullable=False)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    baseline = Column(Numeric(15, 2), nullable=False)
    target = Column(Numeric(15, 2), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

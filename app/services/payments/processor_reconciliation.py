# ============================================================================
# Processor gross check (cash-basis rule "Merchant fees").
#
# Compares what a processor reports as gross (for example a 1099-K gross) with
# the gross receipts recorded for that provider in the period. A difference is
# an exception for the accountant to review. Nothing is adjusted on either side:
# neither the ledger nor the processor's figure is changed by this check.
# ============================================================================

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.payments import Payment
from app.services.payments.clearing import PROVIDER_NAMES


def recorded_gross(db: Session, provider: str, start: date, end: date) -> Decimal:
    """Gross of the provider's non-voided payments dated in [start, end]."""
    total = (
        db.query(func.coalesce(func.sum(Payment.amount), 0))
        .filter(
            Payment.method == provider,
            or_(Payment.is_voided.is_(None), Payment.is_voided == False),  # noqa: E712
            Payment.date >= start,
            Payment.date <= end,
        )
        .scalar()
    )
    return Decimal(str(total)).quantize(Decimal("0.01"))


def processor_gross_check(
    db: Session, provider: str, start: date, end: date, reported_gross: Decimal
) -> dict:
    if provider not in PROVIDER_NAMES:
        raise ValueError(f"unknown provider: {provider}")
    recorded = recorded_gross(db, provider, start, end)
    reported = Decimal(str(reported_gross)).quantize(Decimal("0.01"))
    difference = (reported - recorded).quantize(Decimal("0.01"))
    return {
        "provider": provider,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "reported_gross": str(reported),
        "recorded_gross": str(recorded),
        "difference": str(difference),
        "status": "ok" if difference == 0 else "exception",
        "adjusted": False,
    }

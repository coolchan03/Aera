"""DRAFT persisted filing records (M17.02-M17.04): filings are rows, amendments link to
the row they replace, unsupported coverage is refused, and the live amount per
jurisdiction and period is the end of its amendment chain.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.draft_payroll import DraftFilingRecord
from app.services.drafts.filing_records import FilingLedger


def file_return(db: Session, rules: dict, jurisdiction: str, period: str, amount, on: date,
                replaces_id: int | None = None) -> DraftFilingRecord:
    rule = FilingLedger(rules).rule_on(jurisdiction, on)  # refuses unsupported or no-rule
    if replaces_id is not None:
        original = db.get(DraftFilingRecord, replaces_id)
        if original is None or original.jurisdiction != jurisdiction or original.period != period:
            raise LookupError("The return being amended does not match this jurisdiction and period")
    rec = DraftFilingRecord(jurisdiction=jurisdiction, period=period, amount=Decimal(amount),
                            rule_version=rule["version"], filed_on=on, replaces_id=replaces_id)
    db.add(rec)
    db.flush()
    return rec


def live_amount(db: Session, jurisdiction: str, period: str) -> Decimal | None:
    rows = db.query(DraftFilingRecord).filter_by(jurisdiction=jurisdiction, period=period).all()
    if not rows:
        return None
    replaced = {r.replaces_id for r in rows if r.replaces_id is not None}
    live = [r for r in rows if r.id not in replaced]
    if len(live) != 1:
        raise ValueError("Filing chain is ambiguous")
    return live[0].amount


def history(db: Session, jurisdiction: str, period: str) -> list[dict]:
    rows = db.query(DraftFilingRecord).filter_by(jurisdiction=jurisdiction, period=period).order_by(DraftFilingRecord.id).all()
    return [{"id": r.id, "amount": r.amount, "rule_version": r.rule_version, "replaces_id": r.replaces_id} for r in rows]

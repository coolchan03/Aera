# ============================================================================
# Phase 11: Saved Reports.
#
# Lets the user save (report_type + parameters) tuples so they can rerun
# frequently-used reports without re-entering dates/accounts/etc. Doesn't
# cache the results — the SPA calls /api/reports/* with the stored params.
# ============================================================================

import json
from datetime import datetime
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel
from app.services.terminology import said
from app.schemas.common import BIGINT_MAX, BIGINT_MIN, StrictModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.saved_reports import SavedReport
from app.routes._helpers import get_or_404
from app.services.report_notes import financial_statement_notes

# Cap serialized parameters at 64 KB. A saved report is just dates + a
# handful of IDs — 64K is already a thousand times what it needs.
# Prevents bloat/DoS via giant JSON payloads.
_MAX_PARAMS_BYTES = 64 * 1024

router = APIRouter(prefix="/api/saved-reports", tags=["saved-reports"])


_ALLOWED_TYPES = {
    "financial_analysis",  # live analysis filters, including cash scenarios
    "financial_statements",  # dates, basis and reusable plain-text disclosures
    "profit_loss",
    # the by-class grid and one class's own P&L (#232, #235): parameters
    # carry the dates and the class or column choice, as the view's
    # address does
    "profit_loss_by_class",
    "profit_loss_class",
    "profit_loss_by_job",
    "profit_loss_detail",  # every line under each P&L account (#477)
    "balance_sheet",
    # the dates (or as_of_date), the basis, the adjusting-entries and
    # zero-balance choices, as the view's address carries them (#806)
    "trial_balance",
    "ar_aging",
    "ap_aging",
    "sales_tax",
    "general_ledger",
    "adjusting_entries",  # the accountant's adjustments for a period (#341)
    "closing_date_exceptions",  # what moved inside a closed period (#342)
    "possible_duplicates",  # one bank or card account's (#414)
    "income_by_customer",
    "past_customers",  # a mailing list by service address and last job (#436)
    # what sold / was bought, by item (#435)
    "sales_by_item",
    "purchases_by_item",
    "account_transactions",
    "cash_flow",
    "analytics_dashboard",
    # nonprofit statements
    "statement_of_financial_position",
    "statement_of_activities",
    "fund_balances",
    "functional_expenses",
    "pledges",
    # the customer, job-type and before-sales-tax choices ride along (#795)
    "estimate_closing_rate",
}


class SavedReportCreate(StrictModel):
    name: str
    report_type: str
    parameters: dict[str, Any] = {}


class SavedReportUpdate(StrictModel):
    name: Optional[str] = None
    parameters: Optional[dict[str, Any]] = None


class SavedReportResponse(BaseModel):
    id: int
    name: str
    report_type: str
    parameters: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


@router.get("", response_model=list[SavedReportResponse])
def list_saved_reports(
    report_type: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(SavedReport)
    if report_type:
        q = q.filter(SavedReport.report_type == report_type)
    return q.order_by(SavedReport.name).all()


def _validate_params_size(params: dict) -> None:
    """Reject oversized parameter blobs before they bloat the DB."""
    try:
        size = len(json.dumps(params or {}))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400, detail="parameters must be JSON-serializable"
        )
    if size > _MAX_PARAMS_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"parameters exceed {_MAX_PARAMS_BYTES} bytes ({size} provided)",
        )


@router.post("", response_model=SavedReportResponse, status_code=201)
def create_saved_report(data: SavedReportCreate, db: Session = Depends(get_db)):
    if data.report_type not in _ALLOWED_TYPES:
        raise HTTPException(
            status_code=400,
            detail=said(
                "Unknown report_type '{}'. Allowed: {}",
                data.report_type,
                sorted(_ALLOWED_TYPES),
            ),
        )
    if not data.name.strip():
        raise HTTPException(status_code=400, detail="name is required")
    _validate_params_size(data.parameters or {})
    if data.report_type == "financial_statements":
        financial_statement_notes(data.parameters or {})
        from app.services.report_notes import financial_statement_cover

        financial_statement_cover(data.parameters or {})

    parameters = data.parameters or {}
    if data.report_type == "financial_analysis":
        from app.routes.reports.analysis import validate_saved_analysis
        if len(data.name.strip()) > 200:
            raise HTTPException(status_code=422, detail="Report name is limited to 200 characters.")
        parameters = validate_saved_analysis(db, parameters)

    report = SavedReport(
        name=data.name.strip(),
        report_type=data.report_type,
        parameters=parameters,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


@router.get("/{report_id}", response_model=SavedReportResponse)
def get_saved_report(
    report_id: int = Path(ge=BIGINT_MIN, le=BIGINT_MAX), db: Session = Depends(get_db)
):
    return get_or_404(db, SavedReport, report_id)


@router.put("/{report_id}", response_model=SavedReportResponse)
def update_saved_report(
    report_id: Annotated[int, Path(ge=BIGINT_MIN, le=BIGINT_MAX)],
    data: SavedReportUpdate,
    db: Session = Depends(get_db),
):
    report = get_or_404(db, SavedReport, report_id)
    if data.name is not None:
        if report.report_type == "financial_analysis" and not 1 <= len(data.name.strip()) <= 200:
            raise HTTPException(status_code=422, detail="Enter a report name of 1–200 characters.")
        report.name = data.name.strip()
    if data.parameters is not None:
        _validate_params_size(data.parameters)
        if report.report_type == "financial_statements":
            financial_statement_notes(data.parameters)
        if report.report_type == "financial_analysis":
            from app.routes.reports.analysis import validate_saved_analysis
            report.parameters = validate_saved_analysis(db, data.parameters)
        else:
            report.parameters = data.parameters
    db.commit()
    db.refresh(report)
    return report


@router.delete("/{report_id}")
def delete_saved_report(
    report_id: int = Path(ge=BIGINT_MIN, le=BIGINT_MAX), db: Session = Depends(get_db)
):
    report = get_or_404(db, SavedReport, report_id)
    db.delete(report)
    db.commit()
    return {"message": "deleted"}


SNAPSHOT_TYPES = ("profit_loss", "balance_sheet", "cash_flow")


def _snapshot_payload(report, db: Session) -> dict:
    """The figures a saved statement produces from its parameters, as cent
    strings, so a digest of them is exact (M12.01)."""
    from datetime import date as _date
    from decimal import Decimal as _D

    p = report.parameters or {}

    def cents(v):
        return str(_D(str(v or 0)).quantize(_D("0.01")))

    def dates(*keys):
        try:
            return [_date.fromisoformat(p[k]) for k in keys]
        except (KeyError, TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Saved report needs " + ", ".join(keys))

    if report.report_type == "profit_loss":
        from app.routes.reports.financial import profit_loss

        start, end = dates("start_date", "end_date")
        data = profit_loss(start, end, db, basis=p.get("basis", "accrual"), hide_zero=bool(p.get("hide_zero", False)))
        noi = cents(data["net_operating_income"])
        other = cents(data["net_other_income"])
        return {
            "total_operating_income": cents(data["total_operating_income"]),
            "total_cogs": cents(data["total_cogs"]),
            "net_operating_income": noi,
            "net_other_income": other,
            "net_income": str(_D(noi) + _D(other)),
        }
    if report.report_type == "balance_sheet":
        from app.routes.reports.financial import balance_sheet

        (as_of,) = dates("as_of_date")
        data = balance_sheet(as_of, db, basis=p.get("basis", "accrual"))
        return {
            "total_assets": cents(data["total_assets"]),
            "total_liabilities": cents(data["total_liabilities"]),
            "total_equity": cents(data["total_equity"]),
            "balanced": "true" if data["equation"]["balanced"] else "false",
        }
    # cash_flow
    from app.services.cash_flow import statement_of_cash_flows

    start, end = dates("start_date", "end_date")
    data = statement_of_cash_flows(db, start, end, "Net Income")
    return {
        "net_income": cents(data["net_income"]),
        "net_change": cents(data["net_change"]),
        "beginning_cash": cents(data["beginning_cash"]),
        "ending_cash": cents(data["ending_cash"]),
    }


@router.post("/{report_id}/snapshots", status_code=201)
def create_report_snapshot(
    report_id: int = Path(ge=BIGINT_MIN, le=BIGINT_MAX), db: Session = Depends(get_db)
):
    """Record a saved statement's figures now, with a digest of them (M12.01)."""
    import hashlib
    import json as _json
    from app.models.saved_reports import ReportSnapshot

    report = get_or_404(db, SavedReport, report_id)
    if report.report_type not in SNAPSHOT_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Only profit & loss, balance sheet and cash flow reports take snapshots",
        )
    payload = _snapshot_payload(report, db)
    digest = hashlib.sha256(_json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    snap = ReportSnapshot(
        saved_report_id=report.id, report_type=report.report_type,
        parameters=report.parameters or {}, payload=payload, digest=digest,
    )
    db.add(snap)
    db.commit()
    db.refresh(snap)
    return {"id": snap.id, "saved_report_id": report.id, "digest": digest, "payload": payload}


@router.get("/{report_id}/snapshots/{snapshot_id}")
def get_report_snapshot(
    report_id: int = Path(ge=BIGINT_MIN, le=BIGINT_MAX),
    snapshot_id: int = Path(ge=BIGINT_MIN, le=BIGINT_MAX),
    db: Session = Depends(get_db),
):
    from app.models.saved_reports import ReportSnapshot

    get_or_404(db, SavedReport, report_id)
    snap = db.query(ReportSnapshot).filter(
        ReportSnapshot.id == snapshot_id, ReportSnapshot.saved_report_id == report_id
    ).first()
    if snap is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return {"id": snap.id, "saved_report_id": report_id, "digest": snap.digest, "payload": snap.payload}

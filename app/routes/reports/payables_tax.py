import re
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from datetime import date as dt_date
from decimal import Decimal
from typing import Optional

from fastapi import Depends, HTTPException, Query, Request
from app.schemas.common import StrictModel
from sqlalchemy.orm import Session
from sqlalchemy import func as sqlfunc

from app.database import get_db
from app.services.accounting import _q, taxable_subtotal
from app.models.accounts import Account
from app.models.invoices import Invoice, InvoiceStatus
from app.models.sales_tax_filing import SalesTaxFiling
from app.models.sales_tax import (
    SalesTaxExemptionCertificate,
    SalesTaxLocation,
    SalesTaxNexusPeriod,
    SalesTaxRule,
)
from app.models.sales_tax_return import SalesTaxReturn, SalesTaxReturnPayment
from app.models.classes import TxnClass
from app.models.contacts import Customer, Vendor
from app.models.attachments import Attachment
from app.routes.reports._router import router
from app.services.payment_terms import document_due_date
from app.services import cash_basis
from app.services.terminology import said
from app.routes._helpers import refuse_unknown_filters

# accrual, cash, or the company default (#483), as the statements take it
_BASIS_QUERY = Query(
    default=None,
    description="accrual or cash; omitted, the company's default report basis",
)


class SalesTaxPaymentRequest(StrictModel):
    # `dt_date`, not `date`: inside the class body the field named `date`
    # shadows the type, so `Optional[date]` became `Optional[None]` and every
    # real date was refused with "date: Input should be None" (2.17.3).
    date: Optional[dt_date] = None
    amount: Decimal
    pay_from_account_id: int
    check_number: Optional[str] = ""
    reference: Optional[str] = None


class SalesTaxFilingCreate(StrictModel):
    start_date: date
    end_date: date


class SalesTaxLocationCreate(StrictModel):
    name: str
    class_id: int
    jurisdiction_code: str
    state: str
    county: Optional[str] = None
    city: Optional[str] = None
    nexus_registered: bool = False
    nexus_effective_from: Optional[date] = None
    nexus_source: Optional[str] = None


class SalesTaxNexusUpdate(StrictModel):
    nexus_registered: bool
    effective_from: Optional[date] = None
    source: Optional[str] = None


class SalesTaxRuleCreate(StrictModel):
    component: str
    rate: Decimal
    effective_from: date
    effective_to: Optional[date] = None
    rule_version: str
    source: Optional[str] = None


class SalesTaxRuleClose(StrictModel):
    effective_to: date


class SalesTaxExemptionCreate(StrictModel):
    customer_id: int
    location_id: int
    certificate_number: str
    valid_from: date
    valid_to: Optional[date] = None


class SalesTaxExemptionRevoke(StrictModel):
    effective_date: date
    reason: str


class SalesTaxReturnCreate(StrictModel):
    filing_id: int
    location_id: int
    taxable_sales: Decimal
    tax_due: Decimal
    filed_on: date
    confirmation_number: Optional[str] = None


class SalesTaxReturnPaymentCreate(StrictModel):
    date: Optional[dt_date] = None
    amount: Decimal
    pay_from_account_id: int
    reference: Optional[str] = None


def _sales_tax_location_out(location: SalesTaxLocation) -> dict:
    return {
        "id": location.id,
        "name": location.name,
        "class_id": location.class_id,
        "jurisdiction_code": location.jurisdiction_code,
        "state": location.state,
        "county": location.county,
        "city": location.city,
        "nexus_registered": location.nexus_registered,
        "is_active": location.is_active,
    }


def _sales_tax_nexus_out(period: SalesTaxNexusPeriod) -> dict:
    return {
        "id": period.id,
        "location_id": period.location_id,
        "nexus_registered": period.nexus_registered,
        "effective_from": period.effective_from.isoformat(),
        "effective_to": period.effective_to.isoformat() if period.effective_to else None,
        "source": period.source,
        "created_by": period.created_by,
        "created_at": period.created_at.isoformat() if period.created_at else None,
    }


_SUPPORTED_US_JURISDICTIONS = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
    "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    "DC", "AS", "GU", "MP", "PR", "VI",
}


def _sales_tax_rule_out(rule: SalesTaxRule) -> dict:
    return {
        "id": rule.id,
        "location_id": rule.location_id,
        "component": rule.component,
        "rate": str(rule.rate),
        "effective_from": rule.effective_from.isoformat(),
        "effective_to": rule.effective_to.isoformat() if rule.effective_to else None,
        "rule_version": rule.rule_version,
        "source": rule.source,
    }


def _sales_tax_exemption_out(certificate: SalesTaxExemptionCertificate) -> dict:
    return {
        "id": certificate.id,
        "customer_id": certificate.customer_id,
        "location_id": certificate.location_id,
        "certificate_number": certificate.certificate_number,
        "valid_from": certificate.valid_from.isoformat(),
        "valid_to": certificate.valid_to.isoformat() if certificate.valid_to else None,
        "status": certificate.status,
        "approved_by": certificate.approved_by,
        "approved_at": certificate.approved_at.isoformat() if certificate.approved_at else None,
        "revoked_on": certificate.revoked_on.isoformat() if certificate.revoked_on else None,
        "revoked_by": certificate.revoked_by,
        "revocation_note": certificate.revocation_note,
    }


@router.post("/sales-tax/exemption-certificates", status_code=201)
def create_sales_tax_exemption(
    data: SalesTaxExemptionCreate, db: Session = Depends(get_db)
):
    number = data.certificate_number.strip()
    if not number or len(number) > 100:
        raise HTTPException(status_code=422, detail="Certificate number must be 1 to 100 characters.")
    if data.valid_to is not None and data.valid_to < data.valid_from:
        raise HTTPException(status_code=422, detail="valid_to must be on or after valid_from.")
    if db.get(Customer, data.customer_id) is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    if db.get(SalesTaxLocation, data.location_id) is None:
        raise HTTPException(status_code=404, detail="Sales-tax location not found")
    certificate = SalesTaxExemptionCertificate(
        customer_id=data.customer_id,
        location_id=data.location_id,
        certificate_number=number,
        valid_from=data.valid_from,
        valid_to=data.valid_to,
        status="draft",
    )
    db.add(certificate)
    db.commit()
    db.refresh(certificate)
    return _sales_tax_exemption_out(certificate)


@router.get("/sales-tax/exemption-certificates")
def list_sales_tax_exemptions(
    customer_id: Optional[int] = None,
    location_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    query = db.query(SalesTaxExemptionCertificate)
    if customer_id is not None:
        query = query.filter(SalesTaxExemptionCertificate.customer_id == customer_id)
    if location_id is not None:
        query = query.filter(SalesTaxExemptionCertificate.location_id == location_id)
    rows = query.order_by(
        SalesTaxExemptionCertificate.customer_id,
        SalesTaxExemptionCertificate.location_id,
        SalesTaxExemptionCertificate.valid_from.desc(),
        SalesTaxExemptionCertificate.id.desc(),
    ).all()
    return [_sales_tax_exemption_out(row) for row in rows]


@router.post("/sales-tax/exemption-certificates/{certificate_id}/approve")
def approve_sales_tax_exemption(certificate_id: int, db: Session = Depends(get_db)):
    certificate = db.get(SalesTaxExemptionCertificate, certificate_id)
    if certificate is None:
        raise HTTPException(status_code=404, detail="Sales-tax exemption certificate not found")
    if certificate.status != "draft":
        raise HTTPException(status_code=409, detail="Only a draft exemption certificate can be approved")
    evidence = (
        db.query(Attachment)
        .filter(
            Attachment.entity_type == "sales_tax_exemption",
            Attachment.entity_id == certificate_id,
            Attachment.employee_id.is_(None),
        )
        .all()
    )
    if not any(not attachment.missing for attachment in evidence):
        raise HTTPException(status_code=409, detail="Attach the exemption certificate before approval.")
    certificate.status = "approved"
    certificate.approved_by = db.info.get("acting_username") or "operator"
    certificate.approved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(certificate)
    return _sales_tax_exemption_out(certificate)


@router.post("/sales-tax/exemption-certificates/{certificate_id}/revoke")
def revoke_sales_tax_exemption(
    certificate_id: int,
    data: SalesTaxExemptionRevoke,
    db: Session = Depends(get_db),
):
    certificate = db.get(SalesTaxExemptionCertificate, certificate_id)
    if certificate is None:
        raise HTTPException(status_code=404, detail="Sales-tax exemption certificate not found")
    reason = data.reason.strip()
    if certificate.status != "approved":
        raise HTTPException(status_code=409, detail="Only an approved exemption certificate can be revoked")
    if not reason or len(reason) > 300:
        raise HTTPException(status_code=422, detail="Revocation reason must be 1 to 300 characters.")
    if data.effective_date < certificate.valid_from:
        raise HTTPException(status_code=422, detail="Revocation cannot predate the certificate validity period.")
    certificate.status = "revoked"
    certificate.revoked_on = data.effective_date
    certificate.revoked_by = db.info.get("acting_username") or "operator"
    certificate.revocation_note = reason
    db.commit()
    db.refresh(certificate)
    return _sales_tax_exemption_out(certificate)


@router.get("/sales-tax/locations")
def list_sales_tax_locations(db: Session = Depends(get_db)):
    rows = db.query(SalesTaxLocation).order_by(SalesTaxLocation.name, SalesTaxLocation.id).all()
    return [_sales_tax_location_out(row) for row in rows]


@router.post("/sales-tax/locations", status_code=201)
def create_sales_tax_location(data: SalesTaxLocationCreate, db: Session = Depends(get_db)):
    name = data.name.strip()
    code = data.jurisdiction_code.strip()
    state = data.state.strip().upper()
    if not name or not code or state not in _SUPPORTED_US_JURISDICTIONS:
        raise HTTPException(status_code=422, detail="Enter a location, jurisdiction code and two-letter state.")
    if len(name) > 120 or len(code) > 120:
        raise HTTPException(status_code=422, detail="Location and jurisdiction code must be 120 characters or fewer.")
    if len((data.county or "").strip()) > 100 or len((data.city or "").strip()) > 100:
        raise HTTPException(status_code=422, detail="County and city must be 100 characters or fewer.")
    nexus_source = (data.nexus_source or "").strip() or None
    if data.nexus_registered and nexus_source is None:
        raise HTTPException(status_code=422, detail="Provide the source supporting this nexus registration.")
    if nexus_source and len(nexus_source) > 500:
        raise HTTPException(status_code=422, detail="Nexus source must be 500 characters or fewer.")
    if db.get(TxnClass, data.class_id) is None:
        raise HTTPException(status_code=404, detail="Class/location not found")
    if db.query(SalesTaxLocation.id).filter_by(class_id=data.class_id).first():
        raise HTTPException(status_code=409, detail="This class is already assigned to a sales-tax location")
    location = SalesTaxLocation(
        name=name,
        class_id=data.class_id,
        jurisdiction_code=code,
        state=state,
        county=(data.county or "").strip() or None,
        city=(data.city or "").strip() or None,
        nexus_registered=(
            data.nexus_registered
            if (data.nexus_effective_from or date.today()) <= date.today()
            else False
        ),
    )
    db.add(location)
    db.flush()
    db.add(
        SalesTaxNexusPeriod(
            location_id=location.id,
            nexus_registered=data.nexus_registered,
            effective_from=data.nexus_effective_from or date.today(),
            source=nexus_source,
            created_by=db.info.get("acting_username") or "operator",
        )
    )
    db.commit()
    db.refresh(location)
    return _sales_tax_location_out(location)


@router.patch("/sales-tax/locations/{location_id}/nexus")
def update_sales_tax_nexus(
    location_id: int,
    data: SalesTaxNexusUpdate,
    db: Session = Depends(get_db),
):
    location = db.get(SalesTaxLocation, location_id)
    if location is None:
        raise HTTPException(status_code=404, detail="Sales-tax location not found")
    effective_from = data.effective_from or date.today()
    source = (data.source or "").strip() or None
    if data.nexus_registered and source is None:
        raise HTTPException(status_code=422, detail="Provide the source supporting this nexus registration.")
    if source and len(source) > 500:
        raise HTTPException(status_code=422, detail="Nexus source must be 500 characters or fewer.")
    history = (
        db.query(SalesTaxNexusPeriod)
        .filter(SalesTaxNexusPeriod.location_id == location_id)
        .order_by(SalesTaxNexusPeriod.effective_from.desc(), SalesTaxNexusPeriod.id.desc())
        .all()
    )
    if history and effective_from <= history[0].effective_from:
        raise HTTPException(
            status_code=409,
            detail="Add nexus changes after the latest saved effective date; past history is preserved and cannot be rewritten.",
        )
    if history:
        history[0].effective_to = effective_from - timedelta(days=1)
    db.add(
        SalesTaxNexusPeriod(
            location_id=location.id,
            nexus_registered=data.nexus_registered,
            effective_from=effective_from,
            source=source,
            created_by=db.info.get("acting_username") or "operator",
        )
    )
    if effective_from <= date.today():
        location.nexus_registered = data.nexus_registered
    db.commit()
    db.refresh(location)
    return _sales_tax_location_out(location)


@router.get("/sales-tax/locations/{location_id}/nexus-history")
def list_sales_tax_nexus_history(location_id: int, db: Session = Depends(get_db)):
    if db.get(SalesTaxLocation, location_id) is None:
        raise HTTPException(status_code=404, detail="Sales-tax location not found")
    periods = (
        db.query(SalesTaxNexusPeriod)
        .filter(SalesTaxNexusPeriod.location_id == location_id)
        .order_by(SalesTaxNexusPeriod.effective_from, SalesTaxNexusPeriod.id)
        .all()
    )
    return [_sales_tax_nexus_out(period) for period in periods]


@router.get("/sales-tax/locations/{location_id}/rules")
def list_sales_tax_rules(location_id: int, db: Session = Depends(get_db)):
    if db.get(SalesTaxLocation, location_id) is None:
        raise HTTPException(status_code=404, detail="Sales-tax location not found")
    rows = (
        db.query(SalesTaxRule)
        .filter_by(location_id=location_id)
        .order_by(SalesTaxRule.component, SalesTaxRule.effective_from)
        .all()
    )
    return [_sales_tax_rule_out(row) for row in rows]


@router.post("/sales-tax/locations/{location_id}/rules", status_code=201)
def create_sales_tax_rule(
    location_id: int,
    data: SalesTaxRuleCreate,
    db: Session = Depends(get_db),
):
    if db.get(SalesTaxLocation, location_id) is None:
        raise HTTPException(status_code=404, detail="Sales-tax location not found")
    component = data.component.strip().lower()
    version = data.rule_version.strip()
    if not re.fullmatch(r"[a-z0-9_-]{1,64}", component) or not version:
        raise HTTPException(status_code=422, detail="Enter a valid tax component and rule version.")
    if len(version) > 64 or len(data.source or "") > 500:
        raise HTTPException(status_code=422, detail="Rule version must be at most 64 characters and source at most 500.")
    if data.rate < 0 or data.rate > 1:
        raise HTTPException(status_code=422, detail="Tax rate must be between 0 and 1.")
    if data.rate != data.rate.quantize(Decimal("0.000001")):
        raise HTTPException(status_code=422, detail="Tax rate supports at most six decimal places.")
    if data.effective_to is not None and data.effective_to < data.effective_from:
        raise HTTPException(status_code=422, detail="effective_to must be on or after effective_from")
    existing = (
        db.query(SalesTaxRule)
        .filter_by(location_id=location_id, component=component)
        .all()
    )
    for rule in existing:
        overlap = (
            (rule.effective_to is None or rule.effective_to >= data.effective_from)
            and (data.effective_to is None or data.effective_to >= rule.effective_from)
        )
        if overlap:
            raise HTTPException(
                status_code=409,
                detail=said(
                    "The {} rule overlaps rule version {}; close the earlier period first.",
                    component,
                    rule.rule_version,
                ),
            )
    rule = SalesTaxRule(
        location_id=location_id,
        component=component,
        rate=data.rate,
        effective_from=data.effective_from,
        effective_to=data.effective_to,
        rule_version=version,
        source=(data.source or "").strip() or None,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return _sales_tax_rule_out(rule)


@router.post("/sales-tax/locations/{location_id}/rules/{rule_id}/close")
def close_sales_tax_rule(
    location_id: int,
    rule_id: int,
    data: SalesTaxRuleClose,
    db: Session = Depends(get_db),
):
    rule = db.query(SalesTaxRule).filter_by(id=rule_id, location_id=location_id).first()
    if rule is None:
        raise HTTPException(status_code=404, detail="Sales-tax rule not found")
    if rule.effective_to is not None:
        raise HTTPException(status_code=409, detail="This historical rule is already closed")
    if data.effective_to < rule.effective_from:
        raise HTTPException(status_code=422, detail="effective_to must be on or after effective_from")
    rule.effective_to = data.effective_to
    db.commit()
    db.refresh(rule)
    return _sales_tax_rule_out(rule)


@router.get("/sales-tax")
def sales_tax_report(
    start_date: date = Query(default=None),
    end_date: date = Query(default=None),
    basis: str = _BASIS_QUERY,
    db: Session = Depends(get_db),
):
    """Sales Tax report: the tax charged on sales less the tax given back on
    credit memos, in the company's currency, checked against Sales Tax
    Payable (2200).

    Credit memos were left out (2.17.3, macbase1 F16), so the report read
    higher than 2200 by the tax on every return. A document with nothing
    taxable carries no rate: an all-labour invoice is not "8.25%, $0.00".
    """
    if not start_date:
        start_date = date(date.today().year, 1, 1)
    if not end_date:
        end_date = date.today()
    basis = cash_basis.resolve_basis(db, basis if isinstance(basis, str) else None)
    if basis == "cash":
        return _sales_tax_cash(db, start_date, end_date)

    # Eager loads avoid an N+1 on .customer / .lines in the loops below.
    from sqlalchemy.orm import joinedload, selectinload

    from app.models.credit_memos import CreditMemo, CreditMemoStatus
    from app.services.currency import to_home

    invoices = (
        db.query(Invoice)
        .options(joinedload(Invoice.customer), selectinload(Invoice.lines))
        .filter(Invoice.date >= start_date, Invoice.date <= end_date)
        .filter(Invoice.status != InvoiceStatus.VOID)
        .all()
    )
    # A write-off forgives a balance to Bad Debt; it returns no goods and
    # carries no tax, so it is not a sale reversed.
    memos = (
        db.query(CreditMemo)
        .options(joinedload(CreditMemo.customer), selectinload(CreditMemo.lines))
        .filter(CreditMemo.date >= start_date, CreditMemo.date <= end_date)
        .filter(CreditMemo.status != CreditMemoStatus.VOID)
        .filter(CreditMemo.is_write_off.isnot(True))
        # nor is an early-payment discount (#664)
        .filter(CreditMemo.discount_payment_id.is_(None))
        .all()
    )

    rows = []
    for inv in invoices:
        # Booked amounts: a foreign-currency invoice posts to the ledger at
        # its exchange rate, and the tax is owed in the company's currency.
        fx = Decimal(str(inv.exchange_rate or 1))
        tax = to_home(inv.tax_amount or 0, fx)
        # Only the taxable lines form the base (a labor line on a
        # customer-owned device sits beside a taxed part).
        taxable = to_home(taxable_subtotal(inv.lines), fx) if tax > 0 else _q(0)
        subtotal = to_home(inv.subtotal or 0, fx)
        rows.append(("invoice", inv, inv.invoice_number, subtotal, taxable, tax))
    for cm in memos:
        tax = _q(cm.tax_amount or 0)
        taxable = taxable_subtotal(cm.lines) if tax > 0 else _q(0)
        subtotal = _q(cm.subtotal or 0)
        rows.append(("credit_memo", cm, cm.memo_number, -subtotal, -taxable, -tax))
    rows.sort(key=lambda r: (r[1].date, r[0] != "invoice", str(r[2])))

    items = []
    exempt = _ExemptSales(db)
    for kind, doc, number, subtotal, taxable, tax in rows:
        items.append(
            {
                "type": kind,
                "date": doc.date.isoformat(),
                "number": number,
                "invoice_number": number if kind == "invoice" else None,
                "memo_number": number if kind == "credit_memo" else None,
                "customer_name": doc.customer.name if doc.customer else "",
                "subtotal": float(subtotal),
                "taxable": float(taxable),
                "tax_rate": float(doc.tax_rate or 0) if taxable else None,
                "tax_amount": float(tax),
                "exempt_reason": exempt.add(doc, subtotal - taxable),
            }
        )

    total_sales = sum((r[3] for r in rows), Decimal(0))
    total_taxable = sum((r[4] for r in rows), Decimal(0))
    tax_on_sales = sum((r[5] for r in rows if r[0] == "invoice"), Decimal(0))
    tax_credited = -sum((r[5] for r in rows if r[0] == "credit_memo"), Decimal(0))
    total_tax = tax_on_sales - tax_credited

    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "items": items,
        "total_sales": float(total_sales),
        "total_taxable": float(total_taxable),
        "total_non_taxable": float(total_sales - total_taxable),
        "tax_on_sales": float(tax_on_sales),
        "tax_credited": float(tax_credited),
        "total_tax": float(total_tax),
        "exempt_sales": exempt.rows(),
        "ledger": _sales_tax_ledger(db, start_date, end_date, total_tax),
        "use_tax": _use_tax_section(db, start_date, end_date),
        "basis": "accrual",
        "basis_note": None,
    }


@router.get("/sales-tax/by-location")
def sales_tax_by_location(
    start_date: date = Query(default=None),
    end_date: date = Query(default=None),
    db: Session = Depends(get_db),
):
    """Accrual sales-tax filing totals by the Classes used as locations."""
    from app.services.sales_tax_locations import report

    start_date = start_date or date(date.today().year, 1, 1)
    end_date = end_date or date.today()
    if start_date > end_date:
        raise HTTPException(status_code=422, detail="start_date must be on or before end_date")
    return report(db, start_date, end_date)


@router.get("/sales-tax/by-location/csv")
def sales_tax_by_location_csv(
    request: Request,
    start_date: date = Query(default=None),
    end_date: date = Query(default=None),
    db: Session = Depends(get_db),
):
    """Export a spreadsheet-safe sales-tax filing package grouped by location."""
    from app.routes.reports.financial import _company_name, _csv_download
    from app.services.sales_tax_locations import package_csv, report

    start_date = start_date or date(date.today().year, 1, 1)
    end_date = end_date or date.today()
    if start_date > end_date:
        raise HTTPException(status_code=422, detail="start_date must be on or before end_date")
    data = report(db, start_date, end_date)
    return _csv_download(
        package_csv(data, _company_name(db)),
        f"sales-tax-by-location_{start_date}_{end_date}.csv",
        request,
    )


def _filing_json_value(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {key: _filing_json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_filing_json_value(item) for item in value]
    return value


def _filing_out(filing: SalesTaxFiling) -> dict:
    return {
        "id": filing.id,
        "start_date": filing.start_date.isoformat(),
        "end_date": filing.end_date.isoformat(),
        "company_name": filing.company_name,
        "digest": filing.digest,
        "status": filing.status,
        "approved_by": filing.approved_by,
        "approved_at": filing.approved_at.isoformat() if filing.approved_at else None,
        "payload": json.loads(filing.payload_json),
    }


@router.post("/sales-tax/by-location/filings", status_code=201)
def create_sales_tax_filing(data: SalesTaxFilingCreate, db: Session = Depends(get_db)):
    """Freeze a dated location report so review and filing receipts use stable figures."""
    if data.start_date > data.end_date:
        raise HTTPException(status_code=422, detail="start_date must be on or before end_date")
    from app.routes.reports.financial import _company_name
    from app.services.sales_tax_locations import report

    payload = _filing_json_value(report(db, data.start_date, data.end_date))
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    filing = SalesTaxFiling(
        start_date=data.start_date,
        end_date=data.end_date,
        company_name=_company_name(db),
        payload_json=serialized,
        digest=hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
        status="draft",
    )
    db.add(filing)
    db.commit()
    db.refresh(filing)
    return _filing_out(filing)


@router.get("/sales-tax/filings/{filing_id}")
def get_sales_tax_filing(filing_id: int, db: Session = Depends(get_db)):
    filing = db.get(SalesTaxFiling, filing_id)
    if filing is None:
        raise HTTPException(status_code=404, detail="Sales-tax filing package not found")
    return _filing_out(filing)


@router.post("/sales-tax/filings/{filing_id}/approve")
def approve_sales_tax_filing(
    filing_id: int,
    db: Session = Depends(get_db),
):
    filing = db.get(SalesTaxFiling, filing_id)
    if filing is None:
        raise HTTPException(status_code=404, detail="Sales-tax filing package not found")
    if filing.status != "draft":
        raise HTTPException(status_code=409, detail="Only a draft filing package can be approved")
    payload = json.loads(filing.payload_json)
    exceptions = payload.get("exceptions") or []
    if exceptions:
        raise HTTPException(
            status_code=409,
            detail="This filing package has unresolved location, nexus or tax-rule exceptions. Correct them and create a fresh package before approval.",
        )
    from app.services.request_context import acting_username

    filing.status = "approved"
    filing.approved_by = acting_username.get() or "system"
    filing.approved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(filing)
    return _filing_out(filing)


@router.get("/sales-tax/filings/{filing_id}/csv")
def export_sales_tax_filing(filing_id: int, request: Request, db: Session = Depends(get_db)):
    filing = db.get(SalesTaxFiling, filing_id)
    if filing is None:
        raise HTTPException(status_code=404, detail="Sales-tax filing package not found")
    if filing.status != "approved":
        raise HTTPException(status_code=409, detail="Approve the filing package before exporting")
    from app.routes.reports.financial import _csv_download
    from app.services.sales_tax_locations import package_csv

    payload = json.loads(filing.payload_json)
    return _csv_download(
        package_csv(payload, filing.company_name),
        f"sales-tax-filing_{filing.start_date}_{filing.end_date}.csv",
        request,
    )


def _sales_tax_return_out(db: Session, tax_return: SalesTaxReturn) -> dict:
    filing = db.get(SalesTaxFiling, tax_return.filing_id)
    payload = json.loads(filing.payload_json) if filing else {}
    report_row = next(
        (
            row
            for row in payload.get("locations", [])
            if row.get("class_id")
            == getattr(db.get(SalesTaxLocation, tax_return.location_id), "class_id", None)
        ),
        {},
    )
    estimated = _q(report_row.get("estimated_tax", 0))
    payments = (
        db.query(SalesTaxReturnPayment)
        .filter(SalesTaxReturnPayment.return_id == tax_return.id)
        .order_by(SalesTaxReturnPayment.paid_on, SalesTaxReturnPayment.id)
        .all()
    )
    paid = _q(sum((Decimal(str(row.amount)) for row in payments), Decimal("0")))
    due = _q(tax_return.reported_tax)
    return {
        "id": tax_return.id,
        "filing_id": tax_return.filing_id,
        "location_id": tax_return.location_id,
        "jurisdiction_code": tax_return.jurisdiction_code,
        "period_start": tax_return.period_start.isoformat(),
        "period_end": tax_return.period_end.isoformat(),
        "taxable_sales": format(_q(tax_return.taxable_sales), "f"),
        "estimated_tax": format(estimated, "f"),
        "reported_tax": format(due, "f"),
        "variance_from_estimate": format(_q(due - estimated), "f"),
        "filed_on": tax_return.filed_on.isoformat(),
        "confirmation_number": tax_return.confirmation_number,
        "filed_by": tax_return.filed_by,
        "paid": format(paid, "f"),
        "balance_due": format(_q(due - paid), "f"),
        "payments": [
            {
                "id": row.id,
                "transaction_id": row.transaction_id,
                "paid_on": row.paid_on.isoformat(),
                "amount": format(_q(row.amount), "f"),
            }
            for row in payments
        ],
    }


@router.post("/sales-tax/returns", status_code=201)
def create_sales_tax_return(data: SalesTaxReturnCreate, db: Session = Depends(get_db)):
    filing = db.get(SalesTaxFiling, data.filing_id)
    if filing is None:
        raise HTTPException(status_code=404, detail="Sales-tax filing package not found")
    if filing.status != "approved":
        raise HTTPException(status_code=409, detail="Approve a clean filing package before recording the filed return")
    location = db.get(SalesTaxLocation, data.location_id)
    if location is None:
        raise HTTPException(status_code=404, detail="Sales-tax location not found")
    payload = json.loads(filing.payload_json)
    report_row = next(
        (row for row in payload.get("locations", []) if row.get("class_id") == location.class_id),
        None,
    )
    if report_row is None or report_row.get("jurisdiction") != location.jurisdiction_code:
        raise HTTPException(status_code=422, detail="The selected jurisdiction is not in the approved filing package")
    if data.taxable_sales < 0 or data.tax_due < 0:
        raise HTTPException(status_code=422, detail="Filed taxable sales and tax due cannot be negative")
    if data.filed_on < filing.end_date:
        raise HTTPException(status_code=422, detail="The return cannot be filed before its reporting period ends")
    confirmation = (data.confirmation_number or "").strip() or None
    if confirmation and len(confirmation) > 100:
        raise HTTPException(status_code=422, detail="Confirmation number must be 100 characters or fewer")
    if db.query(SalesTaxReturn.id).filter_by(filing_id=filing.id, location_id=location.id).first():
        raise HTTPException(status_code=409, detail="A return is already recorded for this location and filing package")
    tax_return = SalesTaxReturn(
        filing_id=filing.id,
        location_id=location.id,
        period_start=filing.start_date,
        period_end=filing.end_date,
        jurisdiction_code=location.jurisdiction_code,
        taxable_sales=_q(data.taxable_sales),
        reported_tax=_q(data.tax_due),
        filed_on=data.filed_on,
        confirmation_number=confirmation,
        filed_by=db.info.get("acting_username") or "operator",
    )
    db.add(tax_return)
    db.commit()
    db.refresh(tax_return)
    return _sales_tax_return_out(db, tax_return)


@router.get("/sales-tax/returns")
def list_sales_tax_returns(
    filing_id: Optional[int] = None,
    location_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    query = db.query(SalesTaxReturn)
    if filing_id is not None:
        query = query.filter(SalesTaxReturn.filing_id == filing_id)
    if location_id is not None:
        query = query.filter(SalesTaxReturn.location_id == location_id)
    rows = query.order_by(SalesTaxReturn.period_end.desc(), SalesTaxReturn.id.desc()).all()
    return [_sales_tax_return_out(db, row) for row in rows]


@router.get("/sales-tax/returns/{return_id}")
def get_sales_tax_return(return_id: int, db: Session = Depends(get_db)):
    tax_return = db.get(SalesTaxReturn, return_id)
    if tax_return is None:
        raise HTTPException(status_code=404, detail="Sales-tax return not found")
    return _sales_tax_return_out(db, tax_return)


@router.post("/sales-tax/returns/{return_id}/payments", status_code=201)
def pay_sales_tax_return(
    return_id: int,
    data: SalesTaxReturnPaymentCreate,
    db: Session = Depends(get_db),
):
    tax_return = db.get(SalesTaxReturn, return_id)
    if tax_return is None:
        raise HTTPException(status_code=404, detail="Sales-tax return not found")
    amount = _q(data.amount)
    if amount <= 0:
        raise HTTPException(status_code=422, detail="Payment amount must be positive")
    existing_paid = _q(
        db.query(sqlfunc.coalesce(sqlfunc.sum(SalesTaxReturnPayment.amount), 0))
        .filter(SalesTaxReturnPayment.return_id == return_id)
        .scalar()
    )
    outstanding = _q(Decimal(str(tax_return.reported_tax)) - existing_paid)
    if amount > outstanding:
        raise HTTPException(status_code=409, detail="Payment exceeds the remaining reported tax due")
    pay_date = data.date or date.today()
    if pay_date < tax_return.filed_on:
        raise HTTPException(status_code=422, detail="Payment date cannot predate the filed return")
    bank = db.get(Account, data.pay_from_account_id)
    if bank is None:
        raise HTTPException(status_code=404, detail="Bank account not found")
    if not bank.bank_kind:
        raise HTTPException(status_code=400, detail="Pick a bank or credit card account the tax was paid from")
    from app.services.accounting import create_journal_entry, get_sales_tax_account_id

    tax_account_id = get_sales_tax_account_id(db)
    if not tax_account_id:
        raise HTTPException(status_code=400, detail="Sales Tax Payable account (2200) not found")
    txn = create_journal_entry(
        db,
        pay_date,
        "Sales Tax Return Payment",
        [
            {"account_id": tax_account_id, "debit": amount, "credit": 0, "description": "Sales tax return payment"},
            {"account_id": bank.id, "debit": 0, "credit": amount, "description": "Sales tax return payment"},
        ],
        source_type="sales_tax_payment",
        source_id=tax_return.id,
        reference=(data.reference or "").strip() or None,
    )
    payment = SalesTaxReturnPayment(
        return_id=tax_return.id,
        transaction_id=txn.id,
        amount=amount,
        paid_on=pay_date,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return {
        "id": payment.id,
        "return_id": payment.return_id,
        "transaction_id": payment.transaction_id,
        "paid_on": payment.paid_on.isoformat(),
        "amount": format(amount, "f"),
    }


def _sales_tax_cash(db: Session, start_date, end_date):
    """The report on the cash basis (#483): the tax collected on money
    received in the dates, each payment's allocation to an invoice taking
    that invoice's sales, taxable amount and tax by the running-total rule
    its own 2200 cash lines were written by (#804): the rounded share of
    all that has been settled less what the earlier settlements took, so a
    fully paid invoice reads its whole tax, as 2200 does. Credit
    memos are accrual documents and never counted: no cash came for them.
    An early-payment discount is the exception (#664): it settles its share
    as a payment does, and its cash lines take that share of the tax."""
    from sqlalchemy.orm import joinedload, selectinload

    from app.models.payments import Payment, PaymentAllocation
    from app.services.currency import to_home

    payments = (
        db.query(Payment)
        .options(
            selectinload(Payment.allocations)
            .joinedload(PaymentAllocation.invoice)
            .options(joinedload(Invoice.customer), selectinload(Invoice.lines))
        )
        .filter(Payment.date >= start_date, Payment.date <= end_date)
        .filter(Payment.is_voided.isnot(True))
        .all()
    )
    # An early-payment discount settles its share of an invoice with no
    # cash, and the cash basis recognizes it as it does a payment (#664),
    # so the discount takes its share of the sales and the tax here too.
    from app.models.credit_memos import CreditMemo, CreditMemoStatus

    discounts = (
        db.query(CreditMemo)
        .options(
            joinedload(CreditMemo.original_invoice).options(
                joinedload(Invoice.customer), selectinload(Invoice.lines)
            )
        )
        .filter(CreditMemo.discount_payment_id.isnot(None))
        .filter(CreditMemo.status != CreditMemoStatus.VOID)
        .filter(CreditMemo.date >= start_date, CreditMemo.date <= end_date)
        .all()
    )
    settled = [
        (pay, alloc.invoice, alloc.amount)
        for pay in payments
        for alloc in pay.allocations
    ] + [(cm, cm.original_invoice, cm.total) for cm in discounts]
    in_dates = {(type(pay).__name__, pay.id) for pay, _inv, _amount in settled}
    invoices = {
        inv.id: inv
        for _pay, inv, _amount in settled
        if inv is not None and inv.status != InvoiceStatus.VOID
    }
    settlements = _settlements_of(db, list(invoices))
    rows = []
    for inv in invoices.values():
        fx = Decimal(str(inv.exchange_rate or 1))
        # The base the payment's own cash lines were prorated on: the
        # invoice's amount due when it was issued, net of the retainage
        # it holds back and with any it releases (a pay application's,
        # #555). Dividing by the invoice total read less tax than 2200's
        # cash lines took on a retainage invoice (2.30.0 gate NEW-184).
        due = to_home(
            Decimal(str(inv.total or 0))
            - Decimal(str(inv.retainage_held or 0))
            + Decimal(str(inv.retainage_released or 0)),
            fx,
        )
        if due == 0:
            continue
        tax_full = to_home(inv.tax_amount or 0, fx)
        taxable_full = (
            to_home(taxable_subtotal(inv.lines), fx) if tax_full > 0 else _q(0)
        )
        subtotal_full = to_home(inv.subtotal or 0, fx)
        # Each settlement takes the rounded running total less what the
        # ones before it took (#804), as its cash lines do, so a fully
        # settled invoice reads its whole tax here and on 2200. The ones
        # before the dates count toward the running total, unlisted.
        prior = Decimal("0")
        for pay, applied in settlements[inv.id]:
            applied = to_home(applied, fx)
            if applied == 0:
                continue
            if (type(pay).__name__, pay.id) in in_dates:
                rows.append(
                    (
                        pay,
                        inv,
                        cash_basis.running_share(subtotal_full, prior, applied, due),
                        cash_basis.running_share(taxable_full, prior, applied, due),
                        cash_basis.running_share(tax_full, prior, applied, due),
                    )
                )
            prior += applied
    rows.sort(key=lambda r: (r[0].date, r[0].id, str(r[1].invoice_number)))

    exempt = _ExemptSales(db)
    items = [
        {
            "type": "invoice",
            "date": pay.date.isoformat(),
            "number": inv.invoice_number,
            "invoice_number": inv.invoice_number,
            "memo_number": None,
            "customer_name": inv.customer.name if inv.customer else "",
            "subtotal": float(subtotal),
            "taxable": float(taxable),
            "tax_rate": float(inv.tax_rate or 0) if taxable else None,
            "tax_amount": float(tax),
            "exempt_reason": exempt.add(inv, subtotal - taxable),
        }
        for pay, inv, subtotal, taxable, tax in rows
    ]
    total_sales = sum((r[2] for r in rows), Decimal(0))
    total_taxable = sum((r[3] for r in rows), Decimal(0))
    total_tax = sum((r[4] for r in rows), Decimal(0))
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "items": items,
        "total_sales": float(total_sales),
        "total_taxable": float(total_taxable),
        "total_non_taxable": float(total_sales - total_taxable),
        "tax_on_sales": float(total_tax),
        "tax_credited": 0.0,
        "total_tax": float(total_tax),
        "exempt_sales": exempt.rows(),
        "ledger": _sales_tax_ledger(db, start_date, end_date, total_tax, "cash"),
        "use_tax": _use_tax_section(db, start_date, end_date, "cash"),
        "basis": "cash",
        "basis_note": cash_basis.receivable_note(db, end_date, "cash"),
    }


class _ExemptSales:
    """The report's Exempt sales section (#864): each sale's untaxed amount
    (its sales less its taxable amount, so the section adds up to the
    Non-taxable sales line) under the reason it is untaxed: the kind on the
    document's own copy of its job's certificate when the sale is exempt as
    a whole, no certificate on file when it has no copy, or lines left
    untaxed one by one on a taxed sale (services/tax_exemption.exempt_reason).
    The copy is the document's, so an edit of the job never moves a sale
    already made to another reason."""

    def __init__(self, db: Session):
        self.db = db
        self.amounts: dict[str, Decimal] = {}

    def add(self, doc, untaxed) -> Optional[str]:
        from app.services.tax_exemption import exempt_reason

        untaxed = _q(untaxed)
        if untaxed == 0:
            return None
        reason = exempt_reason(doc)
        self.amounts[reason] = self.amounts.get(reason, Decimal(0)) + untaxed
        return reason

    def rows(self) -> list[dict]:
        from app.services.tax_exemption import EXEMPT_REASON_LABELS, EXEMPT_REASONS

        return [
            {
                "reason": reason,
                "label": EXEMPT_REASON_LABELS[reason],
                "amount": float(self.amounts[reason]),
            }
            for reason in EXEMPT_REASONS
            if self.amounts.get(reason, Decimal(0)) != 0
        ]


def _settlements_of(db: Session, invoice_ids) -> dict:
    """{invoice id: [(payment or discount credit memo, amount)]}: what
    settles part of each invoice and stands, in the order it was entered
    (date, then entry), which is the order its cash lines are settled in
    (#804)."""
    from app.models.credit_memos import CreditMemo, CreditMemoStatus
    from app.models.payments import Payment, PaymentAllocation

    out: dict = {i: [] for i in invoice_ids}
    if not out:
        return out
    for alloc, pay in (
        db.query(PaymentAllocation, Payment)
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .filter(
            PaymentAllocation.invoice_id.in_(out),
            Payment.is_voided.isnot(True),
        )
        .order_by(PaymentAllocation.id)
    ):
        out[alloc.invoice_id].append((pay, Decimal(str(alloc.amount or 0))))
    for cm in (
        db.query(CreditMemo)
        .filter(
            CreditMemo.original_invoice_id.in_(out),
            CreditMemo.discount_payment_id.isnot(None),
            CreditMemo.status != CreditMemoStatus.VOID,
        )
        .order_by(CreditMemo.id)
    ):
        out[cm.original_invoice_id].append((cm, Decimal(str(cm.total or 0))))
    for settlements in out.values():
        settlements.sort(key=lambda s: (s[0].date, s[0].transaction_id or 0))
    return out


def _sales_tax_ledger(
    db: Session, start_date, end_date, total_tax: Decimal, basis: str = "accrual"
):
    """What Sales Tax Payable (2200) says for the same period: the tax posted
    to it (sales and credit memos, and anything else that touched it), the
    payments made, the balance owed at the end date, and how far the posted
    tax is from the report's total. A difference names a posting the report
    cannot see: tax on a bill, a journal entry, a void of an earlier sale."""
    from sqlalchemy import or_

    from app.models.transactions import Transaction, TransactionLine
    from app.services import control_accounts

    tax_id = control_accounts.find(db, "2200")
    if tax_id is None:
        return None
    account = db.get(Account, tax_id)

    def owed(*conds) -> Decimal:
        dr, cr = (
            db.query(
                sqlfunc.coalesce(sqlfunc.sum(TransactionLine.debit), 0),
                sqlfunc.coalesce(sqlfunc.sum(TransactionLine.credit), 0),
            )
            .join(Transaction, TransactionLine.transaction_id == Transaction.id)
            .filter(TransactionLine.account_id == tax_id, *conds)
            .execution_options(**cash_basis.reading(basis))
            .one()
        )
        return _q(Decimal(str(cr)) - Decimal(str(dr)))

    in_period = (Transaction.date >= start_date, Transaction.date <= end_date)
    payment = Transaction.source_type == "sales_tax_payment"
    posted = owed(*in_period, or_(Transaction.source_type.is_(None), ~payment))
    # Tax paid to suppliers that bills and vendor credits posted here before
    # 2.18 (it is part of a purchase's cost now, never Sales Tax Payable).
    # Named so the difference it causes is explained, with the correction.
    purchase = Transaction.source_type.in_(
        ("bill", "bill_void", "vendor_credit", "vendor_credit_void")
    )
    return {
        "account_number": account.account_number,
        "account_name": account.name,
        "tax_posted": float(posted),
        "payments": float(-owed(*in_period, payment)),
        "balance": float(owed(Transaction.date <= end_date)),
        "difference": float(_q(total_tax - posted)),
        "purchase_tax": float(-owed(*in_period, purchase)),
        "purchase_tax_to_date": float(-owed(Transaction.date <= end_date, purchase)),
    }


# The entries that accrue use tax on 2220 Use Tax Payable: the bills that
# post it, their voids and edits, and (on the cash basis) the bill payments
# that recognize it. Any other debit to 2220 is the tax paid to the agency.
_USE_TAX_ACCRUING = (
    "bill",
    "bill_void",
    "bill_edit",
    "bill_payment",
    "bill_payment_void",
)


def _use_tax_section(db: Session, start_date, end_date, basis: str = "accrual"):
    """The Use tax section (construction): the use tax material bills accrued
    on 2220 Use Tax Payable in the dates, line by line, what was paid, and
    the balance owed at the end date. None for a company that is not
    construction and whose 2220 never moved (a report read creates nothing)."""
    from sqlalchemy import and_, or_

    from app.models.bills import Bill
    from app.models.jobs import Job
    from app.models.transactions import Transaction, TransactionLine
    from app.services.purchase_posting import use_tax_rate
    from app.services.terminology import terms_from_db

    account = db.query(Account).filter(Account.name == "Use Tax Payable").first()
    construction = terms_from_db(db).is_construction
    if account is None:
        return None if not construction else _empty_use_tax(db, use_tax_rate)

    def lines(*conds):
        return (
            db.query(TransactionLine, Transaction)
            .join(Transaction, TransactionLine.transaction_id == Transaction.id)
            .filter(TransactionLine.account_id == account.id, *conds)
            .execution_options(**cash_basis.reading(basis))
        )

    accruing = Transaction.source_type.in_(_USE_TAX_ACCRUING)
    paying = or_(Transaction.source_type.is_(None), ~accruing)
    in_period = and_(Transaction.date >= start_date, Transaction.date <= end_date)

    def net(query) -> Decimal:
        return _q(
            sum(
                (
                    Decimal(str(tl.credit or 0)) - Decimal(str(tl.debit or 0))
                    for tl, _t in query
                ),
                Decimal("0"),
            )
        )

    if not construction and not lines().first():
        return None
    items = []
    for tl, txn in lines(in_period, accruing).order_by(
        Transaction.date, TransactionLine.id
    ):
        # a bill's own entries carry its id; a payment's carry the payment's
        on_bill = txn.source_type in ("bill", "bill_void", "bill_edit")
        bill = db.get(Bill, txn.source_id) if on_bill and txn.source_id else None
        job = db.get(Job, tl.job_id) if tl.job_id else None
        items.append(
            {
                "date": txn.date.isoformat(),
                "type": txn.source_type,
                "bill_id": bill.id if bill else None,
                "bill_number": bill.bill_number if bill else None,
                "vendor_name": bill.vendor.name if bill and bill.vendor else "",
                "job_name": job.name if job else "",
                "description": re.sub(r" \([\d.]+%\)$", "", tl.description or ""),
                "rate": _booked_use_tax_rate(tl.description),
                "amount": float(
                    _q(Decimal(str(tl.credit or 0)) - Decimal(str(tl.debit or 0)))
                ),
            }
        )
    return {
        "account_id": account.id,
        "account_number": account.account_number,
        "account_name": account.name,
        "rate": float(use_tax_rate(db)),
        "items": items,
        "accrued": float(net(lines(in_period, accruing))),
        "paid": float(-net(lines(in_period, paying))),
        "balance": float(net(lines(Transaction.date <= end_date))),
    }


def _booked_use_tax_rate(memo: Optional[str]):
    """The rate (a fraction) an accrual was booked at, read from the "(6.5%)"
    its memo ends with; None for an entry that does not carry one."""
    match = re.search(r"\(([\d.]+)%\)$", memo or "")
    if match is None:
        return None
    return float(Decimal(match.group(1)) / Decimal("100"))


def _empty_use_tax(db: Session, use_tax_rate):
    """A construction company whose 2220 does not exist yet: nothing accrued."""
    return {
        "account_id": None,
        "account_number": None,
        "account_name": "Use Tax Payable",
        "rate": float(use_tax_rate(db)),
        "items": [],
        "accrued": 0.0,
        "paid": 0.0,
        "balance": 0.0,
    }


# ── Sales Tax: Print, Save PDF and Save CSV (#806) ───────────────────────


def _sales_tax_period(data: dict) -> str:
    period = f"{data['start_date']} — {data['end_date']}"
    if data.get("basis") == "cash":
        period += " (cash basis)"
    return period


def _sales_tax_sections(data: dict, t) -> list[dict]:
    """The Sales Tax report on the report PDF theme: the screen's rows (an
    invoice or credit memo each, a credit memo's figures negative), its
    totals and the check against Sales Tax Payable; then the Use tax
    section when the screen shows one."""
    from app.routes.reports.financial import _money
    from app.services.pdf_service import _format_tax_percent

    rows = []
    for i in data["items"]:
        number = i["number"] or ""
        if i["type"] == "credit_memo":
            number = f"{number} (credit memo)"
        rows.append(
            {
                "cells": [
                    i["date"],
                    number,
                    i["customer_name"],
                    _money(i["subtotal"]),
                    _money(i["taxable"]),
                    (
                        ""
                        if i["tax_rate"] is None
                        else f"{_format_tax_percent(i['tax_rate'])}%"
                    ),
                    _money(i["tax_amount"]),
                ]
            }
        )
    rows.append(
        {
            "cells": [
                "Total",
                "",
                "",
                _money(data["total_sales"]),
                _money(data["total_taxable"]),
                "",
                _money(data["total_tax"]),
            ],
            "style": "grand-total",
        }
    )
    blank = ["", "", "", "", "", ""]
    rows.append(
        {
            "cells": [
                "Non-taxable sales",
                "",
                "",
                _money(data["total_non_taxable"]),
                "",
                "",
                "",
            ]
        }
    )
    rows.append({"cells": ["Tax on sales", *blank[:5], _money(data["tax_on_sales"])]})
    rows.append(
        {
            "cells": [
                "Less tax on credit memos",
                *blank[:5],
                _money(data["tax_credited"]),
            ]
        }
    )
    rows.append(
        {
            "cells": ["Tax collected", *blank[:5], _money(data["total_tax"])],
            "style": "subtotal",
        }
    )
    ledger = data.get("ledger")
    exempt_rows = [
        {"cells": [e["label"], _money(e["amount"])]}
        for e in data.get("exempt_sales") or []
    ]
    notes = [data.get("basis_note")] if data.get("basis_note") else []
    if ledger:
        name = " ".join(
            p for p in (ledger["account_number"], ledger["account_name"]) if p
        )
        rows.append(
            {"cells": [f"{name}: tax posted", *blank[:5], _money(ledger["tax_posted"])]}
        )
        rows.append(
            {
                "cells": [
                    "Difference from this report",
                    *blank[:5],
                    _money(ledger["difference"]),
                ]
            }
        )
        rows.append(
            {"cells": ["Paid this period", *blank[:5], _money(ledger["payments"])]}
        )
        rows.append(
            {
                "cells": [
                    f"Owed at {data['end_date']}",
                    *blank[:5],
                    _money(ledger["balance"]),
                ],
                "style": "subtotal",
            }
        )
        if abs(Decimal(str(ledger["difference"]))) >= Decimal("0.005"):
            notes.append(
                f"{name} differs from this report by {_money(ledger['difference'])}. "
                "Something other than a sale or credit memo posted to the account "
                "in these dates (tax on a bill, a journal entry, a void of an "
                "earlier sale)."
            )
    sections = [
        {
            "title": "Sales Tax Report",
            "period": _sales_tax_period(data),
            "columns": [
                "Date",
                f"{t('Invoice')} / Credit Memo",
                t("Customer"),
                "Sales",
                "Taxable",
                "Rate",
                "Tax",
            ],
            "text_columns": 3,
            "rows": rows,
            "note": " ".join(notes) or None,
        }
    ]
    if exempt_rows:
        # by reason, as the state returns ask for them (#864)
        exempt_rows.append(
            {
                "cells": ["Total exempt sales", _money(data["total_non_taxable"])],
                "style": "grand-total",
            }
        )
        sections.append(
            {
                "title": "Exempt Sales",
                "period": _sales_tax_period(data),
                "columns": ["Reason", "Sales"],
                "text_columns": 1,
                "rows": exempt_rows,
            }
        )
    use = data.get("use_tax")
    if use:
        use_rows = [
            {
                "cells": [
                    i["date"],
                    (i["bill_number"] or "")
                    + (" (void)" if i["type"] == "bill_void" else ""),
                    i["vendor_name"],
                    i["job_name"],
                    i["description"],
                    "" if i["rate"] is None else f"{_format_tax_percent(i['rate'])}%",
                    _money(i["amount"]),
                ]
            }
            for i in use["items"]
        ]
        use_rows.append({"cells": ["Accrued", *blank[:5], _money(use["accrued"])]})
        use_rows.append({"cells": ["Paid", *blank[:5], _money(use["paid"])]})
        use_rows.append(
            {
                "cells": [
                    f"Owed at {data['end_date']}",
                    *blank[:5],
                    _money(use["balance"]),
                ],
                "style": "grand-total",
            }
        )
        sections.append(
            {
                "title": "Use Tax",
                "period": _sales_tax_period(data),
                "columns": [
                    "Date",
                    "Bill",
                    "Vendor",
                    t("Job"),
                    "Line",
                    "Rate",
                    "Use tax",
                ],
                "text_columns": 5,
                "rows": use_rows,
            }
        )
    return sections


@router.get("/sales-tax/pdf")
def sales_tax_pdf(
    start_date: date = Query(default=None),
    end_date: date = Query(default=None),
    basis: str = _BASIS_QUERY,
    db: Session = Depends(get_db),
):
    """The Sales Tax report as a PDF (#806): the period, the basis, the
    screen's rows and totals, and the check against Sales Tax Payable."""
    from app.routes.reports.financial import _pdf_response
    from app.services.terminology import terms_from_db

    data = sales_tax_report(start_date, end_date, basis, db)
    return _pdf_response(
        _sales_tax_sections(data, terms_from_db(db)),
        db,
        f"sales-tax_{data['start_date']}_{data['end_date']}.pdf",
    )


@router.get("/sales-tax/csv")
def sales_tax_csv_route(
    request: Request,
    start_date: date = Query(default=None),
    end_date: date = Query(default=None),
    basis: str = _BASIS_QUERY,
    db: Session = Depends(get_db),
):
    """The Sales Tax report as a spreadsheet (#806): one row per invoice or
    credit memo, then the totals and the check against Sales Tax Payable."""
    from app.routes.reports.financial import _company_name, _csv_download
    from app.services.ledger_exports import sales_tax_csv

    data = sales_tax_report(start_date, end_date, basis, db)
    return _csv_download(
        sales_tax_csv(data, _company_name(db)),
        f"sales-tax_{data['start_date']}_{data['end_date']}.csv",
        request,
    )


@router.post("/sales-tax/pay")
def pay_sales_tax(data: SalesTaxPaymentRequest, db: Session = Depends(get_db)):
    """Record a sales tax payment — DR Sales Tax Payable, CR Bank Account"""
    from app.services.accounting import create_journal_entry, get_sales_tax_account_id
    from app.services.closing_date import check_closing_date

    pay_date = data.date or date.today()
    check_closing_date(db, pay_date)

    amount = _q(data.amount)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be positive")

    bank_account = (
        db.query(Account).filter(Account.id == data.pay_from_account_id).first()
    )
    if not bank_account:
        raise HTTPException(status_code=404, detail="Bank account not found")
    # Tax is paid out of a bank or card account. The picker used to offer
    # every asset (Accounts Receivable, Inventory, Undeposited Funds ...)
    # and the credit landed wherever the user pointed it.
    if not bank_account.bank_kind:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{bank_account.name} is not a bank or credit card account. "
                "Pick the bank or credit card account the tax was paid from."
            ),
        )

    tax_account_id = get_sales_tax_account_id(db)
    if not tax_account_id:
        raise HTTPException(
            status_code=400, detail="Sales Tax Payable account (2200) not found"
        )

    journal_lines = [
        {
            "account_id": tax_account_id,
            "debit": amount,
            "credit": Decimal("0"),
            "description": "Sales tax payment",
        },
        {
            "account_id": bank_account.id,
            "debit": Decimal("0"),
            "credit": amount,
            "description": "Sales tax payment",
        },
    ]

    reference = data.reference if data.reference is not None else data.check_number

    txn = create_journal_entry(
        db,
        pay_date,
        "Sales Tax Payment",
        journal_lines,
        source_type="sales_tax_payment",
        reference=reference,
    )
    db.commit()
    return {"status": "ok", "transaction_id": txn.id, "amount": float(amount)}


def ap_aging_report(db: Session, as_of_date: date) -> dict:
    """The A/P Aging report's figures, in home currency, netted of the credits
    a vendor holds for us (unapplied vendor credits and the part of a bill
    payment not yet applied to a bill), so the total equals account 2000 and
    each vendor's row equals the vendor balance. The analytics page and the
    assistant read these too, so no two views of payables disagree (found
    integrating the 2.17.3 exploratory fixes: the A/R side had been made to
    tie; this side still summed raw document-currency balances)."""
    from app.services.contact_balances import home_amount
    from app.services.open_balances import (
        open_bills_as_of,
        unapplied_bill_payments_as_of,
        unapplied_vendor_credits_as_of,
    )

    vendor_names = {v.id: v.name for v in db.query(Vendor.id, Vendor.name).all()}
    aging: dict = {}

    def row(vid):
        if vid not in aging:
            aging[vid] = {
                "vendor_name": vendor_names.get(vid, "Unknown"),
                "vendor_id": vid,
                "current": Decimal(0),
                "over_30": Decimal(0),
                "over_60": Decimal(0),
                "over_90": Decimal(0),
                "total": Decimal(0),
                "unapplied_credits": Decimal(0),
            }
        return aging[vid]

    # What was open on the date, not what is open today: a bill paid since
    # still counts, so the total is account 2000 on that date, as the A/R
    # side does. Only bills dated on or before it (#285).
    bills = open_bills_as_of(db, as_of_date)
    for bill, open_amount in bills:
        r = row(bill.vendor_id)
        # A bill with no due date (bills made from a PO before 2.18
        # never got one) ages from its date and terms, not as current.
        # by the bill's own rule (#664): its term if it was saved under one,
        # else the old reading of its text, never a term added since
        due = bill.due_date or document_due_date(db, bill)
        days = (as_of_date - due).days
        bal = home_amount(open_amount, bill.exchange_rate)
        if days <= 0:
            r["current"] += bal
        elif days <= 30:
            r["over_30"] += bal
        elif days <= 60:
            r["over_60"] += bal
        else:
            r["over_90"] += bal
        r["total"] += bal

    def credit(vid, amount):
        # A credit has no due date, so it reduces the newest bucket — it is
        # money available now, not money aged — and shows on its own line,
        # because "you owe 700" and "you owe 1,000 and hold a 300 credit" are
        # different facts to a person about to pay a vendor (issue #129).
        r = row(vid)
        r["unapplied_credits"] += amount
        r["current"] -= amount
        r["total"] -= amount

    for vc, left in unapplied_vendor_credits_as_of(db, as_of_date):
        credit(vc.vendor_id, _q(left))

    for bp, left in unapplied_bill_payments_as_of(db, as_of_date):
        credit(bp.vendor_id, home_amount(left, bp.exchange_rate))

    # A journal entry on A/P that names the vendor (#897): QuickBooks keeps it
    # as the vendor's payable and an import carries it. The vendor's entries
    # that lower what is owed pay its oldest raising ones first (#917), so
    # what is still owed ages from the entry it is owed on, and only a
    # payment with nothing left to pay is a credit, as a vendor credit is.
    from app.services.control_journal_lines import aging_bucket, applied, payable_lines

    for vid, aged in applied(payable_lines(db, as_of_date, named_only=True)).items():
        for on, left in aged.open_items:
            r = row(vid)
            r[aging_bucket(as_of_date, on)] += left
            r["total"] += left
        if aged.credit:
            credit(vid, aged.credit)

    _COLS = ("current", "over_30", "over_60", "over_90", "total", "unapplied_credits")
    items = sorted(aging.values(), key=lambda i: (i["vendor_name"] or "").lower())
    totals = {"vendor_name": "TOTAL", "vendor_id": 0}
    for k in _COLS:
        totals[k] = float(sum((i[k] for i in items), Decimal(0)))
    for item in items:
        for k in _COLS:
            item[k] = float(item[k])
    return {"as_of_date": as_of_date.isoformat(), "items": items, "totals": totals}


@router.get("/ap-aging", dependencies=[Depends(refuse_unknown_filters)])
def ap_aging(as_of_date: date = Query(default=None), db: Session = Depends(get_db)):
    """AP Aging report — mirrors AR aging but for bills."""
    return ap_aging_report(db, as_of_date or date.today())


@router.get("/ap-aging/detail", dependencies=[Depends(refuse_unknown_filters)])
def ap_aging_detail(
    vendor_id: int = Query(...),
    as_of_date: date = Query(default=None),
    db: Session = Depends(get_db),
):
    """One vendor's line on the A/P Aging, opened (checklist 4.5): each open
    bill with its age and bucket, and `other` for the credits and journal
    lines the aging nets off, so the bills and `other` add up to the
    vendor's total on the report."""
    from app.services.contact_balances import home_amount
    from app.services.open_balances import open_bills_as_of

    as_of = as_of_date or date.today()
    vendor = db.query(Vendor).filter(Vendor.id == vendor_id).first()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")
    report = ap_aging_report(db, as_of)
    row = next((i for i in report["items"] if i["vendor_id"] == vendor_id), None)
    total = Decimal(str(row["total"])) if row else Decimal(0)

    bills = []
    bills_sum = Decimal(0)
    for bill, open_amount in open_bills_as_of(db, as_of):
        if bill.vendor_id != vendor_id:
            continue
        due = bill.due_date or document_due_date(db, bill)
        days = (as_of - due).days
        if days <= 0:
            bucket = "current"
        elif days <= 30:
            bucket = "over_30"
        elif days <= 60:
            bucket = "over_60"
        else:
            bucket = "over_90"
        bal = home_amount(open_amount, bill.exchange_rate)
        bills_sum += bal
        bills.append(
            {
                "bill_id": bill.id,
                "bill_number": bill.bill_number,
                "date": bill.date.isoformat() if bill.date else None,
                "due_date": due.isoformat(),
                "days_past_due": days,
                "bucket": bucket,
                "balance": float(bal),
            }
        )
    return {
        "vendor_id": vendor.id,
        "vendor_name": vendor.name,
        "as_of_date": as_of.isoformat(),
        "bills": bills,
        "other": float(total - bills_sum),
        "total": float(total),
    }


@router.get("/ap-aging/xlsx", dependencies=[Depends(refuse_unknown_filters)])
def ap_aging_xlsx_route(
    as_of_date: date = Query(default=None),
    db: Session = Depends(get_db),
):
    """The A/P Aging as an Excel workbook: the same rows as its CSV (10.3)."""
    from fastapi.responses import Response
    from app.routes.reports.financial import _company_name
    from app.services.ledger_exports import aging_csv
    from app.services.report_xlsx import MIME_XLSX, table_workbook
    from app.services.request_utils import content_disposition

    data = ap_aging_report(db, as_of_date or date.today())
    text = aging_csv(data, _company_name(db), "ap")
    name = f"ap-aging_{data['as_of_date']}.xlsx"
    return Response(
        content=table_workbook(text, "A-P Aging"),
        media_type=MIME_XLSX,
        headers={"Content-Disposition": content_disposition(name, "attachment")},
    )


@router.get("/ap-aging/csv", dependencies=[Depends(refuse_unknown_filters)])
def ap_aging_csv_route(
    request: Request,
    as_of_date: date = Query(default=None),
    db: Session = Depends(get_db),
):
    """The A/P Aging as a spreadsheet (#393): the file the Accountant's
    Package carries, on its own. Always the whole company, as the screen
    is (opened from a vendor's page it only highlights their row)."""
    from app.routes.csv import _csv_response
    from app.routes.reports.financial import _company_name
    from app.services.ledger_exports import aging_csv

    data = ap_aging_report(db, as_of_date or date.today())
    name = f"ap-aging_{data['as_of_date']}"
    return _csv_response(
        aging_csv(data, _company_name(db), "ap"), f"{name}.csv", request
    )


@router.get("/ap-aging/pdf", dependencies=[Depends(refuse_unknown_filters)])
def ap_aging_pdf(as_of_date: date = Query(default=None), db: Session = Depends(get_db)):
    """The A/P Aging in the report PDF theme (#808): the as-of date, the
    buckets, a row per vendor and the totals, as the screen shows them.
    Always the whole company, as the screen and Save CSV are."""
    from app.routes.reports.financial import _pdf_response
    from app.services.ledger_exports import aging_section
    from app.services.terminology import terms_from_db

    data = ap_aging_report(db, as_of_date or date.today())
    return _pdf_response(
        [aging_section(data, "ap", terms_from_db(db))],
        db,
        f"ap-aging_{data['as_of_date']}.pdf",
    )


@router.get("/1099-summary")
def report_1099_summary(
    year: int = Query(
        default=None, ge=2000, le=2100, description="A tax year, 2000 to 2100"
    ),
    db: Session = Depends(get_db),
):
    """1099 Summary: total payments to 1099 vendors for a year."""
    if not year:
        year = date.today().year

    from app.models.bills import BillPayment, BillPaymentAllocation

    from app.services.form_1099 import is_1099_vendor, register_payment_totals

    # The same rule as the 1099-NEC / 1096, so a vendor on this summary is
    # on those forms too (NEC type).
    vendors_1099 = db.query(Vendor).filter(is_1099_vendor()).all()
    if not vendors_1099:
        return {"year": year, "items": [], "total": 0, "vendors_above_threshold": 0}

    # Single query: sum bill payment allocations grouped by vendor for the year.
    # Replaces a query-per-vendor loop that made this O(N) in DB round-trips.
    totals_by_vendor = dict(
        db.query(
            BillPayment.vendor_id,
            sqlfunc.coalesce(sqlfunc.sum(BillPaymentAllocation.amount), 0),
        )
        .join(
            BillPaymentAllocation,
            BillPaymentAllocation.bill_payment_id == BillPayment.id,
        )
        .filter(sqlfunc.extract("year", BillPayment.date) == year)
        # a voided payment keeps its allocation rows (the void restores the
        # bills' balances and flags the payment); it is not money paid (#287)
        .filter(BillPayment.is_voided.isnot(True))
        .group_by(BillPayment.vendor_id)
        .all()
    )
    # plus the register entries that name the vendor (#590): the same source
    # the 1099-NEC adds beside bill payments
    for vid, paid in register_payment_totals(db, year).items():
        totals_by_vendor[vid] = Decimal(str(totals_by_vendor.get(vid, 0))) + paid

    from app.services.form_1099 import nec_threshold

    threshold = nec_threshold(year)  # $600 through 2025, $2,000 from 2026
    items = []
    total = Decimal(0)
    above_threshold = 0
    missing_w9 = 0  # reportable, and no W-9 on file (#257)

    for vendor in vendors_1099:
        vendor_total = Decimal(str(totals_by_vendor.get(vendor.id, 0) or 0))
        total += vendor_total
        flagged = vendor_total >= threshold
        if flagged:
            above_threshold += 1
            if not vendor.w9_on_file:
                missing_w9 += 1

        items.append(
            {
                "vendor_id": vendor.id,
                "vendor_name": vendor.name,
                "tax_id": vendor.tax_id or "",
                "vendor_1099_type": vendor.vendor_1099_type or "NEC",
                "total_paid": float(vendor_total),
                "above_threshold": flagged,
                "w9_on_file": bool(vendor.w9_on_file),
            }
        )

    items.sort(key=lambda x: x["total_paid"], reverse=True)

    return {
        "year": year,
        "items": items,
        "total": float(total),
        "vendors_above_threshold": above_threshold,
        "vendors_missing_w9": missing_w9,
        "threshold": float(threshold),
    }

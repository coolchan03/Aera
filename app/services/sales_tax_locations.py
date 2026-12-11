"""Accrual sales-tax filing totals grouped by the Classes used as locations.

The source amounts are the saved sales documents and their tax flags/rates.
Each document's recorded tax is allocated among its locations so that the
location package always adds back to the tax already posted for that document.
"""

from __future__ import annotations

import io
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy.orm import selectinload

from app.models.classes import TxnClass
from app.models.credit_memos import CreditMemo, CreditMemoStatus
from app.models.invoices import Invoice, InvoiceStatus
from app.models.sales_tax import (
    SalesTaxExemptionCertificate,
    SalesTaxLocation,
    SalesTaxNexusPeriod,
    SalesTaxRule,
)
from app.services.csv_export import _SafeWriter
from app.services.currency import to_home

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def _q(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def _location_key(line, document) -> tuple[int | None, str]:
    class_id = line.class_id or document.class_id
    if class_id is not None:
        return class_id, ""
    # Invoice lines imported from older files can retain their typed class
    # name even when no class row was available to link at import time.
    return None, (getattr(line, "class_name", None) or "Unassigned")


def _add_document(
    rows: dict,
    exceptions: list[dict],
    doc,
    kind: str,
    classes: dict[int, TxnClass],
    locations_by_class: dict[int, SalesTaxLocation],
    rules_by_location: dict[int, list[SalesTaxRule]],
    nexus_by_location: dict[int, list[SalesTaxNexusPeriod]],
    exemptions_by_customer_location: dict[tuple[int, int], list[SalesTaxExemptionCertificate]],
) -> None:
    exchange_rate = Decimal(str(getattr(doc, "exchange_rate", None) or 1))
    sign = Decimal("-1") if kind == "credit_memo" else Decimal("1")
    customer = getattr(doc, "customer", None)
    customer_exempt = customer is not None and customer.is_taxable is False
    bases: dict[tuple[int | None, str], Decimal] = defaultdict(lambda: ZERO)
    sales: dict[tuple[int | None, str], Decimal] = defaultdict(lambda: ZERO)
    for line in doc.lines:
        key = _location_key(line, doc)
        amount = _q(to_home(line.amount or 0, exchange_rate))
        sales[key] += amount * sign
        if line.is_taxable is not False and not customer_exempt:
            bases[key] += amount

    tax = _q(to_home(doc.tax_amount or 0, exchange_rate)) * sign
    tax_by_location = {
        key: _q(base * Decimal(str(doc.tax_rate or 0))) * sign
        for key, base in bases.items()
    }
    # Tax is rounded per saved document. Assign any penny rounding residual
    # to its largest taxable location, preserving the exact posted tax total.
    residual = tax - sum(tax_by_location.values(), ZERO)
    if residual and tax_by_location:
        largest = max(tax_by_location, key=lambda key: (bases[key], str(key)))
        tax_by_location[largest] += residual

    for key, amount in sales.items():
        class_id, fallback_name = key
        cls = classes.get(class_id) if class_id is not None else None
        name = cls.name if cls else fallback_name
        tax_location = locations_by_class.get(class_id) if class_id is not None else None
        row = rows.setdefault(
            (class_id, name),
            {
                "class_id": class_id,
                "location": name,
                "jurisdiction": tax_location.jurisdiction_code if tax_location else None,
                "state": tax_location.state if tax_location else None,
                "total_sales": ZERO,
                "taxable_sales": ZERO,
                "estimated_tax": ZERO,
                "document_ids": [],
                "flags": [],
            },
        )
        row["total_sales"] += amount
        row["taxable_sales"] += bases.get(key, ZERO) * sign
        row["estimated_tax"] += tax_by_location.get(key, ZERO)
        row["document_ids"].append(f"{kind}:{doc.id}")
        source_id = f"{kind}:{doc.id}"
        def flag(code: str, flagged_amount: Decimal) -> None:
            row["flags"].append(code)
            exceptions.append(
                {"source_id": source_id, "location": name, "flag": code, "amount": flagged_amount}
            )

        if class_id is None:
            flag("missing_location" if name == "Unassigned" else "unsupported_location", amount)
        elif tax_location is None:
            flag("unsupported_jurisdiction", amount)
        else:
            nexus_period = next(
                (
                    period
                    for period in nexus_by_location.get(tax_location.id, [])
                    if period.effective_from <= doc.date
                    and (period.effective_to is None or doc.date <= period.effective_to)
                ),
                None,
            )
            if nexus_period is None:
                flag("missing_nexus_history", amount)
            elif not nexus_period.nexus_registered:
                flag("no_nexus_registration", amount)
            elif not (nexus_period.source or "").strip():
                flag("missing_nexus_source", amount)

        if customer_exempt:
            certificates = exemptions_by_customer_location.get(
                (doc.customer_id, tax_location.id if tax_location else -1), []
            )
            covered = any(
                cert.status in {"approved", "revoked"}
                and cert.valid_from <= doc.date
                and (cert.valid_to is None or doc.date <= cert.valid_to)
                and (cert.revoked_on is None or doc.date < cert.revoked_on)
                for cert in certificates
            )
            if not covered:
                flag("missing_exemption_certificate", amount)

        taxable_base = bases.get(key, ZERO)
        if taxable_base > ZERO:
            location_rules = rules_by_location.get(tax_location.id, []) if tax_location else []
            applicable = [
                rule
                for rule in location_rules
                if rule.effective_from <= doc.date
                and (rule.effective_to is None or doc.date <= rule.effective_to)
            ]
            if not applicable:
                flag("missing_tax_rule", taxable_base)
            else:
                if any(not (rule.source or "").strip() for rule in applicable):
                    flag("missing_tax_rule_source", taxable_base)
                configured_rate = sum((Decimal(str(rule.rate)) for rule in applicable), ZERO)
                if configured_rate != Decimal(str(doc.tax_rate or 0)):
                    flag("recorded_rate_mismatch", taxable_base)


def report(db, start_date: date, end_date: date) -> dict:
    """Return sales, taxable sales and recorded tax by location for a period."""
    classes = {cls.id: cls for cls in db.query(TxnClass).all()}
    tax_locations = (
        db.query(SalesTaxLocation)
        .filter(SalesTaxLocation.is_active.is_(True))
        .all()
    )
    locations_by_class = {
        location.class_id: location
        for location in tax_locations
        if location.class_id is not None
    }
    rules_by_location: dict[int, list[SalesTaxRule]] = defaultdict(list)
    if tax_locations:
        for rule in (
            db.query(SalesTaxRule)
            .filter(SalesTaxRule.location_id.in_([loc.id for loc in tax_locations]))
            .all()
        ):
            rules_by_location[rule.location_id].append(rule)
    nexus_by_location: dict[int, list[SalesTaxNexusPeriod]] = defaultdict(list)
    if tax_locations:
        for period in (
            db.query(SalesTaxNexusPeriod)
            .filter(SalesTaxNexusPeriod.location_id.in_([loc.id for loc in tax_locations]))
            .order_by(SalesTaxNexusPeriod.location_id, SalesTaxNexusPeriod.effective_from)
            .all()
        ):
            nexus_by_location[period.location_id].append(period)
    exemptions_by_customer_location: dict[
        tuple[int, int], list[SalesTaxExemptionCertificate]
    ] = defaultdict(list)
    for certificate in (
        db.query(SalesTaxExemptionCertificate)
        .filter(
            SalesTaxExemptionCertificate.status.in_(["approved", "revoked"]),
            SalesTaxExemptionCertificate.valid_from <= end_date,
        )
        .all()
    ):
        if certificate.valid_to is None or certificate.valid_to >= start_date:
            exemptions_by_customer_location[
                (certificate.customer_id, certificate.location_id)
            ].append(certificate)
    rows: dict[tuple[int | None, str], dict] = {}
    exceptions: list[dict] = []
    invoices = (
        db.query(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.customer))
        .filter(
            Invoice.date >= start_date,
            Invoice.date <= end_date,
            Invoice.status != InvoiceStatus.VOID,
        )
        .all()
    )
    for invoice in invoices:
        _add_document(
            rows, exceptions, invoice, "invoice", classes, locations_by_class, rules_by_location,
            nexus_by_location, exemptions_by_customer_location,
        )

    memos = (
        db.query(CreditMemo)
        .options(selectinload(CreditMemo.lines), selectinload(CreditMemo.customer))
        .filter(
            CreditMemo.date >= start_date,
            CreditMemo.date <= end_date,
            CreditMemo.status != CreditMemoStatus.VOID,
            CreditMemo.is_write_off.isnot(True),
            CreditMemo.discount_payment_id.is_(None),
        )
        .all()
    )
    for memo in memos:
        _add_document(
            rows, exceptions, memo, "credit_memo", classes, locations_by_class, rules_by_location,
            nexus_by_location, exemptions_by_customer_location,
        )

    locations = []
    for key in sorted(rows, key=lambda item: (item[1].casefold(), item[0] or 0)):
        row = rows[key]
        locations.append(
            {
                **row,
                "jurisdiction": row["jurisdiction"],
                "state": row["state"],
                "total_sales": _q(row["total_sales"]),
                "taxable_sales": _q(row["taxable_sales"]),
                "estimated_tax": _q(row["estimated_tax"]),
                "document_ids": sorted(set(row["document_ids"])),
                "documents": len(set(row["document_ids"])),
                "flags": sorted(set(row["flags"])),
            }
        )
    totals = {
        name: _q(sum((row[name] for row in locations), ZERO))
        for name in ("total_sales", "taxable_sales", "estimated_tax")
    }
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "basis": "accrual",
        "locations": locations,
        "exceptions": [
            {**exception, "amount": _q(exception["amount"])}
            for exception in sorted(exceptions, key=lambda item: (item["source_id"], item["flag"], item["location"]))
        ],
        "totals": totals,
    }


def package_csv(data: dict, company: str) -> str:
    """Spreadsheet-safe location filing package with source document links."""
    out = io.StringIO()
    writer = _SafeWriter(out)
    writer.writerow(["Company", company])
    writer.writerow(["Report", "Sales Tax Filing Package by Location"])
    writer.writerow(["Period", f"{data['start_date']} to {data['end_date']} (accrual)"])
    writer.writerow([])
    writer.writerow(
        ["Jurisdiction", "State", "Location", "Sales", "Taxable sales", "Estimated sales tax", "Source documents", "Exceptions"]
    )
    for row in data["locations"]:
        writer.writerow(
            [
                row["jurisdiction"] or "Unsupported",
                row["state"] or "",
                row["location"],
                _q(row["total_sales"]),
                _q(row["taxable_sales"]),
                _q(row["estimated_tax"]),
                "; ".join(row["document_ids"]),
                "; ".join(row["flags"]),
            ]
        )
    writer.writerow(
        [
            "",
            "",
            "TOTAL",
            _q(data["totals"]["total_sales"]),
            _q(data["totals"]["taxable_sales"]),
            _q(data["totals"]["estimated_tax"]),
            "",
            "",
        ]
    )
    return out.getvalue()

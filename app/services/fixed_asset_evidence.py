"""Workpaper storage, explicit basis arithmetic, and nonposting component links.

Tax depreciation is entered from reviewed external calculations. There is no
rate table, eligibility determination, posting, or second accounting engine.
"""
import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, or_, and_
from sqlalchemy.exc import IntegrityError

from app.database import begin_write
from app.models.fixed_assets import FixedAsset, FixedAssetStatus
from app.models.fixed_asset_evidence import FixedAssetTaxRecord, FixedAssetComponentLink
from app.schemas.fixed_asset_evidence import units
from app.services.closing_date import check_closing_date


def conflict(message):
    raise HTTPException(409, message)


def decimal_text(value):
    return f'{Decimal(value):.2f}' if value is not None else None


def money(cents):
    return f'{Decimal(cents)/100:.2f}'


def snapshot(asset):
    return dict(id=asset.id, asset_number=asset.asset_number, asset_type_id=asset.asset_type_id,
                purchase_date=asset.purchase_date.isoformat(),
                placed_in_service_date=asset.placed_in_service_date.isoformat(),
                purchase_price=decimal_text(asset.purchase_price),
                status=asset.status.value,
                disposal_date=asset.disposal_date.isoformat() if asset.disposal_date else None,
                disposal_proceeds=decimal_text(asset.disposal_proceeds))


def source_token(source):
    return hashlib.sha256(json.dumps(source, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()


def require_source(asset, expected):
    if source_token(snapshot(asset)) != expected:
        conflict("The asset details changed. Refresh and review the current book record.")


def get_asset(db, asset_id, *, lock=False):
    if lock:
        begin_write(db)
    asset = db.get(FixedAsset, asset_id, with_for_update=lock)
    if asset is None:
        raise HTTPException(404, 'Fixed asset not found.')
    return asset


def lock_assets(db, *asset_ids):
    # Every write involving two assets locks their rows in the same order.
    begin_write(db)
    return {aid: get_asset(db, aid, lock=True) for aid in sorted(set(asset_ids))}


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        conflict('Evidence changed or conflicts with an existing record. Refresh and review.')


def closing_basis(record):
    return record.opening_cents + record.increase_cents - record.decrease_cents - record.depreciation_cents


def tax_payload(record, current_snapshot):
    source = record.asset_snapshot
    return dict(record_id=record.record_id, series_id=record.series_id, revision=record.revision,
                asset_id=record.asset_id, year=record.year, jurisdiction=record.jurisdiction, withdrawn=record.withdrawn,
                classification=record.classification, classification_reason=record.classification_reason,
                business_use_percent=money(record.business_use_units), opening_basis=money(record.opening_cents),
                basis_increases=money(record.increase_cents), basis_decreases=money(record.decrease_cents),
                basis_before_depreciation=money(closing_basis(record)+record.depreciation_cents),
                depreciation=money(record.depreciation_cents), remaining_basis=money(closing_basis(record)),
                basis_timing='before_disposal' if source.get('disposal_date', '') and int(source['disposal_date'][:4]) == record.year else 'year_end',
                source_reference=record.source_reference, adjustment_explanation=record.adjustment_explanation,
                correction_reason=record.correction_reason, asset_snapshot=source,
                asset_source_status='current' if source == current_snapshot else 'changed',
                created_at=record.created_at.isoformat())


def revisions(db, asset_id, year, jurisdiction):
    return db.query(FixedAssetTaxRecord).filter_by(asset_id=asset_id, year=year, jurisdiction=jurisdiction).order_by(FixedAssetTaxRecord.revision.desc())


def record_tax(db, asset_id, year, jurisdiction, body):
    asset = get_asset(db, asset_id, lock=True)
    require_source(asset, body.expected_asset_source)
    if year < asset.purchase_date.year or (asset.disposal_date and year > asset.disposal_date.year):
        conflict('Tax evidence year must fall within the recorded ownership years.')
    if units(body.depreciation) and year < asset.placed_in_service_date.year:
        conflict('Depreciation cannot precede the recorded placed-in-service year. Review the source dates.')
    latest = revisions(db, asset_id, year, jurisdiction).first()
    actual_revision = latest.revision if latest else 0
    if body.expected_revision != actual_revision:
        conflict('Tax record changed. Refresh and review its current revision.')
    # A complete calendar-year record may affect an already-closed part of
    # the year. Reuse the standard closing-date policy, not a new exception.
    check_closing_date(db, date(year, 1, 1), document='Annual fixed asset tax evidence')
    new = FixedAssetTaxRecord(asset_id=asset_id, year=year, jurisdiction=jurisdiction,
        series_id=latest.series_id if latest else str(uuid4()), record_id=str(uuid4()),
        revision=actual_revision+1, withdrawn=False, classification=body.classification,
        classification_reason=body.classification_reason, business_use_units=units(body.business_use_percent),
        opening_cents=units(body.opening_basis), increase_cents=units(body.basis_increases),
        decrease_cents=units(body.basis_decreases), depreciation_cents=units(body.depreciation),
        source_reference=body.source_reference, adjustment_explanation=body.adjustment_explanation,
        correction_reason=body.correction_reason, asset_snapshot=snapshot(asset))
    # Serialize under the owning asset lock; the uniqueness constraint is an
    # additional database backstop. Prior revisions are never updated.
    db.add(new)
    commit(db)
    db.refresh(new)
    return tax_payload(new, new.asset_snapshot)


def withdraw_tax(db, asset_id, year, jurisdiction, body):
    asset = get_asset(db, asset_id, lock=True)
    require_source(asset, body.expected_asset_source)
    latest = revisions(db, asset_id, year, jurisdiction).first()
    if latest is None:
        raise HTTPException(404, 'Tax evidence not found.')
    if latest.withdrawn or body.expected_revision != latest.revision:
        conflict('Tax record changed or was already withdrawn. Refresh and review.')
    # Correcting an erroneous year/jurisdiction must also be possible after
    # book dates change; do not make the ownership-year gate prevent removal.
    check_closing_date(db, date(year, 1, 1), document='Annual fixed asset tax evidence')
    preserved = {name: getattr(latest, name) for name in (
        'asset_id', 'year', 'jurisdiction', 'series_id', 'classification', 'classification_reason',
        'business_use_units', 'opening_cents', 'increase_cents', 'decrease_cents', 'depreciation_cents',
        'source_reference', 'adjustment_explanation', 'asset_snapshot')}
    new = FixedAssetTaxRecord(**preserved, record_id=str(uuid4()), revision=latest.revision+1,
                              withdrawn=True, correction_reason=body.reason)
    db.add(new); commit(db); db.refresh(new)
    return tax_payload(new, snapshot(asset))


def latest_records(db, asset_id):
    r = FixedAssetTaxRecord
    latest = (db.query(r.year.label('year'), r.jurisdiction.label('jurisdiction'),
                      func.max(r.revision).label('revision')).filter(r.asset_id==asset_id)
              .group_by(r.year,r.jurisdiction).subquery())
    return (db.query(r).join(latest, and_(r.year==latest.c.year, r.jurisdiction==latest.c.jurisdiction,
                                          r.revision==latest.c.revision)).filter(r.asset_id==asset_id)
            .order_by(r.jurisdiction,r.year).all())


def component_payload(db, link):
    parent, child = get_asset(db, link.parent_asset_id), get_asset(db, link.component_asset_id)
    parent_now, child_now = snapshot(parent), snapshot(child)
    return dict(id=link.id, record_id=link.record_id, parent={**parent_now, 'name':parent.name},
                component={**child_now, 'name':child.name}, active=link.active_component_id is not None,
                source_status='current' if (link.parent_snapshot==parent_now and link.component_snapshot==child_now) else 'changed',
                parent_snapshot=link.parent_snapshot, component_snapshot=link.component_snapshot,
                note=link.note, created_at=link.created_at.isoformat(),
                retired_at=link.retired_at.isoformat() if link.retired_at else None,
                retirement_reason=link.retirement_reason, book_cost_added=False)


def report(db, asset):
    current = snapshot(asset)
    all_records = latest_records(db, asset.id)
    records = [r for r in all_records if not r.withdrawn]
    first_year = {}
    for row in records:
        first_year.setdefault(row.jurisdiction, row.year)
    by_key = {(row.jurisdiction,row.year):row for row in records}
    payloads = []
    for row in records:
        payload = tax_payload(row,current)
        prior = by_key.get((row.jurisdiction,row.year-1))
        if prior:
            payload['continuity'] = 'matches' if closing_basis(prior)==row.opening_cents else 'mismatch'
            payload['prior_remaining_basis'] = money(closing_basis(prior))
        else:
            payload['continuity'] = 'gap' if first_year[row.jurisdiction] < row.year else 'no_prior_record'
            payload['prior_remaining_basis'] = None
        payloads.append(payload)
    links = (db.query(FixedAssetComponentLink).filter(or_(FixedAssetComponentLink.parent_asset_id==asset.id,
              FixedAssetComponentLink.component_asset_id==asset.id)).order_by(FixedAssetComponentLink.id).all())
    active, retired, parent, retired_parent = [], [], None, []
    for link in links:
        payload = component_payload(db,link)
        if link.parent_asset_id==asset.id:
            (active if payload['active'] else retired).append(payload)
        elif payload['active']:
            parent = payload
        else:
            retired_parent.append(payload)
    return dict(format='aera.fixed-asset-evidence.v1', book={**current, 'name':asset.name,
                'salvage_value':decimal_text(asset.salvage_value),
                'accumulated_depreciation':decimal_text(asset.accumulated_depreciation),
                'book_value':decimal_text(asset.purchase_price-asset.accumulated_depreciation)},
                book_source_token=source_token(current), tax_records=payloads,
                withdrawn_records=[tax_payload(row,current) for row in all_records if row.withdrawn],
                components=active, retired_components=retired,
                parent_component=parent, retired_parent_components=retired_parent,
                tax_calculated=False, ledger_posted=False)


def link_component(db, parent_id, body):
    child_id = body.component_asset_id
    if parent_id==child_id:
        conflict('An asset cannot be its own improvement.')
    assets = lock_assets(db,parent_id,child_id)
    parent, child = assets[parent_id], assets[child_id]
    if parent.status!=FixedAssetStatus.REGISTERED or child.status!=FixedAssetStatus.REGISTERED:
        conflict('Both assets must be registered and undisposed when linking.')
    if child.purchase_date<parent.purchase_date:
        conflict('A component cannot be purchased before its parent asset.')
    # Keep a single-level group, not a recursive hierarchy or a second
    # depreciation engine. Existing asset totals already include the child.
    links = FixedAssetComponentLink
    active = db.query(links).filter(links.active_component_id.is_not(None))
    if active.filter(links.active_component_id==child_id).first():
        conflict('The component already has an active parent.')
    if active.filter(or_(links.active_component_id==parent_id, links.parent_asset_id==child_id)).first():
        conflict('Nested improvement groups are not supported.')
    check_closing_date(db,child.purchase_date,document='Fixed asset component link')
    link = links(record_id=str(uuid4()),parent_asset_id=parent_id,component_asset_id=child_id,
                 active_component_id=child_id,note=body.note,parent_snapshot=snapshot(parent),component_snapshot=snapshot(child))
    db.add(link);commit(db);db.refresh(link)
    return component_payload(db,link)


def retire_component(db, parent_id, link_id, body):
    begin_write(db)
    link = db.query(FixedAssetComponentLink).filter_by(id=link_id,parent_asset_id=parent_id).first()
    if link is None:
        raise HTTPException(404,'Component link not found.')
    assets = lock_assets(db,parent_id,link.component_asset_id)
    # Re-read after owning rows are locked on PostgreSQL.
    db.refresh(link,with_for_update=True)
    if link.active_component_id is None:
        if body.reason==link.retirement_reason:
            return component_payload(db,link)
        conflict('This component link is already retired.')
    original_date=date.fromisoformat(link.component_snapshot['purchase_date'])
    check_closing_date(db,min(original_date,assets[link.component_asset_id].purchase_date),document='Fixed asset component link')
    link.active_component_id=None
    link.retirement_reason=body.reason
    link.retired_at=datetime.now(timezone.utc)
    commit(db);db.refresh(link)
    return component_payload(db,link)

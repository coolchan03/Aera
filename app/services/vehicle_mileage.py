"""Mileage evidence and existing GL split references, never a second ledger."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.accounts import Account, AccountType
from app.models.transactions import BASIS_BOTH, Transaction, TransactionLine
from app.models.vehicle_mileage import (TRIP_CATEGORIES, EXPENSE_CATEGORIES,
    Vehicle, VehicleTrip, VehicleAnnualOdometer, VehicleExpenseLink)
from app.schemas.vehicle_mileage import units
from app.services.voids import voided_transaction_ids, TRANSACTION_KEYED_VOIDS

# Initial expense scope: direct, same-basis expense splits only. Bills,
# settlements, depreciation, cost of goods and asset basis need their own
# evidence policies rather than a guess that every GL amount is deductible.
DIRECT_SOURCES = ('manual', 'expense', 'cc_charge', 'bank_entry')


def conflict(message):
    raise HTTPException(409, message)


def get_vehicle(db, vehicle_id, *, write=False, active=False):
    q = db.query(Vehicle).filter_by(id=vehicle_id)
    if write:
        # The common SQLite BEGIN IMMEDIATE hook and PostgreSQL row lock
        # serialize all evidence writes for this vehicle before checks.
        q = q.with_for_update()
    v = q.first()
    if v is None:
        raise HTTPException(404, 'Vehicle not found.')
    if active and not v.active:
        conflict('This vehicle is archived. Reactivate it before adding or editing evidence.')
    return v


def check_revision(row, revision):
    if row.revision != revision:
        conflict('The record changed. Refresh and review the current revision.')
    if revision >= 2147483647:
        conflict('The record revision limit has been reached.')


def miles(value):
    return f'{Decimal(value)/100:.2f}'


def percentage(numerator, denominator):
    if not denominator:
        return None
    return str((Decimal(numerator)*100/Decimal(denominator)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP))


def vehicle_payload(v):
    return dict(id=v.id,record_id=v.record_id,name=v.name,description=v.description,
                active=v.active,revision=v.revision)


def trip_values(body):
    return dict(trip_date=body.trip_date,start_units=units(body.start_miles),
                end_units=units(body.end_miles),category=body.category,purpose=body.purpose,
                origin=body.origin,destination=body.destination)


def trip_payload(t):
    return dict(id=t.id,record_id=t.record_id,vehicle_id=t.vehicle_id,
                trip_date=t.trip_date.isoformat(),start_miles=miles(t.start_units),
                end_miles=miles(t.end_units),distance_miles=miles(t.end_units-t.start_units),
                category=t.category,purpose=t.purpose,origin=t.origin,destination=t.destination,
                revision=t.revision,voided=t.voided,void_reason=t.void_reason)


def reading_payload(r):
    if r is None:
        return None
    return dict(year=r.year,opening_miles=miles(r.opening_units),closing_miles=miles(r.closing_units),revision=r.revision)


def check_trip(db, vehicle_id, values, exclude_id=None):
    start,end,day = values['start_units'],values['end_units'],values['trip_date']
    q = db.query(VehicleTrip.id).filter(VehicleTrip.vehicle_id==vehicle_id,VehicleTrip.voided.is_(False))
    if exclude_id is not None:
        q=q.filter(VehicleTrip.id!=exclude_id)
    # Same day: any overlapping open interval. Other days: odometer must
    # increase in calendar order. Touching endpoints and gaps are allowed.
    q=q.filter(or_(
        (VehicleTrip.trip_date==day)&(VehicleTrip.start_units<end)&(VehicleTrip.end_units>start),
        (VehicleTrip.trip_date<day)&(VehicleTrip.end_units>start),
        (VehicleTrip.trip_date>day)&(VehicleTrip.start_units<end)))
    if q.first() is not None:
        conflict('Trip overlaps another active trip or contradicts its odometer/date order.')
    for r in db.query(VehicleAnnualOdometer).filter_by(vehicle_id=vehicle_id):
        if ((r.year==day.year and (start<r.opening_units or end>r.closing_units))
            or (r.year<day.year and start<r.closing_units)
            or (r.year>day.year and end>r.opening_units)):
            conflict('Trip conflicts with a recorded annual odometer boundary.')


def check_readings(db, vehicle_id, year, opening, closing):
    for r in db.query(VehicleAnnualOdometer).filter(VehicleAnnualOdometer.vehicle_id==vehicle_id,VehicleAnnualOdometer.year!=year):
        if (r.year<year and r.closing_units>opening) or (r.year>year and r.opening_units<closing):
            conflict('Annual odometer readings contradict another year.')
        if (r.year==year-1 and r.closing_units!=opening) or (r.year==year+1 and r.opening_units!=closing):
            conflict('Adjacent calendar years must share the same odometer boundary.')
    first,last=date(year,1,1),date(year,12,31)
    clash=db.query(VehicleTrip.id).filter(VehicleTrip.vehicle_id==vehicle_id,VehicleTrip.voided.is_(False)).filter(or_(
        (VehicleTrip.trip_date.between(first,last))&or_(VehicleTrip.start_units<opening,VehicleTrip.end_units>closing),
        (VehicleTrip.trip_date<first)&(VehicleTrip.end_units>opening),
        (VehicleTrip.trip_date>last)&(VehicleTrip.start_units<closing))).first()
    if clash is not None:
        conflict('Annual odometer readings contradict an active trip.')


def _source_query(db):
    return (db.query(TransactionLine,Transaction,Account)
            .join(Transaction,Transaction.id==TransactionLine.transaction_id)
            .join(Account,Account.id==TransactionLine.account_id)
            .execution_options(ledger_basis='all'))


def source_row(db, line_id, *, lock=False):
    q=_source_query(db).filter(TransactionLine.id==line_id)
    if lock:
        q=q.with_for_update(of=(TransactionLine,Transaction,Account))
    return q.first()


def eligible(row):
    if row is None:
        return False
    line,txn,acct=row
    return (line.basis==BASIS_BOTH and acct.account_type==AccountType.EXPENSE
            and txn.source_type in DIRECT_SOURCES and txn.replaced_by_id is None
            and line.debit != line.credit)


def source_hash(row):
    line,txn,acct=row
    # Stored identity + financial values + descriptive evidence. Do not hash
    # account names, balances or reconciliation flags: rename/reconciliation
    # do not change the expense. An edit/reuse must be re-reviewed instead.
    values=[line.id,txn.id,txn.date.isoformat(),txn.created_at.isoformat() if txn.created_at else None,
            txn.source_type,txn.source_id,txn.source_ref,txn.reference,txn.description,
            txn.replaces_id,txn.replaced_by_id,acct.id,acct.account_type.value,
            line.basis,f'{line.debit:.2f}',f'{line.credit:.2f}',line.description]
    return hashlib.sha256(json.dumps(values,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()


def candidate_payload(row):
    line,txn,acct=row
    return dict(source_line_id=line.id,source_transaction_id=txn.id,source_date=txn.date.isoformat(),
                account_id=acct.id,account_name=acct.name,description=line.description or txn.description or '',
                source_type=txn.source_type,amount=f'{line.debit-line.credit:.2f}',source_hash=source_hash(row))


def expense_candidates(db,year,offset,limit,line_id=None):
    # Direct sources use the transaction-keyed reversal convention. Skip
    # already assigned or voided rows before paging, not after.
    from sqlalchemy.orm import aliased
    reversal=aliased(Transaction)
    reversed_ids=db.query(reversal.source_id).filter(reversal.source_type.in_(TRANSACTION_KEYED_VOIDS),reversal.source_id.isnot(None))
    claimed=db.query(VehicleExpenseLink.claimed_line_id).filter(VehicleExpenseLink.claimed_line_id.isnot(None))
    q=_source_query(db).filter(Transaction.date.between(date(year,1,1),date(year,12,31)),
        TransactionLine.basis==BASIS_BOTH,Account.account_type==AccountType.EXPENSE,
        Transaction.source_type.in_(DIRECT_SOURCES),Transaction.replaced_by_id.is_(None),
        TransactionLine.debit!=TransactionLine.credit,
        ~Transaction.id.in_(reversed_ids),~TransactionLine.id.in_(claimed))
    if line_id is not None:
        q=q.filter(TransactionLine.id==line_id)
    rows=q.order_by(Transaction.date.desc(),TransactionLine.id.desc()).offset(offset).limit(limit).all()
    return [candidate_payload(row) for row in rows]


def expense_status(db, link, row=None, voided=None):
    if row is None:
        row=source_row(db,link.source_line_id)
    if row is None or row[1].id!=link.source_transaction_id:
        return 'missing'
    if voided is None:
        voided=voided_transaction_ids(db,[link.source_transaction_id])
    if row[1].id in voided:
        return 'voided'
    if row[1].replaced_by_id is not None:
        return 'replaced'
    if not eligible(row) or source_hash(row)!=link.source_hash or row[0].debit-row[0].credit!=link.source_amount:
        return 'changed'
    return 'current'


def expense_payload(link,status):
    return dict(id=link.id,record_id=link.record_id,vehicle_id=link.vehicle_id,source_line_id=link.source_line_id,
        source_transaction_id=link.source_transaction_id,source_date=link.source_date.isoformat(),
        source_hash=link.source_hash,amount=f'{link.source_amount:.2f}',category=link.category,status=status,
        revoked_at=link.revoked_at.isoformat() if link.revoked_at else None)


def annual_report(db:Session,v,year):
    first,last=date(year,1,1),date(year,12,31)
    r=db.query(VehicleAnnualOdometer).filter_by(vehicle_id=v.id,year=year).first()
    trips=db.query(VehicleTrip).filter(VehicleTrip.vehicle_id==v.id,VehicleTrip.trip_date.between(first,last)).order_by(VehicleTrip.trip_date,VehicleTrip.start_units,VehicleTrip.id).all()
    totals={k:0 for k in TRIP_CATEGORIES}
    for t in trips:
        if not t.voided:
            totals[t.category]+=t.end_units-t.start_units
    logged=sum(totals.values()); annual=r.closing_units-r.opening_units if r else None
    gap=annual-logged if r else None
    # Re-check geometry on reads, too. Raw SQL imports or inconsistent
    # historical records cannot be called complete just because totals tie.
    active=[t for t in trips if not t.voided]
    valid=all(a.end_units<=b.start_units for a,b in zip(active,active[1:]))
    if r:
        valid=valid and all(r.opening_units<=t.start_units<t.end_units<=r.closing_units for t in active)
    coverage=('invalid' if not valid else 'unconfirmed' if r is None else 'complete' if gap==0 else 'partial')
    if gap is not None and gap<0:
        coverage='invalid'
    links=db.query(VehicleExpenseLink).filter(VehicleExpenseLink.vehicle_id==v.id,VehicleExpenseLink.source_date.between(first,last)).order_by(VehicleExpenseLink.source_date,VehicleExpenseLink.id).all()
    revoked=[expense_payload(link,'unlinked') for link in links if link.claimed_line_id is None]
    links=[link for link in links if link.claimed_line_id is not None]
    # Batch source retrieval, without relying on the current accrual-default
    # loader criteria. Use the same void service as the register.
    rows={}; voided=set()
    for offset in range(0,len(links),500):
        batch=links[offset:offset+500]
        rows.update({row[0].id:row for row in _source_query(db).filter(TransactionLine.id.in_([l.source_line_id for l in batch])).all()})
        voided.update(voided_transaction_ids(db,[l.source_transaction_id for l in batch]))
    expenses=[]; expense_totals={k:Decimal('0') for k in EXPENSE_CATEGORIES}
    for link in links:
        row=rows.get(link.source_line_id)
        status=expense_status(db,link,row,voided) if row is not None else 'missing'
        expenses.append(expense_payload(link,status))
        if status=='current':
            expense_totals[link.category]+=link.source_amount
    return dict(schema_version='aera-vehicle-evidence-1',vehicle=vehicle_payload(v),year=year,
        unit='mile',readings=reading_payload(r),coverage=coverage,logged_miles=miles(logged),
        annual_miles=miles(annual) if annual is not None else None,
        unclassified_miles=miles(gap) if gap is not None and coverage!='invalid' else None,
        miles_by_category={k:miles(n) for k,n in totals.items()},
        recorded_business_percent=percentage(totals['business'],logged) if valid else None,
        business_use_percent=percentage(totals['business'],annual) if coverage=='complete' else None,
        linked_expense_total=f'{sum(expense_totals.values(),Decimal(0)):.2f}',
        linked_expenses_by_category={k:f'{n:.2f}' for k,n in expense_totals.items()},
        expense_scope='reviewed direct both-basis expense splits only; not total vehicle cost',
        stale_expense_count=sum(e['status']!='current' for e in expenses),
        trips=[trip_payload(t) for t in trips],expenses=expenses,revoked_expenses=revoked,
        tax_deduction=dict(method='unselected',amount=None,ready=False,
            reason='Evidence only. Select and validate one applicable tax method in Taxora; never add a standard mileage deduction to the same actual costs.'))

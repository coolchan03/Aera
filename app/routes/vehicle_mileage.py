"""Company-scoped nonposting vehicle evidence. Main's normal role gate applies."""
from datetime import date, datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import begin_write,get_db
from app.models.vehicle_mileage import Vehicle,VehicleTrip,VehicleAnnualOdometer,VehicleExpenseLink
from app.schemas.vehicle_mileage import (VehicleCreate,VehicleUpdate,TripCreate,TripUpdate,TripVoid,ReadingUpdate,ExpenseCreate,units)
from app.services import vehicle_mileage as service
from app.services.closing_date import check_closing_date
from app.services.voids import voided_transaction_ids

router=APIRouter(prefix='/api/vehicle-mileage',tags=['vehicle_mileage'])
Year=Annotated[int,Path(ge=1900,le=2199)]
Id=Annotated[int,Path(gt=0,le=2147483647)]


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        service.conflict('This evidence conflicts with an existing record. Refresh and review.')


@router.get('/vehicles')
def vehicles(db:Session=Depends(get_db)):
    return [service.vehicle_payload(v) for v in db.query(Vehicle).order_by(Vehicle.active.desc(),Vehicle.name,Vehicle.id)]


@router.post('/vehicles',status_code=201)
def create_vehicle(body:VehicleCreate,db:Session=Depends(get_db)):
    begin_write(db)
    values=dict(name=body.name,description=body.description)
    existing=db.query(Vehicle).filter_by(record_id=str(body.record_id)).first()
    if existing:
        if existing.active and all(getattr(existing,k)==val for k,val in values.items()):
            return service.vehicle_payload(existing)
        service.conflict('Vehicle record ID already exists with different or archived evidence.')
    v=Vehicle(record_id=str(body.record_id),**values)
    db.add(v);commit(db);db.refresh(v)
    return service.vehicle_payload(v)


@router.put('/vehicles/{vehicle_id}')
def update_vehicle(vehicle_id:Id,body:VehicleUpdate,db:Session=Depends(get_db)):
    v=service.get_vehicle(db,vehicle_id,write=True)
    service.check_revision(v,body.revision)
    v.name=body.name;v.description=body.description;v.active=body.active;v.revision+=1
    commit(db);db.refresh(v)
    return service.vehicle_payload(v)


@router.get('/vehicles/{vehicle_id}/annual/{year}')
def annual(vehicle_id:Id,year:Year,db:Session=Depends(get_db)):
    return service.annual_report(db,service.get_vehicle(db,vehicle_id),year)


@router.post('/vehicles/{vehicle_id}/trips',status_code=201)
def create_trip(vehicle_id:Id,body:TripCreate,db:Session=Depends(get_db)):
    service.get_vehicle(db,vehicle_id,write=True,active=True)
    values=service.trip_values(body)
    existing=db.query(VehicleTrip).filter_by(record_id=str(body.record_id)).first()
    if existing:
        if existing.vehicle_id==vehicle_id and not existing.voided and all(getattr(existing,k)==val for k,val in values.items()):
            return service.trip_payload(existing)
        service.conflict('Trip record ID already exists with different or voided evidence.')
    check_closing_date(db,body.trip_date,document='Mileage trip')
    service.check_trip(db,vehicle_id,values)
    t=VehicleTrip(record_id=str(body.record_id),vehicle_id=vehicle_id,**values)
    db.add(t);commit(db);db.refresh(t)
    return service.trip_payload(t)


def owned_trip(db,vehicle_id,trip_id):
    t=db.query(VehicleTrip).filter_by(vehicle_id=vehicle_id,id=trip_id).first()
    if t is None:
        raise HTTPException(404,'Trip not found.')
    if t.voided:
        service.conflict('This trip has been voided; enter a new trip if necessary.')
    return t


@router.put('/vehicles/{vehicle_id}/trips/{trip_id}')
def update_trip(vehicle_id:Id,trip_id:Id,body:TripUpdate,db:Session=Depends(get_db)):
    service.get_vehicle(db,vehicle_id,write=True,active=True)
    t=owned_trip(db,vehicle_id,trip_id);service.check_revision(t,body.revision)
    check_closing_date(db,t.trip_date,document='Original mileage trip')
    if t.trip_date!=body.trip_date:
        check_closing_date(db,body.trip_date,document='Revised mileage trip')
    values=service.trip_values(body);service.check_trip(db,vehicle_id,values,exclude_id=t.id)
    for name,value in values.items():setattr(t,name,value)
    t.revision+=1;commit(db);db.refresh(t)
    return service.trip_payload(t)


@router.post('/vehicles/{vehicle_id}/trips/{trip_id}/void')
def void_trip(vehicle_id:Id,trip_id:Id,body:TripVoid,db:Session=Depends(get_db)):
    service.get_vehicle(db,vehicle_id,write=True,active=True)
    t=owned_trip(db,vehicle_id,trip_id);service.check_revision(t,body.revision)
    check_closing_date(db,t.trip_date,document='Mileage trip')
    t.voided=True;t.void_reason=body.reason;t.revision+=1
    commit(db);db.refresh(t)
    return service.trip_payload(t)


@router.put('/vehicles/{vehicle_id}/readings/{year}')
def save_readings(vehicle_id:Id,year:Year,body:ReadingUpdate,db:Session=Depends(get_db)):
    service.get_vehicle(db,vehicle_id,write=True,active=True)
    r=db.query(VehicleAnnualOdometer).filter_by(vehicle_id=vehicle_id,year=year).first()
    if r is None:
        if body.revision!=0:service.conflict('Annual readings do not exist at that revision.')
    else:service.check_revision(r,body.revision)
    # Annual evidence covers the entire calendar year, so a closed portion
    # requires the same deliberate override as other historical evidence.
    check_closing_date(db,date(year,1,1),document='Annual vehicle readings')
    opening,closing=units(body.opening_miles),units(body.closing_miles)
    service.check_readings(db,vehicle_id,year,opening,closing)
    if r is None:
        r=VehicleAnnualOdometer(vehicle_id=vehicle_id,year=year,opening_units=opening,closing_units=closing);db.add(r)
    else:
        r.opening_units=opening;r.closing_units=closing;r.revision+=1
    commit(db);db.refresh(r)
    return service.reading_payload(r)


@router.get('/expense-candidates')
def expense_candidates(year:Annotated[int,Query(ge=1900,le=2199)],
    offset:Annotated[int,Query(ge=0,le=1000000)]=0,limit:Annotated[int,Query(ge=1,le=200)]=100,
    line_id:Annotated[int|None,Query(gt=0,le=2147483647)]=None,db:Session=Depends(get_db)):
    return service.expense_candidates(db,year,offset,limit,line_id)


@router.post('/vehicles/{vehicle_id}/expenses',status_code=201)
def link_expense(vehicle_id:Id,body:ExpenseCreate,db:Session=Depends(get_db)):
    service.get_vehicle(db,vehicle_id,write=True,active=True)
    row=service.source_row(db,body.source_line_id,lock=True)
    if not service.eligible(row) or row[1].id in voided_transaction_ids(db,[row[1].id]):
        service.conflict('This split is not an eligible live direct expense.')
    if service.source_hash(row)!=body.source_hash:
        service.conflict('The accounting split changed; refresh and review it again.')
    existing=db.query(VehicleExpenseLink).filter_by(record_id=str(body.record_id)).first()
    if existing is not None:
        if (existing.vehicle_id==vehicle_id and existing.claimed_line_id==body.source_line_id
            and existing.source_hash==body.source_hash and existing.category==body.category
            and service.expense_status(db,existing,row)=='current'):
            return service.expense_payload(existing,'current')
        service.conflict('Expense link ID already exists with different or retired evidence.')
    if db.query(VehicleExpenseLink.id).filter_by(claimed_line_id=body.source_line_id).first() is not None:
        service.conflict('This accounting split is already linked. Review or unlink the existing evidence first.')
    line,txn,_=row
    check_closing_date(db,txn.date,document='Vehicle expense link')
    link=VehicleExpenseLink(record_id=str(body.record_id),vehicle_id=vehicle_id,source_line_id=line.id,claimed_line_id=line.id,source_transaction_id=txn.id,
        source_date=txn.date,source_hash=body.source_hash,source_amount=line.debit-line.credit,category=body.category)
    db.add(link);commit(db);db.refresh(link)
    return service.expense_payload(link,'current')


@router.delete('/vehicles/{vehicle_id}/expenses/{link_id}')
def unlink_expense(vehicle_id:Id,link_id:Id,db:Session=Depends(get_db)):
    service.get_vehicle(db,vehicle_id,write=True,active=True)
    link=db.query(VehicleExpenseLink).filter_by(vehicle_id=vehicle_id,id=link_id).first()
    if link is None:raise HTTPException(404,'Vehicle expense link not found.')
    if link.claimed_line_id is None:
        return {'unlinked':True}
    check_closing_date(db,link.source_date,document='Vehicle expense link')
    # Retire only the claim. Preserve the old link ID and snapshot forever
    # through ordinary workflows, and let the normal audit hook record it.
    link.claimed_line_id=None
    link.revoked_at=datetime.now(timezone.utc)
    commit(db)
    return {'unlinked':True}

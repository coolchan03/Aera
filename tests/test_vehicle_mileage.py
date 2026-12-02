"""Vehicle evidence and posted-expense links; no application-generated tax claim.

Uses the normal authenticated application fixture. A standalone route harness
can run these same cases when optional application dependencies are absent.
"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.models.accounts import Account, AccountType
from app.models.transactions import Transaction, TransactionLine
from app.services.accounting import create_journal_entry

BASE = '/api/vehicle-mileage'


def uid():
    return str(uuid4())


def response(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def vehicle(client, name='Service van'):
    return response(client.post(BASE + '/vehicles', json={'record_id': uid(), 'name': name}), 201)


def trip(client, v, start='1000.00', end='1020.00', day='2026-01-05', category='business', **changes):
    body = dict(record_id=uid(), trip_date=day, start_miles=start, end_miles=end,
                category=category, purpose='Client visit' if category == 'business' else '')
    body.update(changes)
    return client.post(f'{BASE}/vehicles/{v["id"]}/trips', json=body)


def annual(client, v, year=2026):
    return response(client.get(f'{BASE}/vehicles/{v["id"]}/annual/{year}'))


def readings(client, v, opening='1000', closing='1100', year=2026, revision=0):
    return client.put(f'{BASE}/vehicles/{v["id"]}/readings/{year}', json={
        'opening_miles': opening, 'closing_miles': closing, 'revision': revision})


def snapshot(db):
    db.expire_all()
    return (db.query(Transaction).count(),
            db.query(TransactionLine).execution_options(ledger_basis='all').count(),
            [(a.id, a.balance) for a in db.query(Account).order_by(Account.id)])


def test_complete_annual_coverage_and_no_posting(client, db_session):
    before = snapshot(db_session)
    v = vehicle(client)
    response(readings(client, v))
    response(trip(client, v, '1000', '1040', day='2026-01-05'), 201)
    response(trip(client, v, '1040', '1070', day='2026-01-06', category='personal'), 201)
    response(trip(client, v, '1070', '1090', day='2026-01-07', category='commuting'), 201)
    response(trip(client, v, '1090', '1100', day='2026-12-31', category='other'), 201)
    out = annual(client, v)
    assert out['coverage'] == 'complete'
    assert out['logged_miles'] == '100.00'
    assert out['annual_miles'] == '100.00'
    assert out['unclassified_miles'] == '0.00'
    assert out['miles_by_category'] == dict(business='40.00', personal='30.00', commuting='20.00', other='10.00')
    assert out['business_use_percent'] == '40.00'
    assert out['tax_deduction']['amount'] is None
    assert out['tax_deduction']['method'] == 'unselected'
    assert snapshot(db_session) == before


def test_missing_readings_and_incomplete_coverage(client):
    v = vehicle(client)
    response(trip(client, v), 201)
    out = annual(client, v)
    assert out['coverage'] == 'unconfirmed' and out['business_use_percent'] is None
    assert out['recorded_business_percent'] == '100.00'
    response(readings(client, v))
    out = annual(client, v)
    assert out['coverage'] == 'partial' and out['unclassified_miles'] == '80.00'
    assert out['business_use_percent'] is None


@pytest.mark.parametrize('start,end', [('1000.001','1001'),('1e3','1001'),('NaN','1001'),
    ('-1','2'),('1001','1001'),('1002','1001'),('0','10000000'),(1000.0,'1001'),(True,'1001')])
def test_reject_invalid_odometer(client, start, end):
    v = vehicle(client)
    assert trip(client, v, start, end).status_code == 422
    assert annual(client, v)['trips'] == []


def test_overlap_date_order_duplicate_and_other_vehicle(client):
    v = vehicle(client)
    first = response(trip(client, v, '1000','1020', day='2026-02-03'), 201)
    assert trip(client, v, '1019','1030', day='2026-02-03').status_code == 409
    assert trip(client, v, '1020','1030', day='2026-02-02').status_code == 409
    response(trip(client, v, '1020','1030', day='2026-02-03'), 201)
    assert trip(client, v, '1000','1020', day='2026-02-03').status_code == 409
    other = vehicle(client, 'Second vehicle')
    response(trip(client, other, '1000','1020', day='2026-02-03'), 201)
    assert annual(client, v)['logged_miles'] == '30.00'
    assert annual(client, other)['logged_miles'] == '20.00'
    assert first['revision'] == 1


def test_revision_edit_void_and_reuse(client):
    v = vehicle(client)
    record = uid()
    t = response(trip(client, v, record_id=record), 201)
    retry = response(trip(client, v, record_id=record), 201)
    assert retry['id'] == t['id']
    assert trip(client, v, end='1021', record_id=record).status_code == 409
    url = f'{BASE}/vehicles/{v["id"]}/trips/{t["id"]}'
    body = dict(revision=1, trip_date='2026-01-05',start_miles='1000',end_miles='1025',category='business',purpose='Corrected')
    out = response(client.put(url, json=body)); assert out['revision'] == 2
    assert client.put(url,json=body).status_code == 409
    response(client.post(url+'/void',json={'revision':2,'reason':'Duplicate log'}))
    assert annual(client, v)['logged_miles'] == '0.00'
    assert annual(client, v)['trips'][0]['voided'] is True
    assert trip(client, v, record_id=record).status_code == 409
    response(trip(client,v),201)
    assert annual(client,v)['logged_miles']=='20.00'


def test_annual_reading_bounds_and_cross_year_order(client):
    v = vehicle(client)
    response(readings(client,v,closing='1020',year=2025))
    assert readings(client,v,opening='1019').status_code == 409
    response(readings(client,v,opening='1020'))
    assert trip(client,v,'1019','1020').status_code == 409
    assert trip(client,v,'1099','1101').status_code == 409
    response(trip(client,v,'1020','1040'),201)
    assert readings(client,v,opening='1021',revision=1).status_code == 409
    assert readings(client,v,revision=0).status_code == 409


def test_business_purpose_required(client):
    v=vehicle(client)
    assert trip(client,v,purpose='   ').status_code == 422


def ledger_expense(db, amount='80.00', basis='both', source='manual'):
    bank=Account(name='Synthetic checking',account_type=AccountType.ASSET,is_active=True)
    exp=Account(name='Synthetic vehicle expense',account_type=AccountType.EXPENSE,is_active=True)
    db.add_all([bank,exp]);db.flush()
    txn=create_journal_entry(db,date(2026,1,10),'Vehicle fuel',[
        {'account_id':exp.id,'debit':Decimal(amount),'credit':0,'basis':basis},
        {'account_id':bank.id,'debit':0,'credit':Decimal(amount),'basis':basis}],source_type=source)
    db.commit()
    line=db.query(TransactionLine).execution_options(ledger_basis='all').filter_by(transaction_id=txn.id,account_id=exp.id).one()
    return txn,line


def test_actual_expense_reference_duplicate_refusal_and_staleness(client, db_session):
    v=vehicle(client); other=vehicle(client,'Second')
    txn,line=ledger_expense(db_session)
    before=snapshot(db_session)
    candidates=response(client.get(f'{BASE}/expense-candidates',params={'year':2026}))
    candidate=next(x for x in candidates if x['source_line_id']==line.id)
    body=dict(record_id=uid(),source_line_id=line.id,source_hash=candidate['source_hash'],category='fuel')
    link=response(client.post(f'{BASE}/vehicles/{v["id"]}/expenses',json=body),201)
    assert link['amount']=='80.00'
    assert client.post(f'{BASE}/vehicles/{other["id"]}/expenses',json=body).status_code==409
    out=annual(client,v)
    assert out['linked_expense_total']=='80.00' and out['tax_deduction']['amount'] is None
    assert snapshot(db_session)==before
    # A native correction makes the retained evidence stale; do not treat the
    # original snapshot as a new cost or automatically follow a reused line ID.
    db_session.refresh(txn); txn.description='Changed source memo'; db_session.commit()
    out=annual(client,v)
    assert out['linked_expense_total']=='0.00' and out['expenses'][0]['status']=='changed'
    assert client.post(f'{BASE}/vehicles/{v["id"]}/expenses',json=body).status_code==409
    response(client.delete(f'{BASE}/vehicles/{v["id"]}/expenses/{link["id"]}'))
    out=annual(client,v)
    assert out['expenses']==[]
    assert out['revoked_expenses'][0]['record_id']==body['record_id']


def test_voided_source_excluded(client,db_session):
    v=vehicle(client); txn,line=ledger_expense(db_session)
    candidate=next(x for x in response(client.get(BASE+'/expense-candidates',params={'year':2026})) if x['source_line_id']==line.id)
    response(client.post(f'{BASE}/vehicles/{v["id"]}/expenses',json=dict(record_id=uid(),source_line_id=line.id,source_hash=candidate['source_hash'],category='fuel')),201)
    from app.services.accounting import reversing_lines
    create_journal_entry(db_session,txn.date,'VOID synthetic expense',reversing_lines(txn.lines),source_type='manual_void',source_id=txn.id)
    db_session.commit()
    out=annual(client,v)
    assert out['linked_expense_total']=='0.00' and out['expenses'][0]['status']=='voided'


def test_archived_vehicle_retains_history(client):
    v=vehicle(client); response(trip(client,v),201)
    response(client.put(f'{BASE}/vehicles/{v["id"]}',json={'revision':1,'name':v['name'],'description':'','active':False}))
    assert trip(client,v,'1020','1030').status_code==409
    assert annual(client,v)['logged_miles']=='20.00'


def test_expense_retry_cannot_restore_retired_claim(client, db_session):
    v=vehicle(client)
    _,line=ledger_expense(db_session)
    candidate=response(client.get(BASE+'/expense-candidates',params={'year':2026,'line_id':line.id}))[0]
    body=dict(record_id=uid(),source_line_id=line.id,source_hash=candidate['source_hash'],category='fuel')
    url=f'{BASE}/vehicles/{v["id"]}/expenses'
    link=response(client.post(url,json=body),201)
    assert response(client.post(url,json=body),201)['id']==link['id']
    assert client.post(url,json=dict(body,record_id=uid())).status_code==409
    response(client.delete(url+f'/{link["id"]}'))
    response(client.delete(url+f'/{link["id"]}'))
    assert client.post(url,json=body).status_code==409
    fresh=response(client.post(url,json=dict(body,record_id=uid())),201)
    assert fresh['id']!=link['id']
    out=annual(client,v)
    assert out['linked_expense_total']=='80.00'
    assert out['revoked_expenses'][0]['id']==link['id']


def test_zero_distance_and_year_partition(client):
    v=vehicle(client)
    response(readings(client,v,opening='1000',closing='1000',year=2025))
    assert annual(client,v,2025)['coverage']=='complete'
    assert annual(client,v,2025)['business_use_percent'] is None
    response(readings(client,v))
    response(trip(client,v,'1000','1020'),201)
    assert annual(client,v,2025)['logged_miles']=='0.00'
    assert annual(client,v)['logged_miles']=='20.00'
    assert trip(client,v,day='1899-01-01').status_code==422
    assert trip(client,v,day='2200-01-01').status_code==422


def test_closed_period_refuses_evidence_changes(client,db_session):
    from app.models.settings import Settings
    v=vehicle(client)
    response(trip(client,v),201)
    db_session.add(Settings(key='closing_date',value='2026-01-31'))
    db_session.commit()
    assert trip(client,v,'1020','1040',day='2026-01-20').status_code==403
    assert readings(client,v).status_code==403
    t=annual(client,v)['trips'][0]
    assert client.post(f'{BASE}/vehicles/{v["id"]}/trips/{t["id"]}/void',json={'revision':1,'reason':'Closed'}).status_code==403
    assert annual(client,v)['logged_miles']=='20.00'


@pytest.fixture
def mileage_race(tmp_path):
    """Separate file and connections, not the suite's shared transaction.

    These are route-level locking checks; authenticated requests are tested
    by the regular client fixture in the other cases.
    """
    from alembic.command import upgrade
    from alembic.config import Config
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.database import get_db
    from app.routes.vehicle_mileage import router
    from app.services.audit import register_audit_hooks

    path=tmp_path/'race.db'
    config=Config('alembic.ini')
    config.attributes['database_url']='sqlite:///'+str(path)
    upgrade(config,'head')
    engine=create_engine('sqlite:///'+str(path),connect_args={'check_same_thread':False})
    factory=sessionmaker(bind=engine,autoflush=False)
    register_audit_hooks(factory)
    app=FastAPI()
    app.include_router(router)

    def session():
        with factory() as db:
            try:
                yield db
            except Exception:
                db.rollback()
                raise

    app.dependency_overrides[get_db]=session
    try:
        with TestClient(app) as client:
            yield client,factory
    finally:
        engine.dispose()


def test_competing_trip_requests_only_one_wins(mileage_race):
    from concurrent.futures import ThreadPoolExecutor
    client,_=mileage_race
    v=vehicle(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses=list(pool.map(lambda _:trip(client,v).status_code,range(2)))
    assert sorted(statuses)==[201,409]
    assert annual(client,v)['logged_miles']=='20.00'


def test_refund_reduces_linked_expense_total(client,db_session):
    v=vehicle(client)
    txn,line=ledger_expense(db_session)
    refund=create_journal_entry(db_session,date(2026,2,1),'Fuel refund',[
        {'account_id':line.account_id,'debit':0,'credit':Decimal('15.00'),'basis':'both'},
        {'account_id':next(t.account_id for t in txn.lines if t.account_id!=line.account_id),'debit':Decimal('15.00'),'credit':0,'basis':'both'}],source_type='manual')
    db_session.commit()
    before=snapshot(db_session)
    candidates=response(client.get(BASE+'/expense-candidates',params={'year':2026}))
    for c in candidates:
        if c['source_transaction_id'] in (txn.id,refund.id):
            response(client.post(f'{BASE}/vehicles/{v["id"]}/expenses',json=dict(record_id=uid(),source_line_id=c['source_line_id'],source_hash=c['source_hash'],category='fuel')),201)
    assert annual(client,v)['linked_expense_total']=='65.00'
    assert snapshot(db_session)==before


def test_stale_candidate_and_audit_history(client,db_session):
    from app.models.audit import AuditLog
    v=vehicle(client)
    txn,line=ledger_expense(db_session)
    candidate=response(client.get(BASE+'/expense-candidates',params={'year':2026,'line_id':line.id}))[0]
    body=dict(record_id=uid(),source_line_id=line.id,source_hash=candidate['source_hash'],category='fuel')
    txn.description='Revised evidence';db_session.commit()
    url=f'{BASE}/vehicles/{v["id"]}/expenses'
    assert client.post(url,json=body).status_code==409
    refreshed=response(client.get(BASE+'/expense-candidates',params={'year':2026,'line_id':line.id}))[0]
    body['source_hash']=refreshed['source_hash']
    link=response(client.post(url,json=body),201)
    response(client.delete(url+f'/{link["id"]}'))
    db_session.expire_all()
    events=db_session.query(AuditLog).filter_by(table_name='vehicle_expense_links',record_id=link['id']).all()
    assert {event.action.upper() for event in events}>={'INSERT','UPDATE'}
    assert all(event.username for event in events)


def test_competing_expense_assignments_only_one_wins(mileage_race):
    from concurrent.futures import ThreadPoolExecutor
    client,factory=mileage_race
    vehicles=[vehicle(client),vehicle(client,'Other')]
    with factory() as db_session:
        _,line=ledger_expense(db_session)
        line_id=line.id
    candidate=response(client.get(BASE+'/expense-candidates',params={'year':2026,'line_id':line_id}))[0]
    def claim(v):
        return client.post(f'{BASE}/vehicles/{v["id"]}/expenses',json=dict(record_id=uid(),source_line_id=line_id,source_hash=candidate['source_hash'],category='fuel')).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(claim,vehicles))==[201,409]
    assert sum(Decimal(annual(client,v)['linked_expense_total']) for v in vehicles)==Decimal('80.00')

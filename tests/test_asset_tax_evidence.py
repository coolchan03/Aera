"""Fixed asset tax evidence through production routers and the company DB."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.models.accounts import Account, AccountType
from app.models.audit import AuditLog
from app.models.fixed_assets import FixedAsset
from app.models.settings import Settings
from app.models.transactions import Transaction, TransactionLine

BASE = '/api/fixed-assets'


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def asset(client, name='Equipment', purchase='2024-01-15', service='2024-03-01', cost='10000.00', type_id=None):
    if type_id is None:
        type_id = ok(client.post(BASE+'/types', json={'name': 'Type '+str(uuid4()), 'effective_life_years': '5'}), 201)['id']
    a = ok(client.post(BASE, json={'name':name,'asset_type_id':type_id,'purchase_date':purchase,
               'placed_in_service_date':service,'purchase_price':cost,'salvage_value':'100.00'}), 201)
    a['source_token'] = report(client,a)['book_source_token']
    return a


def body(a, **changes):
    data=dict(expected_asset_source=a['source_token'], expected_revision=0, classification='depreciable', classification_reason='Business equipment',
              business_use_percent='80.00', opening_basis='8000.00', basis_increases='1000.00',
              basis_decreases='100.00', depreciation='1500.00', source_reference='Reviewed tax workpaper A-1',
              adjustment_explanation='Documented capital addition and basis reduction',
              correction_reason='Initial entry')
    data.update(changes)
    return data


def url(a, year=2024, jurisdiction='US-FED'):
    return f'{BASE}/{a["id"]}/tax-evidence/{year}/{jurisdiction}'


def report(client,a):
    return ok(client.get(f'{BASE}/{a["id"]}/tax-evidence'))


def ledger(db):
    db.expire_all()
    return ([tuple(row) for row in db.query(Account.id,Account.balance).order_by(Account.id)],
            [tuple(row) for row in db.query(Transaction.id,Transaction.date,Transaction.memo).order_by(Transaction.id)],
            [tuple(row) for row in db.query(TransactionLine.id,TransactionLine.account_id,TransactionLine.debit,TransactionLine.credit).execution_options(ledger_basis='all').order_by(TransactionLine.id)],
            [tuple(row) for row in db.query(FixedAsset.id,FixedAsset.purchase_price,FixedAsset.accumulated_depreciation,FixedAsset.last_depreciation_date).order_by(FixedAsset.id)])


def test_separate_tax_records_exact_basis_and_no_book_mutation(client,db_session):
    a=asset(client)
    before=ledger(db_session)
    assert report(client,a)['tax_records']==[]
    fed=ok(client.put(url(a),json=body(a)))
    assert fed['remaining_basis']=='7400.00'
    assert fed['basis_before_depreciation']=='8900.00'
    assert fed['business_use_percent']=='80.00'
    state=ok(client.put(url(a,jurisdiction='US-MS'),json=body(a, depreciation='1000.00')))
    assert state['remaining_basis']=='7900.00' and state['series_id']!=fed['series_id']
    r=report(client,a)
    assert r['book']['purchase_price']=='10000.00' and r['book']['accumulated_depreciation']=='0.00'
    assert {x['jurisdiction'] for x in r['tax_records']}=={'US-FED','US-MS'}
    assert r['tax_calculated'] is False and r['ledger_posted'] is False
    assert ledger(db_session)==before
    db_session.expire_all()
    assert db_session.query(AuditLog).filter_by(table_name='fixed_asset_tax_records').count()>=2


def test_append_only_revision_history_and_stale_retry(client,db_session):
    a=asset(client); before=ledger(db_session)
    one=ok(client.put(url(a),json=body(a)))
    two=ok(client.put(url(a),json=body(a, expected_revision=1,depreciation='1400',correction_reason='Amended workpaper')))
    assert two['revision']==2 and two['series_id']==one['series_id']
    assert two['record_id']!=one['record_id']
    assert client.put(url(a),json=body(a, expected_revision=1)).status_code==409
    hist=ok(client.get(url(a)+'/history'))
    assert [r['revision'] for r in hist]==[2,1]
    assert hist[1]['remaining_basis']=='7400.00' and hist[0]['remaining_basis']=='7500.00'
    assert ledger(db_session)==before


@pytest.mark.parametrize('change',[
    {'opening_basis':1.5},{'opening_basis':'0.001'},{'opening_basis':'1e3'},
    {'opening_basis':'-1'},{'opening_basis':'NaN'},{'opening_basis':'10000000000000.00'},
    {'business_use_percent':'100.01'},{'business_use_percent':True},
    {'business_use_percent':'0','depreciation':'1'},
    {'classification':'nondepreciable','depreciation':'1'},
    {'classification_reason':' '},{'source_reference':' '},{'adjustment_explanation':''},
    {'basis_decreases':'10000.00'},{'depreciation':'8900.01'},
    {'opening_basis':'9999999999999.99','basis_increases':'0.01','basis_decreases':'0','depreciation':'0'},
    {'expected_revision':True},{'correction_reason':''},
])
def test_invalid_evidence_rejected(client,db_session,change):
    a=asset(client); before=ledger(db_session)
    assert client.put(url(a),json=body(a, **change)).status_code==422
    assert report(client,a)['tax_records']==[] and ledger(db_session)==before


def test_dates_and_non_depreciable_basis(client):
    a=asset(client,service='2025-02-01')
    assert client.put(url(a,2023),json=body(a)).status_code==409
    assert client.put(url(a),json=body(a)).status_code==409
    assert client.put(url(a,jurisdiction='US-XX'),json=body(a)).status_code==422
    land=ok(client.put(url(a),json=body(a, classification='nondepreciable',classification_reason='Documented nondepreciable basis',depreciation='0')))
    assert land['remaining_basis']=='8900.00'
    assert land['depreciation']=='0.00'


def test_disposed_asset_and_source_change_are_not_silently_current(client,db_session):
    a=asset(client);ok(client.put(url(a),json=body(a)))
    ok(client.put(f'{BASE}/{a["id"]}',json={'purchase_price':'11000.00'}))
    assert report(client,a)['tax_records'][0]['asset_source_status']=='changed'
    assert client.put(url(a),json=body(a, expected_revision=1)).status_code==409
    row=db_session.get(FixedAsset,a['id']);row.disposal_date=date(2025,3,1);row.disposal_proceeds=Decimal('3000.00')
    from app.models.fixed_assets import FixedAssetStatus
    row.status=FixedAssetStatus.DISPOSED;db_session.commit()
    a['source_token']=report(client,a)['book_source_token']
    assert client.put(url(a,2026),json=body(a)).status_code==409
    r=ok(client.put(url(a,2025),json=body(a, opening_basis='7400',depreciation='400',basis_increases='0',basis_decreases='0',adjustment_explanation='')))
    assert r['basis_timing']=='before_disposal' and r['remaining_basis']=='7000.00'


def test_year_continuity_separate_jurisdictions(client):
    a=asset(client)
    ok(client.put(url(a),json=body(a)))
    ok(client.put(url(a,2025),json=body(a, opening_basis='7500')))
    ok(client.put(url(a,2025,'US-TX'),json=body(a)))
    rows={(x['jurisdiction'],x['year']):x for x in report(client,a)['tax_records']}
    assert rows['US-FED',2025]['continuity']=='mismatch'
    assert rows['US-TX',2025]['continuity']=='no_prior_record'
    ok(client.put(url(a,2025),json=body(a, expected_revision=1,opening_basis='7400')))
    assert next(x for x in report(client,a)['tax_records'] if x['jurisdiction']=='US-FED' and x['year']==2025)['continuity']=='matches'


def test_closed_year_no_tax_record(client,db_session):
    a=asset(client)
    db_session.add(Settings(key='closing_date',value='2024-06-30'));db_session.commit()
    assert client.put(url(a),json=body(a)).status_code==403
    assert report(client,a)['tax_records']==[]


def link(client,parent,child,**changes):
    data=dict(component_asset_id=child['id'],note='Separate registered capital improvement')
    data.update(changes)
    return client.post(f'{BASE}/{parent["id"]}/components',json=data)


def test_component_existing_asset_no_double_count_and_history(client,db_session):
    a=asset(client);b=asset(client,'Improvement',purchase='2025-02-01',service='2025-02-01',cost='2000.00',type_id=a['asset_type_id'])
    before=ledger(db_session)
    original=ok(client.get(BASE+'/reports/reconciliation'))
    l=ok(link(client,a,b),201)
    assert l['component']['purchase_price']=='2000.00'
    assert l['book_cost_added'] is False
    assert report(client,a)['components'][0]['component']['id']==b['id']
    assert report(client,b)['parent_component']['parent']['id']==a['id']
    assert ok(client.get(BASE+'/reports/reconciliation'))==original
    assert ledger(db_session)==before
    c=asset(client,'Other parent')
    assert link(client,c,b).status_code==409
    assert link(client,a,a).status_code==409
    assert link(client,b,c).status_code==409
    retired=ok(client.post(f'{BASE}/{a["id"]}/components/{l["id"]}/retire',json={'reason':'Wrong component'}))
    assert retired['active'] is False
    assert report(client,a)['components']==[]
    assert report(client,a)['retired_components'][0]['retirement_reason']=='Wrong component'
    ok(link(client,c,b),201)
    assert report(client,b)['parent_component']['parent']['id']==c['id']


def test_component_rejects_earlier_and_closed_improvement(client,db_session):
    a=asset(client,purchase='2025-01-01',service='2025-01-01')
    earlier=asset(client)
    assert link(client,a,earlier).status_code==409
    c=asset(client,purchase='2025-02-01',service='2025-02-01')
    db_session.add(Settings(key='closing_date',value='2025-12-31'));db_session.commit()
    assert link(client,a,c).status_code==403
    assert report(client,a)['components']==[]


def test_withdraw_and_replace_wrong_tax_record(client,db_session):
    a=asset(client);before=ledger(db_session)
    first=ok(client.put(url(a),json=body(a)))
    path=url(a)+'/withdraw'
    request=dict(expected_revision=1,expected_asset_source=a['source_token'],reason='Wrong jurisdiction workpaper')
    withdrawn=ok(client.post(path,json=request))
    assert withdrawn['withdrawn'] and withdrawn['revision']==2
    r=report(client,a)
    assert not r['tax_records'] and r['withdrawn_records'][0]['series_id']==first['series_id']
    assert client.post(path,json=request).status_code==409
    assert client.put(url(a),json=body(a)).status_code==409
    replaced=ok(client.put(url(a),json=body(a,expected_revision=2,correction_reason='Reviewed replacement',depreciation='1200')))
    assert not replaced['withdrawn'] and replaced['remaining_basis']=='7700.00'
    history=ok(client.get(url(a)+'/history',params={'offset':1,'limit':1}))
    assert len(history)==1 and history[0]['withdrawn'] and history[0]['revision']==2
    assert ledger(db_session)==before


def test_exact_large_basis_roundtrip(client):
    a=asset(client)
    r=ok(client.put(url(a),json=body(a,opening_basis='9999999999999.98',basis_increases='0.01',basis_decreases='0.02',depreciation='0.03')))
    assert r['basis_before_depreciation']=='9999999999999.97'
    assert report(client,a)['tax_records'][0]['remaining_basis']=='9999999999999.94'


def test_book_posting_and_disposal_independent_of_tax_workpaper(client,db_session):
    asset_acct=Account(name='Tax fixture equipment',account_type=AccountType.ASSET)
    accum_acct=Account(name='Tax fixture accumulated',account_type=AccountType.ASSET)
    depr_acct=Account(name='Tax fixture depreciation',account_type=AccountType.EXPENSE)
    bank_acct=Account(name='Tax fixture checking',account_type=AccountType.ASSET,bank_kind='bank')
    db_session.add_all([asset_acct,accum_acct,depr_acct,bank_acct]);db_session.commit()
    t=ok(client.post(BASE+'/types',json={'name':'Tax fixture equipment type','asset_account_id':asset_acct.id,
        'accumulated_depreciation_account_id':accum_acct.id,'depreciation_expense_account_id':depr_acct.id,
        'effective_life_years':'5'}),201)
    a=ok(client.post(BASE,json={'name':'Posted asset','asset_type_id':t['id'],'purchase_date':'2024-01-15',
        'placed_in_service_date':'2024-03-01','purchase_price':'12000','salvage_value':'2400',
        'acquisition':{'method':'paid_from','account_id':bank_acct.id}}),201)
    a['source_token']=report(client,a)['book_source_token']
    before=ledger(db_session)
    ok(client.put(url(a),json=body(a,opening_basis='9600',basis_increases='0',basis_decreases='0',
        depreciation='2500',adjustment_explanation='')))
    assert ledger(db_session)==before
    r=ok(client.post(BASE+'/run-depreciation',json={'run_date':'2024-09-01'}))
    assert r['total']==960 and r['posted']==1
    evidence=report(client,a)
    assert evidence['book']['accumulated_depreciation']=='960.00'
    assert evidence['book']['book_value']=='11040.00'
    assert evidence['tax_records'][0]['remaining_basis']=='7100.00'
    assert evidence['tax_records'][0]['asset_source_status']=='current'
    assert evidence['book_source_token']==a['source_token']
    assert ok(client.post(BASE+'/run-depreciation',json={'run_date':'2024-09-01'}))['posted']==0
    # Actual disposal path still uses book values, not tax workpaper amounts.
    r=ok(client.post(f'{BASE}/{a["id"]}/dispose',json={'disposal_date':'2024-09-01','proceeds':'11500','deposit_account_id':bank_acct.id}))
    assert r['gain_loss']==460
    after=report(client,a)
    assert after['tax_records'][0]['remaining_basis']=='7100.00'
    assert after['tax_records'][0]['asset_source_status']=='changed'
    assert after['book']['disposal_proceeds']=='11500.00'
    assert client.put(url(a),json=body(a,expected_revision=1)).status_code==409


def test_gap_after_withdrawal_and_source_change(client):
    a=asset(client)
    ok(client.put(url(a),json=body(a)))
    ok(client.put(url(a,2025),json=body(a,opening_basis='7400')))
    ok(client.put(url(a,2026),json=body(a,opening_basis='6800')))
    ok(client.post(url(a,2025)+'/withdraw',json={'expected_revision':1,'expected_asset_source':a['source_token'],'reason':'Wrong evidence'}))
    assert report(client,a)['tax_records'][-1]['continuity']=='gap'


def test_stale_or_malformed_source_token(client):
    a=asset(client)
    assert client.put(url(a),json=body(a,expected_asset_source='bad')).status_code==422
    assert client.put(url(a),json=body(a,expected_asset_source='0'*64)).status_code==409
    assert report(client,a)['tax_records']==[]


@pytest.fixture
def evidence_race(tmp_path):
    """Real migrations and separate connections for races, not shared fixture."""
    from alembic.command import upgrade
    from alembic.config import Config
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.database import get_db
    from app.routes.fixed_assets import router
    from app.services.audit import register_audit_hooks

    path=tmp_path/'race.db'
    config=Config('alembic.ini');config.attributes['database_url']='sqlite:///'+str(path)
    upgrade(config,'head')
    engine=create_engine('sqlite:///'+str(path),connect_args={'check_same_thread':False})
    factory=sessionmaker(bind=engine,autoflush=False);register_audit_hooks(factory)
    app=FastAPI();app.include_router(router)
    def session():
        with factory() as db:
            try:yield db
            except Exception:db.rollback();raise
    app.dependency_overrides[get_db]=session
    try:
        with TestClient(app) as client:yield client
    finally:engine.dispose()


def test_competing_tax_revisions_only_one_wins(evidence_race):
    client=evidence_race;a=asset(client);barrier=Barrier(2)
    def save(amount):
        barrier.wait()
        return client.put(url(a),json=body(a,depreciation=amount)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save,['1000','2000']))==[200,409]
    assert len(report(client,a)['tax_records'])==1
    assert len(ok(client.get(url(a)+'/history')))==1


def test_competing_component_assignments_only_one_wins(evidence_race):
    client=evidence_race
    parents=[asset(client,'Parent 1'),asset(client,'Parent 2')]
    child=asset(client,'Improvement',purchase='2025-01-01',service='2025-01-01')
    barrier=Barrier(2)
    def assign(p):
        barrier.wait()
        return link(client,p,child).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(assign,parents))==[201,409]
    assert sum(len(report(client,p)['components']) for p in parents)==1

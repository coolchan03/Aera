"""Use separate request-scoped connections and competing review tokens."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import app
from app.database import get_db
from app.models.accounts import Account, AccountType
from app.models.transactions import Transaction
from app.routes.fixed_assets import router
from app.services.audit import register_audit_hooks

BASE='/api/fixed-assets'
ROOT=Path(app.__file__).resolve().parent.parent


@pytest.fixture
def race_company(tmp_path):
    path=tmp_path/'company.db'
    cfg=Config(str(ROOT/'alembic.ini'))
    cfg.set_main_option('script_location',str(ROOT/'migrations'))
    cfg.attributes['database_url']='sqlite:///'+path.as_posix()
    command.upgrade(cfg,'head')
    engine=create_engine('sqlite:///'+path.as_posix(),connect_args={'check_same_thread':False})
    @event.listens_for(engine,'connect')
    def configure(conn,_):
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=5000')
    factory=sessionmaker(bind=engine,autoflush=False)
    register_audit_hooks(factory)
    with factory() as db:
        a=[Account(name=n,account_type=k,bank_kind=b) for n,k,b in [('Race equipment',AccountType.ASSET,None),('Race accumulated',AccountType.ASSET,None),('Race expense',AccountType.EXPENSE,None),('Race bank',AccountType.ASSET,'bank')]]
        db.add_all(a)
        db.flush()
        ids=[x.id for x in a]
        db.commit()
    api=FastAPI()
    api.include_router(router)
    def session():
        with factory() as db:
            try:
                yield db
            except Exception:
                db.rollback()
                raise
    api.dependency_overrides[get_db]=session
    with TestClient(api) as client:
        t=client.post(BASE+'/types',json={'name':'Race type','asset_account_id':ids[0],'accumulated_depreciation_account_id':ids[1],'depreciation_expense_account_id':ids[2],'effective_life_years':'5'})
        assert t.status_code==201,t.text
        a=client.post(BASE,json={'name':'Race plotter','asset_type_id':t.json()['id'],'purchase_date':'2024-01-01','purchase_price':'12000','acquisition':{'method':'paid_from','account_id':ids[3]}})
        assert a.status_code==201,a.text
        yield client,factory,a.json(),ids[3]
    engine.dispose()


def compete(fn):
    barrier=Barrier(2)
    def call(_):
        barrier.wait(timeout=10)
        return fn()
    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted(pool.map(call,range(2)))


def test_same_depreciation_review_cannot_post_twice(race_company):
    client,factory,asset,_=race_company
    data={'run_date':'2024-07-01'}
    r=client.post(BASE+'/run-depreciation/preview',json=data)
    assert r.status_code==200,r.text
    data['expected_preview_token']=r.json()['preview_token']
    assert compete(lambda:client.post(BASE+'/run-depreciation',json=data).status_code)==[200,409]
    with factory() as db:
        assert db.query(Transaction).filter_by(source_type='depreciation',source_id=asset['id']).count()==1
    assert client.get(BASE+f"/{asset['id']}").json()['accumulated_depreciation']==1200


def test_same_disposal_review_cannot_post_final_depreciation_twice(race_company):
    client,factory,asset,bank=race_company
    url=BASE+f"/{asset['id']}/dispose"
    data={'disposal_date':'2024-07-01','proceeds':'11000','deposit_account_id':bank,'catch_up_depreciation':True}
    r=client.post(url+'/preview',json=data)
    assert r.status_code==200,r.text
    data['expected_preview_token']=r.json()['preview_token']
    assert compete(lambda:client.post(url,json=data).status_code)==[200,400]
    with factory() as db:
        assert db.query(Transaction).filter_by(source_type='depreciation',source_id=asset['id']).count()==1
        assert db.query(Transaction).filter_by(source_type='asset_disposal',source_id=asset['id']).count()==1
    h=client.get(BASE+f"/{asset['id']}/book-history").json()
    assert h['disposal']['gain_loss']=='200.00' and h['active_register_carrying_value']=='0.00'

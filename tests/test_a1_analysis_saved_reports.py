"""Saved analysis filters use native company-local storage, not cached balances."""
import json
from copy import deepcopy

import pytest
from sqlalchemy import func
from app.models.saved_reports import SavedReport
from app.models.transactions import Transaction
from tests.test_a1_financial_analysis import journal

SAVED='/api/saved-reports'
BASE='/api/reports/analysis/'


def template(kind='cash-forecast', **filters):
    defaults={'as_of_date':'2024-01-31','weeks':'2','other_receipts':'25.01',
              'dated_flows':json.dumps([['2024-02-03','payment','tax','15.02']])}
    return {'name':'Scenario <East>', 'report_type':'financial_analysis',
            'parameters':{'kind':kind,'filters':{**defaults,**filters}}}


def test_save_and_reopen_forecast_uses_exact_filters_and_current_books(client,seed_accounts,db_session):
    journal(client,seed_accounts,'2024-01-01','1000','3200','100.01')
    data=template();before=db_session.query(func.count(Transaction.id)).scalar()
    response=client.post(SAVED,json=data);assert response.status_code==201,response.text
    saved=response.json();params=saved['parameters'];assert params['filters']=={**data['parameters']['filters'],'basis':'accrual'}
    assert set(params)=={'kind','filters'}
    assert db_session.query(func.count(Transaction.id)).scalar()==before
    get=client.get(f'{SAVED}/{saved["id"]}');assert get.status_code==200 and get.json()['parameters']==params
    report=client.get(BASE+params['kind'],params=params['filters']).json();assert report['ending_cash']=='135.01'
    journal(client,seed_accounts,'2024-01-10','1000','3200','200')
    report=client.get(BASE+params['kind'],params=params['filters']).json();assert report['ending_cash']=='335.01'
    assert client.get(SAVED,params={'report_type':'financial_analysis'}).json()[0]['id']==saved['id']
    assert client.delete(f'{SAVED}/{saved["id"]}').status_code==200
    assert client.get(f'{SAVED}/{saved["id"]}').status_code==404


@pytest.mark.parametrize('kind,filters',[
    ('common-size-pl',{'years':'2025,2022','basis':'cash','exclude_adjusting':'true'}),
    ('common-size-bs',{'as_of_date':'2024-12-31','basis':'accrual'}),
    ('budget-outlook',{'year':'2024','through_month':'6','view':'quarterly','basis':'accrual'}),
])
def test_native_statement_budget_filter_roundtrip(client,seed_accounts,kind,filters):
    data={'name':'Analysis','report_type':'financial_analysis','parameters':{'kind':kind,'filters':filters}}
    r=client.post(SAVED,json=data);assert r.status_code==201,r.text
    assert r.json()['parameters']==data['parameters']
    r=client.get(BASE+kind,params=filters);assert r.status_code==200,r.text


@pytest.mark.parametrize('change',[
    {'weeks':'27'},{'weeks':2},{'basis':'cash'},{'other_payments':'1.001'},
    {'dated_flows':'[["2024-02-03","payment","tax",5]]'}, {'bogus':'1'},
    {'as_of_date':'2024-1-31'},{'as_of_date':'2024-02-31'},{'view':'quarterly'},
    {'exclude_adjusting':'true'}, {'start_date':'2024-01-01'},
])
def test_invalid_saved_filter_rejected_without_record(client,seed_accounts,db_session,change):
    r=client.post(SAVED,json=template(**change));assert r.status_code==422,r.text
    assert db_session.query(func.count(SavedReport.id)).scalar()==0


def test_saved_report_refuses_cached_results_and_rejects_invalid_update_atomically(client,seed_accounts):
    bad=template();bad['parameters']['result']={'ending_cash':'1000'}
    assert client.post(SAVED,json=bad).status_code==422
    good=client.post(SAVED,json=template()).json();url=f'{SAVED}/{good["id"]}'
    invalid=deepcopy(good['parameters']);invalid['filters']['weeks']='99'
    assert client.put(url,json={'name':'Changed','parameters':invalid}).status_code==422
    assert client.get(url).json()['name']==good['name']
    updated=deepcopy(good['parameters']);updated['filters']['other_receipts']='33.33'
    r=client.put(url,json={'parameters':updated,'name':'New name'});assert r.status_code==200,r.text
    assert r.json()['parameters']==updated and r.json()['name']=='New name'
    assert client.put(url,json={'name':' '}).status_code==422

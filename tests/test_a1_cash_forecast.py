"""Native dated-ledger cash scenarios: expected values and nonposting proofs."""
import csv
from datetime import date, timedelta
from decimal import Decimal as D
from io import BytesIO, StringIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, text

from app.models.accounts import Account, AccountType
from app.models.contacts import Customer, Vendor
from app.models.transactions import Transaction, TransactionLine
from app.services.a1_analysis_exports import pdf_sections
from app.services.a1_cash_forecast import Obligation, _schedule
from tests.test_a1_financial_analysis import journal, total

PATH = '/api/reports/analysis/cash-forecast'
CUT = '2024-01-31'


def forecast(client, **kw):
    r = client.get(PATH, params={'as_of_date': CUT, 'weeks': 4, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def cells(data, key):
    return total(data, key)['cells']


@pytest.fixture
def parties(db_session, seed_accounts):
    c = Customer(name='Customer <North>', is_active=True)
    v = Vendor(name='Supplier <West>', is_active=True,
               default_expense_account_id=seed_accounts['6000'].id)
    db_session.add_all([c, v]); db_session.commit()
    return c, v


def document(client, kind, party, value, due, day='2024-01-01', **extra):
    side = 'customer' if kind == 'invoices' else 'vendor'
    r = client.post('/api/'+kind, json={side+'_id':party.id, 'date':day,
        'due_date':due, 'lines':[{'description':'Synthetic service', 'quantity':1, 'rate':value}], **extra})
    assert r.status_code == 201, r.text
    return r.json()


def payment(client, kind, party, value, doc=None, day='2024-01-20', **extra):
    side, target = ('customer','invoice') if kind == 'payments' else ('vendor','bill')
    allocations=[] if doc is None else [{target+'_id':doc['id'], 'amount':value}]
    r=client.post('/api/'+kind,json={side+'_id':party.id,'date':day,'amount':value,
        'method':'check','allocations':allocations,**extra})
    assert r.status_code==201,r.text
    return r.json()


def test_weekly_scenario_expected_values_and_no_posting(client, seed_accounts, parties, db_session):
    a=seed_accounts;c,v=parties
    journal(client,a,'2024-01-01','1000','3200','1000')
    document(client,'invoices',c,600,'2024-01-15')
    document(client,'invoices',c,300,'2024-02-08')
    document(client,'bills',v,250,'2024-02-03')
    document(client,'bills',v,400,'2024-02-18')
    before=db_session.query(func.count(Transaction.id)).scalar()
    data=forecast(client,other_receipts='25.01',other_payments='100.02',cash_floor='1400',view='detail')
    assert data['reconciled'] is True
    assert [p['end_date'] for p in data['periods']]==['2024-02-07','2024-02-14','2024-02-21','2024-02-28']
    assert cells(data,'open-receivables')==['600.00','300.00','0.00','0.00']
    assert cells(data,'open-payables')==['250.00','0.00','400.00','0.00']
    assert cells(data,'net-movement')==['274.99','224.99','-475.01','-75.01']
    assert cells(data,'closing-cash')==['1274.99','1499.98','1024.97','949.96']
    assert cells(data,'opening-cash')==['1000.00','1274.99','1499.98','1024.97']
    assert cells(data,'cash-shortfall')==['125.01','0.00','375.03','450.04']
    assert data['ending_cash']=='949.96' and data['minimum_week_end_cash']=='949.96'
    assert data['first_shortfall_week']==1
    assert data['reconciliation']['receivables']['net']=='900.00'
    assert data['reconciliation']['payables']['net']=='650.00'
    assert cells(data,f'receivables:party:{c.id}')==['600.00','300.00','0.00','0.00']
    assert cells(data,f'payables:party:{v.id}')==['250.00','0.00','400.00','0.00']
    assert len(data['source_items']['receivables'])==2
    assert db_session.query(func.count(Transaction.id)).scalar()==before


def test_cutoff_restores_open_amount_and_excludes_later_cash(client, seed_accounts, parties):
    a=seed_accounts;c,v=parties
    journal(client,a,'2024-01-01','1000','3200','1000')
    inv=document(client,'invoices',c,900,'2024-02-04')
    bill=document(client,'bills',v,400,'2024-02-03')
    payment(client,'payments',c,300,inv,deposit_to_account_id=a['1000'].id)
    payment(client,'payments',c,100,inv,day='2024-02-02',deposit_to_account_id=a['1000'].id)
    payment(client,'bill-payments',v,100,bill,day='2024-02-02')
    data=forecast(client)
    assert data['reconciled'] is True
    assert data['opening_cash']=='1300.00'
    assert cells(data,'open-receivables')[0]=='600.00'
    assert cells(data,'open-payables')[0]=='400.00'
    assert data['ending_cash']=='1500.00'
    assert data['later_posted_transaction_count']>=2
    assert any('excluded' in note and 'dated after cutoff' in note for note in data['notes'])


def test_unapplied_credits_offset_only_own_contact_oldest_first(client, seed_accounts, parties, db_session):
    c,v=parties
    other=Customer(name='Other client',is_active=True);db_session.add(other);db_session.commit()
    document(client,'invoices',c,300,'2024-02-01')
    document(client,'invoices',c,100,'2024-02-11')
    document(client,'invoices',other,800,'2024-02-01')
    payment(client,'payments',c,350,deposit_to_account_id=seed_accounts['1000'].id)
    document(client,'bills',v,50,'2024-02-01')
    payment(client,'bill-payments',v,75)
    data=forecast(client,view='detail')
    assert data['reconciled'] is True
    assert cells(data,'open-receivables')==['800.00','50.00','0.00','0.00']
    assert cells(data,'open-payables')==['0.00']*4
    ar=data['reconciliation']['receivables'];ap=data['reconciliation']['payables']
    assert (ar['gross'],ar['credits'],ar['net'],ar['unused'])==('1200.00','350.00','850.00','0.00')
    assert (ap['gross'],ap['credits'],ap['net'],ap['unused'])==('50.00','75.00','-25.00','25.00')
    detail=[x for x in data['source_items']['receivables'] if x['party_id']==c.id]
    assert [x['credit_offset'] for x in detail]==['300.00','50.00']
    assert data['source_items']['payables'][0]['modeled_amount']=='0.00'


def test_delays_and_beyond_horizon_are_not_accidentally_collected(client, seed_accounts, parties):
    c,v=parties
    document(client,'invoices',c,100,'2024-02-02')
    document(client,'invoices',c,90,'2024-03-31')
    document(client,'bills',v,40,'2024-02-10')
    data=forecast(client,weeks=2,receipt_delay=7,payment_delay=12,view='detail')
    assert cells(data,'open-receivables')==['0.00','100.00']
    assert cells(data,'open-payables')==['0.00','0.00']
    assert data['reconciliation']['receivables']['deferred']=='90.00'
    assert data['reconciliation']['payables']['deferred']=='40.00'
    assert data['ending_cash']=='100.00'


def imported_journal(db, accounts, day, dr, cr, amt):
    # Seed historical/imported control lines the normal journal API correctly
    # refuses; this is disposable test evidence, not a posting code path.
    txn=Transaction(date=date.fromisoformat(day),source_type='journal')
    db.add(txn);db.flush()
    db.add_all([TransactionLine(transaction_id=txn.id,account_id=accounts[dr].id,debit=D(amt),credit=0),
                TransactionLine(transaction_id=txn.id,account_id=accounts[cr].id,debit=0,credit=D(amt))])
    db.commit()


def test_unnamed_control_difference_blocks_ending_projection(client,seed_accounts,db_session):
    a=seed_accounts
    journal(client,a,'2024-01-01','1000','3200','1000')
    imported_journal(db_session,a,'2024-01-02','1100','4000','25')
    data=forecast(client,other_payments='10')
    assert data['reconciled'] is False
    assert data['reconciliation']['receivables']['difference']=='25.00'
    assert data['reconciliation']['receivables']['unnamed']==1
    assert cells(data,'opening-cash')==['1000.00',None,None,None]
    assert cells(data,'closing-cash')==[None]*4 and data['ending_cash'] is None
    assert data['first_shortfall_week'] is None
    assert data['notes'][0].startswith('REVIEW REQUIRED')


def test_zero_net_unnamed_control_lines_still_block_projection(client,seed_accounts,db_session):
    a=seed_accounts
    imported_journal(db_session,a,'2024-01-01','1100','4000','10')
    imported_journal(db_session,a,'2024-01-02','4000','1100','10')
    data=forecast(client)
    assert data['reconciliation']['receivables']['difference']=='0.00'
    assert data['reconciliation']['receivables']['unnamed']==2
    assert not data['reconciled']


def test_named_control_journals_and_same_party_credit_are_scheduled(client,seed_accounts,parties,db_session):
    a=seed_accounts;c,v=parties
    def add(dr,cr,amt,party,receivable):
        txn=Transaction(date=date(2024,1,10),source_type='journal',vendor_id=None if receivable else party.id)
        db_session.add(txn);db_session.flush()
        db_session.add_all([TransactionLine(transaction_id=txn.id,account_id=a[dr].id,debit=D(amt),credit=0,customer_id=party.id if receivable and dr=='1100' else None),
            TransactionLine(transaction_id=txn.id,account_id=a[cr].id,debit=0,credit=D(amt),customer_id=party.id if receivable and cr=='1100' else None)])
    add('1100','4000','85',c,True);add('4000','1100','25',c,True);add('6000','2000','40',v,False)
    db_session.commit()
    data=forecast(client,view='detail')
    assert data['reconciled'] is True
    assert cells(data,'open-receivables')[0]=='60.00'
    assert cells(data,'open-payables')[0]=='40.00'
    assert data['source_items']['receivables'][0]['source_kind']=='named journal'
    assert data['source_items']['receivables'][0]['source_id'] is None
    assert data['ending_cash']=='20.00'


def test_alternate_control_with_balance_blocks_projection(client,seed_accounts,db_session):
    a=seed_accounts
    extra=Account(account_number='AR-EXTRA',name='Other receivables',account_type=AccountType.ASSET,detail_type='accounts_receivable')
    db_session.add(extra);db_session.commit();a['extra']=extra
    journal(client,a,'2024-01-02','extra','4000','50')
    # Simulate a legacy imported chart outside the current model's pinning rules.
    db_session.execute(text("UPDATE accounts SET detail_type='accounts_receivable' WHERE id=:id"),{'id':extra.id});db_session.commit()
    data=forecast(client)
    assert data['reconciliation']['receivables']['alternate_control'] is True
    assert data['reconciliation']['receivables']['difference']=='50.00'
    assert not data['reconciled']


def test_opening_bank_balance_excludes_other_assets_and_cash_only(client,seed_accounts,db_session):
    a=seed_accounts
    extra=Account(account_number='BANK-2',name='Reserve',account_type=AccountType.ASSET,bank_kind='bank')
    db_session.add(extra);db_session.commit();a['reserve']=extra
    journal(client,a,'2024-01-01','1000','3200','123.45')
    journal(client,a,'2024-01-01','reserve','3200','500.01')
    journal(client,a,'2024-01-01','1000','3200','10',basis='cash')
    journal(client,a,'2024-02-01','1000','3200','999')
    journal(client,a,'2024-01-01','1500','3200','900')
    data=forecast(client)
    assert data['opening_cash']=='623.46'
    assert data['ending_cash']=='623.46'
    assert data['later_posted_transaction_count']==1
    assert {x['account_id'] for x in data['opening_accounts']} >= {a['1000'].id,extra.id}


def test_estimate_purchase_order_and_future_invoice_excluded(client,seed_accounts,parties):
    c,v=parties
    for path,body in [('/api/estimates',{'customer_id':c.id}),('/api/purchase-orders',{'vendor_id':v.id})]:
        r=client.post(path,json={**body,'date':'2024-01-01','lines':[{'description':'Unposted','quantity':1,'rate':900}]})
        assert r.status_code==201,r.text
    document(client,'invoices',c,200,'2024-02-10',day='2024-02-01')
    data=forecast(client)
    assert data['reconciled'] is True
    assert data['ending_cash']=='0.00'
    assert cells(data,'open-receivables')==['0.00']*4
    assert cells(data,'open-payables')==['0.00']*4
    assert data['later_posted_transaction_count']>=1


@pytest.mark.parametrize('params',[
    {'weeks':0},{'weeks':27},{'receipt_delay':91},{'payment_delay':-1},
    {'other_receipts':'-1'},{'other_payments':'1.001'},{'cash_floor':'nan'},
    {'other_receipts':'1e3'},{'other_payments':'10000000000000'},
    {'basis':'cash'},{'exclude_adjusting':'true'},{'view':'quarterly'},
    {'start_date':'2024-01-01'},{'years':'2024'},{'year':2024},
    {'as_of_date':'2199-01-01'},{'as_of_date':'1899-01-01'},
])
def test_invalid_forecast_filters_refused(client,seed_accounts,params):
    r=client.get(PATH,params={'as_of_date':CUT,**params})
    assert r.status_code==422,r.text


@pytest.mark.parametrize('ext',['','/csv','/xlsx','/pdf','/print'])
def test_unknown_and_duplicate_forecast_filters_refused_on_every_format(client,seed_accounts,ext):
    assert client.get(PATH+ext+'?as_of_date='+CUT+'&reciept_delay=5').status_code==422
    assert client.get(PATH+ext+'?as_of_date='+CUT+'&weeks=1&weeks=2').status_code==422


def test_forecast_filters_not_silently_ignored_in_other_analysis(client,seed_accounts):
    for k in ('common-size-pl','budget-outlook'):
        r=client.get('/api/reports/analysis/'+k,params={'years':'2024','cash_floor':'100'})
        assert r.status_code==422


def test_csv_xlsx_pdf_and_print_values_and_detail(client,seed_accounts,parties):
    c,v=parties
    journal(client,seed_accounts,'2024-01-01','1000','3200','100.01')
    document(client,'invoices',c,20,'2024-02-01')
    document(client,'bills',v,5,'2024-02-01')
    params={'as_of_date':CUT,'weeks':2,'view':'detail','other_payments':'1.01'}
    data=forecast(client,weeks=2,view='detail',other_payments='1.01')
    assert cells(data,'closing-cash')==['114.00','112.99']
    r=client.get(PATH+'/csv',params=params);assert r.status_code==200,r.text
    rows=list(csv.reader(StringIO(r.text.lstrip('\ufeff'))))
    assert next(r for r in rows if len(r)>1 and r[1]=='Projected ending bank cash')[2:]==['114.00','112.99']
    assert any(r[0]=='Note' and 'Nonposting weekly' in r[1] for r in rows if r)
    r=client.get(PATH+'/xlsx',params=params);assert r.status_code==200,r.text
    ws=load_workbook(BytesIO(r.content)).active
    assert next(r for r in ws.iter_rows(values_only=True) if r[1]=='Projected ending bank cash')[2:]==(114,112.99)
    r=client.get(PATH+'/pdf',params=params);assert r.status_code==200,r.text
    assert r.content.startswith(b'%PDF')
    r=client.get(PATH+'/print',params=params);assert r.status_code==200,r.text
    assert 'Cash flow forecast' in r.text and '112.99' in r.text
    pages=pdf_sections(data);assert pages[0]['columns'][1:]==['Week ending 2024-02-07','Week ending 2024-02-14']


def test_forecast_no_cross_customer_credit_and_cent_precision_at_large_amounts():
    cut=date(2024,1,31)
    items=[Obligation(1,'invoice',1,'1',cut,D('81000000000000.09')),
           Obligation(2,'invoice',2,'2',cut+timedelta(days=7),D('0.02'))]
    s=_schedule(items,{2:D('0.03')},cut,2,0)
    assert s['amounts']==[D('81000000000000.09'),D('0')]
    assert s['unused']==D('0.01')
    assert s['net']==D('81000000000000.08')


def test_dated_cash_movements_include_boundary_and_repeat_weekly(client,seed_accounts):
    import json
    journal(client,seed_accounts,'2024-01-01','1000','3200','500')
    movements=[['2024-02-01','payment','payroll','125.25'],['2024-02-07','receipt','operations','50.10'],
               ['2024-02-08','payment','tax','75'],['2024-02-14','receipt','owner','200.01']]
    data=forecast(client,weeks=2,other_receipts='10',other_payments='5',dated_flows=json.dumps(movements))
    assert cells(data,'total-receipts')==['60.10','210.01']
    assert cells(data,'total-payments')==['130.25','80.00']
    assert cells(data,'closing-cash')==['429.85','559.86']
    assert [f['week'] for f in data['dated_flows']]==[1,1,2,2]
    assert [f['amount'] for f in data['dated_flows']]==['125.25','50.10','75.00','200.01']
    assert cells(data,'dated:4')==['0.00','200.01']
    params={'as_of_date':CUT,'weeks':2,'dated_flows':json.dumps(movements)}
    r=client.get(PATH+'/csv',params=params);assert r.status_code==200,r.text
    rows=list(csv.reader(StringIO(r.text.lstrip('\ufeff'))))
    assert next(r for r in rows if len(r)>1 and '2024-02-14' in r[1] and 'Owner' in r[1])[2:]==['0.00','200.01']
    r=client.get(PATH+'/xlsx',params=params);assert r.status_code==200,r.text
    assert any('2024-02-01' in str(r[1]) and 'Payroll' in str(r[1]) and r[2]==125.25 for r in load_workbook(BytesIO(r.content)).active.values)
    r=client.get(PATH+'/pdf',params=params);assert r.status_code==200,r.text
    assert r.content.startswith(b'%PDF')


@pytest.mark.parametrize('flows',[
    '{','{}','[{}]','[["2024-02-01","payment","tax",1]]',
    '[["2024-02-01","payment","tax","0"]]',
    '[["2024-02-01","payment","tax","1.001"]]',
    '[["2024-02-01","payment","tax","-1"]]',
    '[["2024-02-01","payment","tax","1e2"]]',
    '[["2024-02-01","refund","tax","1"]]',
    '[["2024-02-01","payment","unknown","1"]]',
    '[["2024-01-31","payment","tax","1"]]',
    '[["2024-02-15","payment","tax","1"]]',
    '[["2024-02-30","payment","tax","1"]]',
    '[["2024-2-01","payment","tax","1"]]',
    '[["2024-02-01","payment","tax","1"],["2024-02-01","payment","tax","01.00"]]',
    '['+','.join('["2024-02-01","payment","tax","'+str(i)+'"]' for i in range(1,18))+']',
])
def test_dated_cash_movement_validation(client,seed_accounts,flows):
    r=client.get(PATH,params={'as_of_date':CUT,'weeks':2,'dated_flows':flows})
    assert r.status_code==422,r.text


def test_dated_assumptions_never_ignored_in_other_reports(client,seed_accounts):
    for k in ('common-size-bs','budget-outlook'):
        r=client.get('/api/reports/analysis/'+k,params={'dated_flows':'[]'})
        assert r.status_code==422


def test_parent_billing_uses_parent_credit_and_party_group(client,seed_accounts,parties,db_session):
    c,v=parties
    sub=Customer(name='Sub billed with parent',is_active=True,parent_customer_id=c.id,bill_with_parent=True)
    db_session.add(sub);db_session.commit()
    document(client,'invoices',sub,250,'2024-02-03')
    payment(client,'payments',c,50,deposit_to_account_id=seed_accounts['1000'].id)
    data=forecast(client,view='detail')
    assert data['reconciled']
    assert cells(data,f'receivables:party:{c.id}')==['200.00','0.00','0.00','0.00']
    assert data['source_items']['receivables'][0]['party_id']==c.id
    assert data['source_items']['receivables'][0]['credit_offset']=='50.00'


def test_source_appendix_keeps_exact_amounts_text_ids_and_safe_names(client,seed_accounts,parties,db_session):
    c,v=parties
    c.name='=FORMULA()';v.name='  @unsafe';db_session.commit()
    journal(client,seed_accounts,'2024-01-01','1000','3200','600.12')
    inv=document(client,'invoices',c,125.25,'2024-02-03')
    bill=document(client,'bills',v,50.11,'2024-02-25')
    data=forecast(client,weeks=2,view='detail')
    assert data['source_items']['receivables'][0]['party_name']=='=FORMULA()'
    params={'as_of_date':CUT,'weeks':2,'view':'detail'}
    r=client.get(PATH+'/csv',params=params);assert r.status_code==200,r.text
    rows=list(csv.reader(StringIO(r.text.lstrip('\ufeff'))))
    assert ['Opening bank evidence'] in rows and ['Control reconciliation'] in rows
    assert ['Receivable evidence'] in rows and ['Payable evidence'] in rows
    ri=rows[rows.index(['Receivable evidence'])+2]
    assert ri[:4]==[str(c.id),"'=FORMULA()",'invoice',str(inv['id'])]
    assert ri[7:]==['125.25','0.00','125.25','1']
    pi=rows[rows.index(['Payable evidence'])+2]
    assert pi[1]=="'  @unsafe" and pi[3]==str(bill['id']) and pi[-1]=='Beyond horizon'
    r=client.get(PATH+'/xlsx',params=params);assert r.status_code==200,r.text
    wb=load_workbook(BytesIO(r.content));ws=wb['Receivable evidence']
    assert ws['A2'].value==str(c.id) and ws['B2'].value=='=FORMULA()' and ws['B2'].data_type=='s'
    assert ws['H2'].value==125.25 and ws['J2'].value==125.25
    assert wb['Payable evidence']['K2'].value=='Beyond horizon'
    assert wb['Control reconciliation']['B2'].value==125.25
    assert wb['Control reconciliation']['C2'].value==50.11
    assert wb['Opening bank evidence'].max_row>=2
    r=client.get(PATH+'/pdf',params=params);assert r.status_code==200,r.text
    sections=pdf_sections(data)
    assert [x['title'] for x in sections[-2:]]==['Opening bank evidence','Control reconciliation']
    r=client.get(PATH+'/print',params=params);assert r.status_code==200,r.text
    assert 'Opening bank evidence' in r.text and 'Control reconciliation' in r.text


def test_long_forecast_splits_pdf_periods_and_maintains_totals(client,seed_accounts):
    data=forecast(client,weeks=26,other_receipts='1.01')
    assert data['ending_cash']=='26.26'
    sections=pdf_sections(data)
    assert [len(s['columns']) for s in sections[:4]]==[9,9,9,3]
    r=client.get(PATH+'/pdf',params={'as_of_date':CUT,'weeks':26,'other_receipts':'1.01'})
    assert r.status_code==200 and r.content.startswith(b'%PDF'),r.text


def test_foreign_documents_use_booked_home_rates_and_real_credit_memos(client,seed_accounts,parties):
    c,v=parties
    document(client,'invoices',c,850,'2024-02-03',currency='EUR',exchange_rate='1.10')
    document(client,'bills',v,1000,'2024-02-03',currency='EUR',exchange_rate='1.10')
    r=client.post('/api/credit-memos',json={'customer_id':c.id,'date':'2024-01-15',
        'lines':[{'description':'Allowance','quantity':1,'rate':35}]})
    assert r.status_code==201,r.text
    r=client.post('/api/vendor-credits',json={'vendor_id':v.id,'date':'2024-01-15',
        'lines':[{'description':'Allowance','quantity':1,'rate':50}]})
    assert r.status_code==201,r.text
    data=forecast(client,view='detail')
    assert data['reconciled'] and data['currency']=='USD'
    assert data['reconciliation']['receivables']['gross']=='935.00'
    assert data['reconciliation']['payables']['gross']=='1100.00'
    assert cells(data,'open-receivables')==['900.00','0.00','0.00','0.00']
    assert cells(data,'open-payables')==['1050.00','0.00','0.00','0.00']
    assert data['ending_cash']=='-150.00'

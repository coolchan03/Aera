"""Independent expected-value tests for the native analysis report and budgets."""
import csv
import io
from decimal import Decimal
from datetime import date

import pytest
from openpyxl import load_workbook
from sqlalchemy import func

from app.models.accounts import Account, AccountType
from app.models.budgets import Budget
from app.models.contacts import Vendor
from app.models.settings import Settings
from app.models.transactions import Transaction, TransactionLine
from app.services.a1_analysis_exports import workbook, pdf_sections

D = Decimal
BASE = '/api/reports/analysis/'


def get(client, kind, **params):
    r = client.get(BASE+kind, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def journal(client, accounts, day, debit, credit, amount, **extra):
    r = client.post('/api/journal', json={'date':day, 'description':'Synthetic analysis fixture',
        'lines':[{'account_id':accounts[debit].id,'debit':str(amount),'credit':'0'},
                 {'account_id':accounts[credit].id,'debit':'0','credit':str(amount)}], **extra})
    assert r.status_code in (200, 201), r.text
    return r.json()


def post_budget(client, accounts, entries, year=2024):
    r = client.post('/api/budgets/bulk', json=[{'account_id':accounts[number].id,
        'year':year,'month':month,'amount':amount} for number,month,amount in entries])
    assert r.status_code == 200, r.text
    return r


def find(data, number):
    return next(r for r in data['rows'] if r['account_number'] == number)


def total(data, key):
    return next(r for r in data['rows'] if r['key'] == key)


def test_common_size_nonconsecutive_pl_native_totals(client, seed_accounts):
    a=seed_accounts
    journal(client,a,'2022-01-01','1000','4000','400.00')
    journal(client,a,'2022-01-02','6000','1000','100.00')
    journal(client,a,'2023-01-01','1000','4000','999.00')
    journal(client,a,'2024-01-01','1000','4000','1000.00')
    journal(client,a,'2024-01-02','5000','1000','200.00')
    journal(client,a,'2024-01-03','6000','1000','150.00')
    data=get(client,'common-size-pl',years='2024,2022',basis='accrual')
    assert [p['denominator'] for p in data['periods']]==['1000.00','400.00']
    assert find(data,'4000')['cells']==['1000.00','100.00','400.00','100.00']
    assert find(data,'5000')['cells']==['200.00','20.00','0.00','0.00']
    assert find(data,'6000')['cells']==['150.00','15.00','100.00','25.00']
    assert total(data,'total:net_income')['cells']==['650.00','65.00','300.00','75.00']
    assert len(data['columns'])==4 and '2023' not in data['period']
    for idx,y in enumerate((2024,2022)):
        native=client.get('/api/reports/profit-loss',params={'start_date':f'{y}-01-01','end_date':f'{y}-12-31','basis':'accrual'}).json()
        assert D(total(data,'total:net_income')['cells'][idx*2])==D(str(native['net_income']))


def test_common_size_all_income_denominator_and_negative_contra(client, seed_accounts, db_session):
    a=seed_accounts
    other=Account(account_number='A1-OTHER', name='Other proceeds', account_type=AccountType.INCOME, detail_type='other_income')
    contra=Account(account_number='A1-CONTRA', name='Sales returns', account_type=AccountType.INCOME)
    db_session.add_all([other,contra]);db_session.commit();a.update({'other':other,'contra':contra})
    journal(client,a,'2024-01-01','1000','4000','1000')
    journal(client,a,'2024-02-01','1000','other','250')
    journal(client,a,'2024-02-02','contra','1000','250')
    data=get(client,'common-size-pl',years='2024')
    assert data['periods'][0]['denominator']=='1000.00'
    assert find(data,'A1-OTHER')['cells']==['250.00','25.00']
    assert find(data,'A1-CONTRA')['cells']==['-250.00','-25.00']
    assert total(data,'total:total_income')['cells']==['1000.00','100.00']


@pytest.mark.parametrize('negative',[False,True])
def test_nonpositive_denominator_null_percent(client,seed_accounts,negative):
    journal(client,seed_accounts,'2024-01-01','6000','1000','10')
    if negative:
        journal(client,seed_accounts,'2024-01-02','4000','1000','5')
    data=get(client,'common-size-pl',years='2024')
    assert all(r['cells'][1] is None for r in data['rows'])
    assert find(data,'6000')['cells']==['10.00',None]
    assert data['periods'][0]['warning']


def test_balance_sheet_stock_denominators_and_ratios(client, seed_accounts):
    a=seed_accounts
    journal(client,a,'2022-01-01','1000','3200','1000')
    journal(client,a,'2023-01-01','1500','1000','400')
    journal(client,a,'2024-01-01','1000','2100','200')
    journal(client,a,'2024-01-02','1000','4000','100')
    data=get(client,'common-size-bs',years='2024,2022',basis='accrual')
    assert [p['denominator'] for p in data['periods']]==['1300.00','1000.00']
    assert find(data,'1000')['cells']==['900.00','69.23','1000.00','100.00']
    assert find(data,'1500')['cells']==['400.00','30.77','0.00','0.00']
    assert total(data,'total:total_assets')['cells']==['1300.00','100.00','1000.00','100.00']
    assert total(data,'total:liabilities_equity')['cells']==['1300.00','100.00','1000.00','100.00']
    assert data['ratios'][0]['values']==['4.50',None]
    assert data['ratios'][1]['values']==['15.38','0.00']
    assert find(data,'3200')['cells']==['1000.00','76.92','1000.00','100.00']
    computed=next(r for r in data['rows'] if r['kind']=='computed' and r['key'].endswith(':net_income'))
    assert computed['account_id'] is None and computed['cells']==['100.00','7.69','0.00','0.00']


def test_computed_prior_years_not_conflated_with_gl_retained_earnings(client, seed_accounts):
    a=seed_accounts
    journal(client,a,'2022-01-01','1000','4000','300')
    journal(client,a,'2024-01-01','1000','3200','700')
    data=get(client,'common-size-bs',years='2024,2022')
    prior=next(r for r in data['rows'] if r['key'].endswith(':retained_earnings'))
    assert prior['kind']=='computed' and prior['account_id'] is None
    assert prior['cells']==['300.00','30.00','0.00','0.00']
    assert find(data,'3200')['cells']==['700.00','70.00','0.00','0.00']


def test_native_cash_vs_accrual_invoice_and_partial_payment(client, seed_accounts, seed_customer):
    from tests.test_cash_basis import _invoice, _payment
    inv=_invoice(client,seed_customer.id,'2024-01-10',[{'rate':1000}])
    _payment(client,seed_customer.id,'2024-02-15',400,[(inv['id'],400)])
    for basis,expected in [('cash','400.00'),('accrual','1000.00')]:
        pl=get(client,'common-size-pl',years='2024',basis=basis)
        assert find(pl,'4000')['cells']==[expected,'100.00']
        bs=get(client,'common-size-bs',as_of_date='2024-02-29',basis=basis)
        assert total(bs,'total:total_assets')['cells'][0]==expected
        budget=get(client,'budget-outlook',year=2024,through_month=2,basis=basis,view='monthly')
        assert find(budget,'4000')['cells'][0:6]==(['0.00',None,None,'400.00',None,None] if basis=='cash' else ['1000.00',None,None,'0.00',None,None])
        assert find(budget,'4000')['cells'][6] is None


def test_unposted_estimate_and_po_not_in_actuals(client, seed_accounts, seed_customer, db_session):
    vendor=Vendor(name='Synthetic Supplier');db_session.add(vendor);db_session.commit()
    r=client.post('/api/estimates',json={'customer_id':seed_customer.id,'date':'2024-02-01','lines':[{'description':'Estimate only','quantity':1,'rate':2500}]})
    assert r.status_code==201,r.text
    r=client.post('/api/purchase-orders',json={'vendor_id':vendor.id,'date':'2024-02-01','lines':[{'description':'PO only','quantity':1,'rate':500}]})
    assert r.status_code==201,r.text
    assert db_session.query(func.count(Transaction.id)).scalar()==0
    for basis in ('cash','accrual'):
        data=get(client,'common-size-pl',years='2024',basis=basis)
        assert total(data,'total:net_income')['cells']==['0.00',None]
        data=get(client,'budget-outlook',year=2024,through_month=2,basis=basis)
        assert data['account_count']==0
        assert total(data,'net-income')['cells']==['0.00',None,None,None,None,'0']


def test_budget_complete_plan_favorable_variance_and_outlook(client, seed_accounts, db_session):
    a=seed_accounts
    post_budget(client,a,[(n,m,x) for n,x in [('4000','1000.00'),('5000','300.00'),('6000','200.00')] for m in range(1,13)])
    journal(client,a,'2024-01-01','1000','4000','1200')
    journal(client,a,'2024-01-02','5000','1000','250')
    journal(client,a,'2024-01-03','6000','1000','300')
    journal(client,a,'2024-12-01','1000','4000','99999') # outside the cutoff
    counts=(db_session.query(func.count(Transaction.id)).scalar(),db_session.query(func.count(Budget.id)).scalar())
    data=get(client,'budget-outlook',year=2024,through_month=1,basis='accrual')
    assert data['missing_plan_cells']==0
    assert find(data,'4000')['cells']==['1200.00','1000.00','200.00','12000.00','12200.00','0']
    assert find(data,'5000')['cells']==['250.00','300.00','50.00','3600.00','3550.00','0']
    assert find(data,'6000')['cells']==['300.00','200.00','-100.00','2400.00','2500.00','0']
    assert total(data,'net-income')['cells']==['650.00','500.00','150.00','6000.00','6150.00','0']
    monthly=get(client,'budget-outlook',year=2024,through_month=1,view='monthly')
    assert len(monthly['columns'])==36
    assert total(monthly,'net-income')['cells'][:6]==['650.00','500.00','150.00',None,'500.00',None]
    assert total(monthly,'net-income')['cells'][-3:]==[None,'500.00',None]
    assert counts==(db_session.query(func.count(Transaction.id)).scalar(),db_session.query(func.count(Budget.id)).scalar())


def test_budget_missing_is_not_zero_and_actual_only_account_included(client,seed_accounts):
    a=seed_accounts
    post_budget(client,a,[('4000',m,'0') for m in range(1,13)]+[('6000',1,'100')])
    journal(client,a,'2024-01-01','1000','4000','50')
    journal(client,a,'2024-01-02','5000','1000','20')
    data=get(client,'budget-outlook',year=2024,through_month=1)
    assert data['account_count']==3 and data['missing_plan_cells']==23
    assert find(data,'4000')['cells']==['50.00','0.00','50.00','0.00','50.00','0']
    assert find(data,'5000')['cells']==['20.00',None,None,None,None,'12']
    assert find(data,'6000')['cells']==['0.00','100.00','100.00',None,None,'11']
    assert total(data,'net-income')['cells']==['30.00',None,None,None,None,'23']
    # When all actual months have ended, actual-only outlook is the actual
    # result, but full-year plan and variance are still unknown.
    year=get(client,'budget-outlook',year=2024,through_month=12)
    assert total(year,'net-income')['cells']==['30.00',None,None,None,'30.00','23']


def test_budget_plan_only_month_zero_and_exact_cent_totals(client,seed_accounts):
    a=seed_accounts
    post_budget(client,a,[('4000',m,'0.10') for m in range(1,13)]+[('6000',m,'0.01') for m in range(1,13)])
    journal(client,a,'2024-01-01','1000','4000','999')
    data=get(client,'budget-outlook',year=2024,through_month=0)
    assert total(data,'net-income')['cells']==['0.00','0.00','0.00','1.08','1.08','0']


def test_adjusting_filter_and_company_default(client, seed_accounts, db_session):
    a=seed_accounts
    journal(client,a,'2024-01-01','1000','4000','100')
    journal(client,a,'2024-01-02','6000','1000','50',is_adjusting=True)
    setting=db_session.query(Settings).filter_by(key='report_basis').first()
    if setting:setting.value='cash'
    else:db_session.add(Settings(key='report_basis',value='cash'))
    db_session.commit()
    data=get(client,'common-size-pl',years='2024',exclude_adjusting='true')
    assert data['basis']=='cash' and total(data,'total:net_income')['cells']==['100.00','100.00']
    assert get(client,'budget-outlook',year=2024,through_month=1,exclude_adjusting='true')['basis']=='cash'
    assert total(get(client,'budget-outlook',year=2024,through_month=1),'net-income')['cells'][0]=='50.00'


@pytest.mark.parametrize('kind,params',[
    ('common-size-pl',{'years':'2022,2022'}),('common-size-pl',{'years':'2022,,2024'}),
    ('common-size-pl',{'years':'1899'}),('common-size-pl',{'years':','.join(str(y) for y in range(2020,2033))}),
    ('common-size-pl',{'years':'2024','start_date':'2024-01-01'}),
    ('common-size-pl',{'start_date':'2024-02-01','end_date':'2024-01-01'}),
    ('common-size-pl',{'start_date':'2024-01-01'}),('common-size-bs',{'start_date':'2024-01-01'}),
    ('common-size-bs',{'as_of_date':'2024-12-31','exclude_adjusting':True}),
    ('common-size-bs',{'years':'2024','basis':'wrong'}),('common-size-pl',{'years':'2024','year':2024}),
    ('budget-outlook',{'year':2024}),('budget-outlook',{'year':2024,'through_month':13}),
    ('budget-outlook',{'year':2024,'through_month':1,'years':'2024'}),
])
def test_reject_invalid_filters(client,kind,params):
    assert client.get(BASE+kind,params=params).status_code==422


@pytest.mark.parametrize('bad',[{'month':0},{'month':13},{'year':1899},{'year':2200},{'year':True},
    {'amount':'1.001'},{'amount':'NaN'},{'amount':'Infinity'},{'amount':'10000000000000.00'},
    {'amount':True},{'account_id':999999999999},{'account_id':0}])
def test_budget_batch_rejects_invalid_without_partial_write(client,seed_accounts,db_session,bad):
    valid={'account_id':seed_accounts['4000'].id,'year':2024,'month':1,'amount':'10.00'}
    invalid={**valid,'month':2,**bad}
    r=client.post('/api/budgets/bulk',json=[valid,invalid]);assert r.status_code==422,r.text
    assert db_session.query(Budget).count()==0


def test_budget_explicit_zero_duplicate_and_wrong_account(client,seed_accounts,db_session):
    a=seed_accounts
    x={'account_id':a['4000'].id,'year':2024,'month':1,'amount':'12.00'}
    assert client.post('/api/budgets',json=x).status_code==201
    assert client.post('/api/budgets/bulk',json=[{**x,'amount':'0.00'}]).status_code==200
    assert client.post('/api/budgets/bulk',json=[x,x]).status_code==422
    assert client.post('/api/budgets',json={**x,'account_id':a['1000'].id}).status_code==422
    data=client.get('/api/budgets?year=2024').json()
    assert len(data)==1 and D(data[0]['amount'])==0


def test_legacy_invalid_budget_month_refused(client,seed_accounts,db_session):
    db_session.add(Budget(account_id=seed_accounts['4000'].id,year=2024,month=13,amount=D('12')));db_session.commit()
    r=client.get(BASE+'budget-outlook',params={'year':2024,'through_month':1})
    assert r.status_code==422 and 'legacy budget' in r.json()['detail']


def test_csv_excel_pdf_print_parity_and_text_safety(client,seed_accounts,db_session,monkeypatch):
    a=seed_accounts
    weird=Account(account_number='00007',name=' =HYPERLINK("https://example.invalid")',account_type=AccountType.INCOME)
    db_session.add(weird);db_session.commit();a['weird']=weird
    journal(client,a,'2024-01-01','1000','weird','100.10')
    journal(client,a,'2024-01-02','6000','1000','25.05')
    q={'years':'2024,2022','basis':'accrual'}
    data=get(client,'common-size-pl',**q)
    csv_r=client.get(BASE+'common-size-pl/csv',params=q)
    assert csv_r.status_code==200,csv_r.text
    rows=list(csv.reader(io.StringIO(csv_r.text.lstrip('\ufeff'))))
    r=next(r for r in rows if r and r[0]=='00007')
    assert r[1].startswith("' ") and r[2:]==['100.10','100.00%','0.00','']
    xl=client.get(BASE+'common-size-pl/xlsx',params=q)
    assert xl.status_code==200 and 'spreadsheetml' in xl.headers['content-type']
    book=load_workbook(io.BytesIO(xl.content));ws=book.active
    r=next(r for r in ws.iter_rows() if r[0].value=='00007')
    assert r[0].data_type=='s' and r[1].data_type=='s'
    assert D(str(r[2].value))==D('100.10') and r[3].value==1 and r[3].number_format=='0.00%'
    assert r[5].value is None and ws.freeze_panes=='C6'
    assert len(book['Report notes']['A'])>=3
    sections=[]
    def fake_pdf(value,settings,landscape=False):
        sections.extend(value);assert landscape;return b'%PDF-1.4 test'
    monkeypatch.setattr('app.services.pdf_service.generate_report_pdf',fake_pdf)
    pdf=client.get(BASE+'common-size-pl/pdf',params=q)
    assert pdf.status_code==200 and pdf.content.startswith(b'%PDF')
    assert next(r for r in sections[0]['rows'] if '00007' in r['cells'][0])['cells'][1:]==['$100.10','100.00%','$0.00','']
    assert 'not positive' in sections[0]['note']
    monkeypatch.undo()
    page=client.get(BASE+'common-size-pl/print',params=q)
    assert page.status_code==200 and 'text/html' in page.headers['content-type']
    assert 'Common Size' in page.text and 'window.print' in page.text
    assert '&quot;' in page.text or '&#34;' in page.text


def test_monthly_pdf_groups_and_excel_exact_values(client,seed_accounts):
    post_budget(client,seed_accounts,[('4000',m,'100.01') for m in range(1,13)])
    data=get(client,'budget-outlook',year=2024,through_month=1,view='monthly')
    sections=pdf_sections(data)
    assert len(sections)==6
    for i,s in enumerate(sections):
        assert len(s['columns'])==7
        assert s['columns'][1]==data['columns'][i*6]['label']
    assert sections[-1]['rows'][-1]['cells'][1:]==['','$100.01','','','$100.01','']
    # Workbook renderer keeps values that exceed Excel's numeric precision as text.
    report={'title':'Test','period':'2024','columns':[{'label':'Actual','kind':'money'}],
            'notes':[],'rows':[{'kind':'account','account_number':'001','label':'=formula','cells':['10000000000000.01']}]}
    b=load_workbook(io.BytesIO(workbook(report,'Company')))
    assert b.active['C6'].value=='10000000000000.01' and b.active['B6'].data_type=='s'
    assert any('exceed Excel precision' in str(c.value) for c in b['Report notes']['A'])


def test_exact_large_ledger_sums_preserve_cents(client, seed_accounts, db_session):
    a = seed_accounts
    # Nine individually representable Numeric(15, 2) source lines. Their
    # sum exceeds the magnitude where binary double precision retains cents.
    # Seed balanced journals directly to isolate the authoritative report
    # reading, not the legacy transaction posting API's amount limits.
    for i in range(9):
        tx = Transaction(date=date(2024, 1, i+1), description='Large synthetic sale')
        db_session.add(tx); db_session.flush()
        db_session.add_all([
            TransactionLine(transaction_id=tx.id, account_id=a['1000'].id,
                            debit=D('9000000000000.01'), credit=D('0')),
            TransactionLine(transaction_id=tx.id, account_id=a['4000'].id,
                            debit=D('0'), credit=D('9000000000000.01')),
        ])
    db_session.commit()
    journal(client, a, '2024-01-10', '6000', '1000', '0.02')
    pl = get(client, 'common-size-pl', years='2024')
    assert find(pl, '4000')['cells'][0] == '81000000000000.09'
    assert total(pl, 'total:net_income')['cells'][0] == '81000000000000.07'
    bs = get(client, 'common-size-bs', years='2024')
    assert total(bs, 'total:total_assets')['cells'][0] == '81000000000000.07'
    assert total(bs, 'total:liabilities_equity')['cells'][0] == '81000000000000.07'
    assert total(bs, 'total:total_current_assets')['cells'][0] == '81000000000000.07'
    budget = get(client, 'budget-outlook', year=2024, through_month=1)
    assert total(budget, 'net-income')['cells'][0] == '81000000000000.07'


def test_quarterly_outlook_compares_only_elapsed_months(client, seed_accounts):
    a = seed_accounts
    post_budget(client, a, [('4000',m,'1000') for m in range(1,13)] +
                [('6000',m,'300') for m in range(1,13)])
    journal(client,a,'2024-01-01','1000','4000','1250')
    journal(client,a,'2024-02-01','6000','1000','450')
    journal(client,a,'2024-03-01','1000','4000','999')  # excluded from elapsed actuals
    data = get(client, 'budget-outlook', year=2024, through_month=2, view='quarterly')
    assert len(data['columns']) == 20
    net = total(data,'net-income')['cells']
    assert net[:5] == ['800.00','1400.00','-600.00','2100.00','1500.00']
    assert net[5:10] == [None,None,None,'2100.00','2100.00']
    assert find(data,'6000')['cells'][:5] == ['450.00','600.00','150.00','900.00','750.00']
    assert len(pdf_sections(data))==4 and all(len(s['columns'])==6 for s in pdf_sections(data))


def test_quarterly_missing_future_plan_prevents_projection(client, seed_accounts):
    post_budget(client,seed_accounts,[('4000',1,'100'),('4000',2,'100')])
    journal(client,seed_accounts,'2024-01-01','1000','4000','140')
    data = get(client,'budget-outlook',year=2024,through_month=2,view='quarterly')
    assert total(data,'net-income')['cells'][:5] == ['140.00','200.00','-60.00',None,None]
    assert total(data,'net-income')['cells'][5:10] == [None,None,None,None,None]


SEED = '/api/budgets/seed/'


def seed_preview(client, **kwargs):
    body = {'source':'budget','source_year':2023,'target_year':2024,'adjust_percent':'0',**kwargs}
    res = client.post(SEED+'preview', json=body)
    assert res.status_code == 200, res.text
    return body, res.json()


def test_fill_missing_budget_from_prior_year_with_exact_growth_and_zero(client, seed_accounts, db_session):
    a = seed_accounts
    post_budget(client,a,[('4000',1,'100.01'),('4000',2,'0'),('6000',1,'20.05'),('6000',3,'-3.55')],2023)
    post_budget(client,a,[('4000',1,'0')],2024)
    count = db_session.query(Budget).count()
    body, preview = seed_preview(client, adjust_percent='10.25')
    assert preview['insert_count']==3 and preview['existing_count']==1
    assert db_session.query(Budget).count()==count
    amounts={(r['account_number'],r['month']):r for r in preview['rows']}
    assert amounts['4000',1]['existing_amount']=='0.00' and amounts['4000',1]['action']=='skip-existing'
    assert amounts['4000',2]['proposed_amount']=='0.00'
    assert amounts['6000',1]['proposed_amount']=='22.11'
    assert amounts['6000',3]['proposed_amount']=='-3.91'
    apply=client.post(SEED+'apply',json={**body,'review_token':preview['review_token']})
    assert apply.status_code==200 and apply.json()=={'inserted':3,'preserved':1}
    result={(r['account_id'],r['month']):D(r['amount']) for r in client.get('/api/budgets?year=2024').json()}
    assert result=={(a['4000'].id,1):D('0'),(a['4000'].id,2):D('0'),(a['6000'].id,1):D('22.11'),(a['6000'].id,3):D('-3.91')}
    assert db_session.query(Transaction).count()==0
    assert client.post(SEED+'apply',json={**body,'review_token':preview['review_token']}).status_code==409
    _, again=seed_preview(client,adjust_percent='10.25')
    assert again['insert_count']==0 and again['existing_count']==4


@pytest.mark.parametrize('change',['source','target'])
def test_budget_seed_stale_review_refused_atomically(client,seed_accounts,db_session,change):
    a=seed_accounts
    post_budget(client,a,[('4000',1,'100'),('4000',2,'200')],2023)
    body,preview=seed_preview(client)
    post_budget(client,a,[('4000',1,'33')],2023 if change=='source' else 2024)
    r=client.post(SEED+'apply',json={**body,'review_token':preview['review_token']})
    assert r.status_code==409,r.text
    target=client.get('/api/budgets?year=2024').json()
    assert len(target)==(1 if change=='target' else 0)
    if target:assert D(target[0]['amount'])==33


def test_budget_seed_uses_native_cash_actuals_and_excludes_adjusting(client,seed_accounts,seed_customer,db_session):
    from tests.test_cash_basis import _invoice,_payment
    inv=_invoice(client,seed_customer.id,'2023-01-10',[{'rate':1000}])
    _payment(client,seed_customer.id,'2023-02-15',400,[(inv['id'],400)])
    journal(client,seed_accounts,'2023-02-16','6000','1000','10',is_adjusting=True)
    for basis,expected in [('cash',('0.00','400.00')),('accrual',('1000.00','0.00'))]:
        body,preview=seed_preview(client,source='actual',basis=basis,exclude_adjusting=True)
        assert preview['basis']==basis and preview['insert_count']==12
        rows=preview['rows'];assert {r['account_number'] for r in rows}=={'4000'}
        assert tuple(r['proposed_amount'] for r in rows[:2])==expected
        assert all(r['proposed_amount']=='0.00' for r in rows[2:])
    assert db_session.query(Budget).count()==0


def test_budget_seed_inactive_sources_skipped(client, seed_accounts, db_session):
    a=seed_accounts
    post_budget(client,a,[('4000',1,'100'),('6000',1,'200')],2023)
    a['6000'].is_active=False;db_session.commit()
    _,preview=seed_preview(client)
    assert preview['insert_count']==1 and preview['rows'][0]['account_number']=='4000'
    assert any('inactive' in w for w in preview['warnings'])


@pytest.mark.parametrize('overrides',[{'source_year':2024},{'source_year':True},{'source':'actual','source_year':date.today().year},
    {'adjust_percent':'1.001'},{'adjust_percent':'1000.01'},{'adjust_percent':'-100.01'},{'adjust_percent':True},
    {'basis':'cash'},{'exclude_adjusting':True}])
def test_budget_seed_refuses_bad_requests(client,overrides):
    body={'source':'budget','source_year':2023,'target_year':2024,'adjust_percent':'0',**overrides}
    assert client.post(SEED+'preview',json=body).status_code==422


def test_budget_seed_overflow_refused(client,seed_accounts):
    post_budget(client,seed_accounts,[('4000',1,'9999999999999.99')],2023)
    r=client.post(SEED+'preview',json={'source':'budget','source_year':2023,'target_year':2024,'adjust_percent':'1'})
    assert r.status_code==422 and 'monetary range' in r.json()['detail']


def test_real_pdf_generation_preserves_quarters_and_notes(client,seed_accounts):
    from pypdf import PdfReader
    post_budget(client,seed_accounts,[('4000',m,'1000.01') for m in range(1,13)])
    journal(client,seed_accounts,'2024-01-10','1000','4000','1200.25')
    pdf=client.get(BASE+'budget-outlook/pdf',params={'year':2024,'through_month':1,'view':'quarterly'})
    assert pdf.status_code==200 and pdf.content.startswith(b'%PDF')
    reader=PdfReader(io.BytesIO(pdf.content))
    assert len(reader.pages)>=4
    text=' '.join(page.extract_text() or '' for page in reader.pages)
    assert '1,200.25' in text and '3,000.03' in text
    for quarter in range(1,5):assert f'Q{quarter}' in text
    assert 'Calendar-year' in text
    assert all(float(page.mediabox.width)>float(page.mediabox.height) for page in reader.pages)


def test_budget_amount_required_not_silent_zero(client, seed_accounts, db_session):
    r=client.post('/api/budgets',json={'account_id':seed_accounts['4000'].id,'year':2024,'month':1})
    assert r.status_code==422
    assert db_session.query(Budget).count()==0


def test_budget_seed_concurrent_review_preserves_first_insert(file_client,file_accounts,file_db):
    # Runs on its own file database with a connection per thread, so the two
    # applies really commit concurrently (see the file_client fixture).
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    client=file_client
    a=file_accounts
    post_budget(client,a,[('4000',m,'12.34') for m in range(1,13)],2023)
    body,preview=seed_preview(client)
    request={**body,'review_token':preview['review_token']}
    barrier=Barrier(2)
    def apply():
        barrier.wait(timeout=10)
        return client.post(SEED+'apply',json=request).status_code
    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes=sorted(f.result(timeout=15) for f in [workers.submit(apply),workers.submit(apply)])
    assert outcomes==[200,409]
    with file_db() as db:
        rows=db.query(Budget).filter_by(year=2024).all()
        assert len(rows)==12 and all(r.amount==D('12.34') for r in rows)


@pytest.mark.parametrize('extension',['','/csv','/xlsx','/pdf','/print'])
def test_analysis_refuses_unknown_and_duplicate_filters_on_every_output(client,extension):
    path=BASE+'common-size-pl'+extension
    assert client.get(path,params={'years':'2024','typo_basis':'cash'}).status_code==422
    assert client.get(path,params=[('years','2024'),('basis','cash'),('basis','accrual')]).status_code==422

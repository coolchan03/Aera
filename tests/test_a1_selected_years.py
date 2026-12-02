"""Integrated report tests using recovered annual report fixtures."""
import pytest
from app.services.ledger_exports import rows_of
from tests.test_pl_year_columns import annual_books, _get, _sales, PL  # noqa: F401
from tests.test_cash_basis_reports import pdf_sections_fixture  # noqa: F401

@pytest.mark.parametrize(('basis','amounts','total'), [('accrual',[0,600,0],600), ('cash',[275,0,125],400)])
def test_nonconsecutive_selected_years(client, annual_books, basis, amounts, total):
    p=dict(columns='selected_years',years='2025,2022,2024',basis=basis,start_date='2023-01-01',end_date='2023-12-31')
    report=_get(client,PL,**p).json()
    assert report['selected_years']==['2025','2022','2024']
    assert report['start_date']=='2022-01-01'
    assert report['end_date']=='2025-12-31'
    assert report['total_label']=='Total (selected)'
    assert _sales(report)['amounts']==amounts
    assert _sales(report)['total']==total
    assert report['total_net_income']==total
    assert [c['net_income'] for c in report['columns']]==amounts
    for col,amount in zip(report['columns'],amounts):
        detail=_get(client,'/api/reports/account-transactions',account_id=annual_books['sales_id'],start_date=col['start_date'],end_date=col['end_date'],basis=basis).json()
        assert detail['period_net']==amount
    csv=_get(client,PL+'/csv',**p).text.lstrip('\ufeff')
    assert 'Selected calendar years:' in csv
    rows=rows_of(csv)
    assert rows[0][-4:]==['2025','2022','2024','Total (selected)']
    sales=next(row for row in rows[1:] if row[1]=='4000')
    assert float(sales[-1])==total
    long_rows=rows_of(_get(client,PL+'/csv',layout='long',**p).text.lstrip('\ufeff'))
    assert any(row[-2:]==['Total (selected)',f'{total:.2f}'] for row in long_rows)

@pytest.mark.parametrize('years',['','2024,2024','0000','2024,','202','2024.5',','.join(str(y) for y in range(1900,1961))])
def test_invalid_year_selection(client,years):
    assert client.get(PL,params={'columns':'selected_years','years':years}).status_code==422


def test_selected_years_saved_replay(client,annual_books):
    p=dict(columns='selected_years',years='2022,2024',basis='cash')
    response=client.post('/api/saved-reports',json=dict(name='Selected cash years',report_type='profit_loss',parameters=p))
    assert response.status_code==201,response.text
    saved=_get(client,f'/api/saved-reports/{response.json()["id"]}').json()
    assert saved['parameters']==p
    assert _get(client,PL,**saved['parameters']).json()['total_net_income']==125


def test_selected_years_cannot_combine_prior_or_other_grid(client):
    assert client.get(PL,params={'columns':'month','years':'2024'}).status_code==422
    assert client.get(PL,params={'columns':'selected_years','years':'2024','compare':'prior_year'}).status_code==400


def test_selected_years_pdf(client,annual_books,pdf_sections):
    p=dict(columns='selected_years',years='2022,2024',basis='cash')
    response=_get(client,PL+'/pdf',**p)
    assert response.status_code==200
    assert 'selected_years' in response.headers['content-disposition']
    assert pdf_sections
    for section in pdf_sections:
        assert 'Selected calendar years: 2022, 2024' in section['period']
        assert section['columns'] == ['Account','2022','2024','Total (selected)']
    assert any(row['cells'][0] == 'Net Income' and row['cells'][-1].endswith('125.00')
               for section in pdf_sections for row in section['rows'])


def test_single_account_adjusting_filter_ties_to_selected_year(client, seed_accounts, annual_books, db_session):
    # Use the existing ordinary journal endpoint and public adjusting flag.
    r=client.post('/api/journal',json={
        'date':'2024-03-15','description':'Synthetic year-end adjustment',
        'is_adjusting':True,
        'lines':[{'account_id':seed_accounts['1000'].id,'debit':'30.00','credit':'0.00'},
                 {'account_id':annual_books['sales_id'],'debit':'0.00','credit':'30.00'}]})
    assert r.status_code in (200,201),r.text
    query=dict(account_id=annual_books['sales_id'],start_date='2024-01-01',end_date='2024-12-31',basis='accrual')
    include=_get(client,'/api/reports/account-transactions',**query).json()
    exclude=_get(client,'/api/reports/account-transactions',exclude_adjusting=True,**query).json()
    assert include['period_net']==30
    assert exclude['period_net']==0
    assert exclude['exclude_adjusting'] is True
    p=dict(columns='selected_years',years='2024',basis='accrual',exclude_adjusting=True)
    assert _get(client,PL,**p).json()['total_net_income']==0

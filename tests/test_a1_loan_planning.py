"""Independent numeric expectations. No real company data, no ledger writes."""
from decimal import Decimal
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.routes.loan_planning import router

D = Decimal
BASE = {'balance_date':'2024-01-31','beginning_balance':'1200.00','apr_percent':'12','installments':3,'regular_payment':'400.00','payoff_at_maturity':True}

@pytest.fixture
def client():
    app = FastAPI(); app.include_router(router)
    with TestClient(app) as c:
        yield c


def get(client, **changes):
    r = client.post('/api/loan-planning/preview', json={**BASE, **changes})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data['ledger_posted'] is False and data['forecast_only'] is True
    for row in data['rows']:
        assert D(row['opening_balance']) - D(row['principal']) == D(row['closing_balance'])
        assert D(row['principal']) + D(row['interest']) + D(row['fee']) + D(row['escrow']) == D(row['cash_outflow'])
        assert D(row['scheduled_principal']) + D(row['additional_principal']) + D(row['balloon_principal']) == D(row['principal'])
    assert D(data['beginning_balance']) == D(data['ending_balance']) + D(data['totals']['principal'])
    return data


def test_month_end_fixed_compound_and_balloon(client):
    p = get(client)
    assert [r['due_date'] for r in p['rows']] == ['2024-02-29','2024-03-31','2024-04-30']
    assert [r['interest'] for r in p['rows']] == ['12.00','8.12','4.20']
    assert [r['scheduled_principal'] for r in p['rows']] == ['388.00','391.88','395.80']
    assert p['rows'][-1]['balloon_principal'] == '24.32'
    assert p['totals']['cash_outflow'] == '1224.32' and p['ending_balance'] == '0.00'


def test_simple_day_count_and_no_hidden_balloon(client):
    p = get(client, balance_date='2024-01-01', beginning_balance='36500.00', apr_percent='10', method='simple', installments=2, regular_payment='1000', payoff_at_maturity=False)
    assert p['rows'][0]['interest'] == '310.00' # 36500 * 10% * 31/365
    assert p['rows'][0]['closing_balance'] == '35810.00'
    assert p['rows'][1]['interest'] == '284.52' # 35810 * 10% * 29/365
    assert p['ending_balance'] == '35094.52'
    assert p['unclassified_residual'] == '35094.52'
    assert p['rows'][-1]['balloon_principal'] == '0.00'


def test_variable_rate_extra_fee_and_escrow(client):
    p = get(client, beginning_balance='1000', apr_percent='12', regular_payment='200', installments=2,
            rate_changes=[{'period':2,'apr_percent':'24'}],additional_principal=[{'period':1,'amount':'100'}],
            fee_per_payment='5',escrow_per_payment='20',payoff_at_maturity=False)
    first, second = p['rows']
    assert first['principal']=='290.00' and first['interest']=='10.00' and first['cash_outflow']=='325.00'
    assert second['opening_balance']=='710.00' and second['interest']=='14.20' and second['principal']=='185.80'
    assert p['ending_balance']=='524.20' and p['totals']['fee']=='10.00' and p['totals']['escrow']=='40.00'
    assert p['totals']['cash_outflow']=='550.00'


def test_effective_rate_and_annual_payment(client):
    p = get(client, beginning_balance='1000', apr_percent='12', payment_frequency='annual', compounding_frequency='monthly', regular_payment='1500', installments=1)
    assert p['rows'][0]['interest']=='126.83'  # 1000*((1.01)^12-1), rounded
    assert p['rows'][0]['cash_outflow']=='1126.83'


def test_auto_payment_and_cent_rounding(client):
    p = get(client, beginning_balance='10000', apr_percent='6', installments=12, regular_payment=None)
    assert p['regular_payment']=='860.66'
    assert p['rows'][0]['interest']=='50.00'
    assert p['ending_balance']=='0.00' and p['totals']['principal']=='10000.00'
    zero = get(client, beginning_balance='100', apr_percent='0', installments=3, regular_payment=None)
    assert zero['regular_payment']=='33.33'
    assert zero['rows'][-1]['balloon_principal']=='0.01'
    assert zero['totals']['interest']=='0.00'


def test_current_later_and_unclassified_are_separate(client):
    p = get(client, beginning_balance='2400', apr_percent='0', installments=24, regular_payment='100', payoff_at_maturity=False)
    assert p['current_principal_through']=='2025-01-31'
    assert p['current_principal_forecast']=='1200.00' and p['later_scheduled_principal']=='1200.00'
    assert p['unclassified_residual']=='0.00'
    q = get(client, beginning_balance='2400', apr_percent='0', installments=6, regular_payment='100', payoff_at_maturity=False)
    assert q['current_principal_forecast']=='600.00' and q['later_scheduled_principal']=='0.00' and q['unclassified_residual']=='1800.00'


def test_cap_payoff_and_warn_unused_future_changes(client):
    p = get(client, beginning_balance='100', apr_percent='0', installments=3, regular_payment='90',
            additional_principal=[{'period':1,'amount':'500'},{'period':3,'amount':'50'}], fee_per_payment='2')
    assert len(p['rows'])==1 and p['rows'][0]['additional_principal']=='10.00'
    assert p['totals']['cash_outflow']=='102.00' and 'pays off early' in ' '.join(p['warnings'])


def test_biweekly_and_original_day_anchors(client):
    p = get(client, balance_date='2024-01-30', beginning_balance='1000', apr_percent='0', regular_payment='100')
    assert [r['due_date'] for r in p['rows']]==['2024-02-29','2024-03-30','2024-04-30']
    q = get(client, balance_date='2024-02-25', payment_frequency='biweekly', method='simple', regular_payment='400')
    assert [r['due_date'] for r in q['rows']]==['2024-03-10','2024-03-24','2024-04-07']


@pytest.mark.parametrize('change',[
    {'regular_payment':'1'}, {'method':'simple','regular_payment':None},
    {'regular_payment':None,'rate_changes':[{'period':2,'apr_percent':'14'}]},
    {'apr_percent':'101'}, {'apr_percent':12}, {'beginning_balance':'1e3'},
    {'beginning_balance':1200.00},{'beginning_balance':'12.001'}, {'balance_date':1700000000},
    {'rate_changes':[{'period':2,'apr_percent':'5'},{'period':2,'apr_percent':'6'}]},
    {'additional_principal':[{'period':4,'amount':'100'}]}, {'installments':601},
    {'payoff_at_maturity':'false'}, {'unexpected':'ignored'}])
def test_invalid_and_negative_amortization_refused(client,change):
    response=client.post('/api/loan-planning/preview',json={**BASE,**change})
    assert response.status_code==422,response.text


def test_reviewed_loan_money_rejects_subcent_before_decimal_normalization():
    from pydantic import ValidationError
    from app.schemas.loan_payments import LoanPaymentAllocation
    body={'account_id':1,'statement_date':'2024-01-31','payment_amount':'600.00','principal_account_id':2}
    for value in ('600.00000000000000000000000001', Decimal('600.00000000000000000000000001'), 600.0, True):
        with pytest.raises(ValidationError):
            LoanPaymentAllocation(**{**body,'payment_amount':value})
    assert LoanPaymentAllocation(**body).payment_amount == Decimal('600.00')
    assert LoanPaymentAllocation(**{**body,'payment_amount':Decimal('600.000')}).payment_amount == Decimal('600.00')
    assert LoanPaymentAllocation(**{**body,'payment_amount':600}).payment_amount == Decimal('600.00')

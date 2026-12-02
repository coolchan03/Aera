"""Financial statement analysis and budget outlook within the existing report router."""
from datetime import date
from typing import Literal, get_args
import re
from hashlib import sha256
from decimal import InvalidOperation

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.routes._helpers import refuse_unknown_filters
from app.routes.reports._router import router
from app.routes.reports.financial import _company_name, _csv_download, _pdf_response
from app.services.a1_financial_analysis import common_size, budget_outlook
from app.services.a1_cash_forecast import cash_forecast
from app.services.a1_analysis_exports import csv_text, workbook, pdf_sections, MIME_XLSX
from app.services.request_utils import content_disposition

AnalysisKind = Literal['common-size-pl', 'common-size-bs', 'budget-outlook', 'cash-forecast']


def analysis_report(
    kind: AnalysisKind,
    request: Request,
    db: Session = Depends(get_db),
    basis: Literal['cash', 'accrual'] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    as_of_date: date | None = None,
    years: str | None = Query(default=None, max_length=96),
    year: int | None = Query(default=None, ge=1900, le=2199),
    through_month: int | None = Query(default=None, ge=0, le=12),
    view: Literal['summary', 'monthly', 'quarterly', 'detail'] | None = None,
    exclude_adjusting: bool = False,
    weeks: int | None = Query(default=None, ge=1, le=26),
    receipt_delay: int | None = Query(default=None, ge=0, le=90),
    payment_delay: int | None = Query(default=None, ge=0, le=90),
    other_receipts: str | None = Query(default=None, max_length=16),
    other_payments: str | None = Query(default=None, max_length=16),
    cash_floor: str | None = Query(default=None, max_length=16),
    dated_flows: str | None = Query(default=None, max_length=3000),
):
    refuse_unknown_filters(request)
    if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
        raise HTTPException(status_code=422, detail='Each financial analysis filter may be supplied only once.')
    return run_analysis(kind, db, basis=basis, start_date=start_date, end_date=end_date,
                        as_of_date=as_of_date, years=years, year=year, through_month=through_month,
                        view=view, exclude_adjusting=exclude_adjusting, weeks=weeks,
                        receipt_delay=receipt_delay, payment_delay=payment_delay,
                        other_receipts=other_receipts, other_payments=other_payments,
                        cash_floor=cash_floor, dated_flows=dated_flows)


def run_analysis(kind, db, *, basis=None, start_date=None, end_date=None, as_of_date=None,
                 years=None, year=None, through_month=None, view=None, exclude_adjusting=False,
                 weeks=None, receipt_delay=None, payment_delay=None, other_receipts=None,
                 other_payments=None, cash_floor=None, dated_flows=None):
    """Same read-only calculation for report transport and saved-filter validation."""
    try:
        if kind not in get_args(AnalysisKind):
            raise ValueError('Choose a supported analysis report.')
        if kind == 'cash-forecast':
            if as_of_date is None:
                raise ValueError('A cash forecast requires an as-of date.')
            if any(v is not None for v in (start_date, end_date, years, year, through_month)):
                raise ValueError('Use forecast cutoff and weeks, not statement or budget period filters.')
            if basis not in (None, 'accrual') or exclude_adjusting:
                raise ValueError('A cash forecast starts from the full accrual ledger; cash basis and adjusting-entry exclusions are not supported.')
            return cash_forecast(db, as_of_date, weeks if weeks is not None else 13,
                                 receipt_delay if receipt_delay is not None else 0,
                                 payment_delay if payment_delay is not None else 0,
                                 other_receipts if other_receipts is not None else '0',
                                 other_payments if other_payments is not None else '0',
                                 cash_floor if cash_floor is not None else '0', view or 'summary', dated_flows)
        if any(v is not None for v in (weeks, receipt_delay, payment_delay, other_receipts, other_payments, cash_floor, dated_flows)):
            raise ValueError('Cash forecast assumptions cannot be used on other reports.')
        if kind == 'budget-outlook':
            if year is None or through_month is None:
                raise ValueError('Budget year and actual-through month are required.')
            if any(v is not None for v in (start_date, end_date, as_of_date, years)):
                raise ValueError('Use budget year and actual-through month, not statement date filters.')
            if view == 'detail':
                raise ValueError('Choose a summary, monthly or quarterly budget view.')
            return budget_outlook(db, year, through_month, basis, view or 'summary', exclude_adjusting)
        if any(v is not None for v in (year, through_month, view)):
            raise ValueError('Budget filters cannot be used on common-size statements.')
        return common_size(db, kind, basis, start_date, end_date, as_of_date, years, exclude_adjusting)
    except (ValueError, InvalidOperation) as exc:
        raise HTTPException(status_code=422, detail=str(exc) or 'Invalid financial amount.') from exc


def validate_saved_analysis(db, parameters):
    """Accept only a report kind and exact query strings, never cached results.

    Reuse the same report calculation on save so no unsupported or incompatible
    filter can be persisted. Saved filters fix the resolved accounting basis.
    """
    if not isinstance(parameters, dict) or set(parameters) != {'kind','filters'}:
        raise HTTPException(status_code=422, detail='Save a report kind and its filters only.')
    kind, filters = parameters['kind'], parameters['filters']
    if kind not in get_args(AnalysisKind) or not isinstance(filters, dict):
        raise HTTPException(status_code=422, detail='Choose a supported analysis report and filters.')
    enums = {'basis': ('cash','accrual'), 'view': ('summary','monthly','quarterly','detail'),
             'exclude_adjusting': ('true','false')}
    integers = {'year':(1900,2199), 'through_month':(0,12), 'weeks':(1,26),
                'receipt_delay':(0,90), 'payment_delay':(0,90)}
    texts = {'years':96, 'other_receipts':16, 'other_payments':16, 'cash_floor':16, 'dated_flows':3000}
    dates = ('start_date','end_date','as_of_date')
    parsed = {}
    try:
        for key,value in filters.items():
            if not isinstance(value,str):
                raise ValueError('Saved analysis filters must be exact query strings.')
            if key in enums:
                if value not in enums[key]:
                    raise ValueError(f'Invalid saved {key} filter.')
                parsed[key] = value=='true' if key=='exclude_adjusting' else value
            elif key in integers:
                low,high=integers[key]
                if not re.fullmatch(r'[0-9]{1,4}',value) or not low<=int(value)<=high:
                    raise ValueError(f'Invalid saved {key} filter.')
                parsed[key]=int(value)
            elif key in texts:
                if len(value)>texts[key]:
                    raise ValueError(f'Saved {key} filter is too long.')
                parsed[key]=value
            elif key in dates:
                if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',value):
                    raise ValueError('Use YYYY-MM-DD saved dates.')
                parsed[key]=date.fromisoformat(value)
            else:
                raise ValueError(f'Unsupported saved analysis filter: {key}.')
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    report=run_analysis(kind,db,**parsed)
    return {'kind':kind,'filters':{**filters,'basis':report['basis']}}


@router.get('/analysis/{kind}')
def view_analysis(data: dict = Depends(analysis_report)):
    return data


def _filename(data, extension):
    # Stable for all selected periods without long or unsafe names.
    key = sha256((data['period']+'|'+str(data.get('view',''))+'|'+str(data['notes'])+'|'+str(data.get('dated_flows',[]))).encode()).hexdigest()[:12]
    return f'{data["kind"]}_{key}.{extension}'


@router.get('/analysis/{kind}/csv')
def download_analysis_csv(request: Request, data: dict = Depends(analysis_report), db: Session = Depends(get_db)):
    return _csv_download(csv_text(data, _company_name(db)), _filename(data, 'csv'), request)


@router.get('/analysis/{kind}/xlsx')
def download_analysis_xlsx(request: Request, data: dict = Depends(analysis_report), db: Session = Depends(get_db)):
    binary = workbook(data, _company_name(db))
    disposition = 'inline' if request.headers.get('X-Slowbooks-Desktop') else 'attachment'
    return Response(binary, media_type=MIME_XLSX,
                    headers={'Content-Disposition': content_disposition(_filename(data, 'xlsx'), disposition)})


@router.get('/analysis/{kind}/pdf')
def download_analysis_pdf(data: dict = Depends(analysis_report), db: Session = Depends(get_db)):
    return _pdf_response(pdf_sections(data), db, _filename(data, 'pdf'), landscape=True)

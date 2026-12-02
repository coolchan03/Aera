"""Financial statement analysis and budget outlook within the existing report router."""
from datetime import date
from typing import Literal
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
from app.services.a1_analysis_exports import csv_text, workbook, pdf_sections, MIME_XLSX
from app.services.request_utils import content_disposition

AnalysisKind = Literal['common-size-pl', 'common-size-bs', 'budget-outlook']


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
    view: Literal['summary', 'monthly', 'quarterly'] | None = None,
    exclude_adjusting: bool = False,
):
    refuse_unknown_filters(request)
    if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
        raise HTTPException(status_code=422, detail='Each financial analysis filter may be supplied only once.')
    try:
        if kind == 'budget-outlook':
            if year is None or through_month is None:
                raise ValueError('Budget year and actual-through month are required.')
            if any(v is not None for v in (start_date, end_date, as_of_date, years)):
                raise ValueError('Use budget year and actual-through month, not statement date filters.')
            return budget_outlook(db, year, through_month, basis, view or 'summary', exclude_adjusting)
        if any(v is not None for v in (year, through_month, view)):
            raise ValueError('Budget filters cannot be used on common-size statements.')
        return common_size(db, kind, basis, start_date, end_date, as_of_date, years, exclude_adjusting)
    except (ValueError, InvalidOperation) as exc:
        raise HTTPException(status_code=422, detail=str(exc) or 'Invalid financial amount.') from exc


@router.get('/analysis/{kind}')
def view_analysis(data: dict = Depends(analysis_report)):
    return data


def _filename(data, extension):
    # Stable for all selected periods without long or unsafe names.
    key = sha256((data['period']+'|'+str(data.get('view',''))+'|'+str(data['notes'])).encode()).hexdigest()[:12]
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

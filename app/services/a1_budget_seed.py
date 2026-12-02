"""Reviewed, fill-only population of the existing monthly budget table.

A preview never posts or persists anything. Applying a reviewed snapshot inserts
missing cells only; the unique account/year/month constraint protects races.
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json

from app.models.accounts import Account
from app.models.budgets import Budget
from app.services import cash_basis
from app.services.a1_financial_analysis import BUDGETABLE, PL_SECTIONS, ZERO, cents, out

MAX_CELLS = 24_000
MAX_AMOUNT = Decimal("9999999999999.99")


def preview_budget_seed(db, request):
    from app.routes.reports import financial as f

    if request.source_year == request.target_year:
        raise ValueError("Choose different source and target budget years.")
    if request.source == "actual" and request.source_year >= date.today().year:
        raise ValueError("Use a completed calendar year for actual-based budget seeding.")
    if request.source == "budget" and (request.basis is not None or request.exclude_adjusting):
        raise ValueError("Accounting basis and adjusting filters apply only to actuals.")
    chart = f._chart_index(db)
    active = {aid for (aid,) in db.query(Account.id).filter(Account.is_active.is_(True)).all()}
    source = {}
    warnings = []
    basis = None
    if request.source == "budget":
        for b in db.query(Budget).filter(Budget.year == request.source_year).all():
            account = chart.get(b.account_id)
            if account is None or account[3] not in BUDGETABLE or not 1 <= b.month <= 12:
                raise ValueError("Source budget contains an invalid account or month.")
            value = cents(b.amount)
            key = (b.account_id, b.month)
            if value != b.amount or key in source:
                raise ValueError("Source budget contains duplicate or sub-cent records.")
            source[key] = value
        warnings.append("Only explicit source budget cells are copied. Missing source cells stay missing.")
    else:
        basis = cash_basis.resolve_basis(db, request.basis)
        monthly = []
        for m in range(1, 13):
            start = date(request.source_year, m, 1)
            end = date(request.source_year, m, monthrange(request.source_year, m)[1])
            snap = f._pl_period(db, start, end, None, None, "number",
                                request.exclude_adjusting, chart, basis, False, exact_amounts=True)
            monthly.append({line['account_id']: cents(line['amount'])
                            for section in PL_SECTIONS for line in snap[section]})
            if snap.get('basis_note'):
                warnings.append(f"{start:%Y-%m}: {snap['basis_note']}")
        ids = {aid for values in monthly for aid in values}
        for aid in ids:
            for m in range(1, 13):
                source[aid, m] = monthly[m-1].get(aid, ZERO)
        warnings.append("Actual-based seeding uses posted P&L activity, not estimates or purchase orders. Months without activity are explicitly zero for accounts with source-year activity.")
        if request.exclude_adjusting:
            warnings.append("Adjusting entries are excluded from source actuals.")
    inactive = {aid for aid, _ in source if aid not in active}
    source = {k: v for k, v in source.items() if k[0] in active}
    if inactive:
        warnings.append(f"Skipped {len(inactive)} inactive source account(s).")
    if len(source) > MAX_CELLS:
        raise ValueError("Budget seed exceeds the maximum of 24,000 source cells.")
    target = {(b.account_id, b.month): b for b in
              db.query(Budget).filter(Budget.year == request.target_year).all()}
    rows = []
    factor = Decimal(1) + request.adjust_percent / 100
    order = f._account_order(db, "number", chart)
    for (aid, month), amount in sorted(source.items(), key=lambda item: (order({'account_id': item[0][0]}), item[0][1])):
        proposed = cents(amount * factor)
        if abs(proposed) > MAX_AMOUNT:
            raise ValueError("A proposed monthly budget exceeds the supported monetary range.")
        before = target.get((aid, month))
        # Existing cells, even a historical zero, are not updated by this workflow.
        before_value = cents(before.amount) if before is not None else None
        account_path, _ = f._account_words(chart, aid)
        rows.append({'account_id': aid, 'account_number': chart[aid][0] if chart.numbered else '',
                     'account_name': account_path or chart[aid][1], 'month': month,
                     'source_amount': out(amount), 'proposed_amount': out(proposed),
                     'existing_amount': out(before_value), 'action': 'skip-existing' if before is not None else 'insert'})
    result = {'source': request.source, 'source_year': request.source_year,
              'target_year': request.target_year, 'basis': basis,
              'exclude_adjusting': request.exclude_adjusting,
              'adjust_percent': format(request.adjust_percent.normalize(), 'f'),
              'rows': rows, 'warnings': warnings, 'insert_count': sum(r['action'] == 'insert' for r in rows),
              'existing_count': sum(r['action'] == 'skip-existing' for r in rows)}
    result['review_token'] = sha256(json.dumps(result, sort_keys=True, ensure_ascii=True,
                                              separators=(',', ':')).encode()).hexdigest()
    return result

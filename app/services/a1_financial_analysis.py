"""Nonposting analysis of native financial statements and monthly budget records.

The native P&L/balance-sheet period readers are the only source of actuals.
No estimates, purchase orders, independent balances or postings are generated.
"""
from calendar import month_abbr, monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re

from app.models.accounts import AccountType
from app.models.budgets import Budget
from app.services import cash_basis
from app.services.statement_layout import BS_GROUPS, bs_groups
from app.services.terminology import terms_from_db
from app.schemas.common import MIN_REQUEST_YEAR, MAX_REQUEST_YEAR

ZERO = Decimal('0.00')
CENT = Decimal('0.01')
MAX_YEARS = 12
PL_SECTIONS = ('income', 'cogs', 'expenses', 'other_income', 'other_expense')
BUDGETABLE = frozenset({AccountType.INCOME, AccountType.COGS, AccountType.EXPENSE})


def cents(value):
    """Keep native statement cent values and stored Numeric amounts decimal."""
    if value is None:
        raise ValueError('A financial amount is missing; review the source records.')
    d = Decimal(str(value))
    if not d.is_finite():
        raise ValueError('A financial amount is nonfinite; review the source records.')
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def out(value):
    return None if value is None else format(cents(value), '.2f')


def percent(numerator, denominator):
    if denominator <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 42
        return out(numerator * 100 / denominator)


def years_from_text(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Enter one or more calendar years, separated by commas.')
    parts = [p.strip() for p in text.split(',')]
    if len(parts) > MAX_YEARS or any(not re.fullmatch(r'[0-9]{4}', p) for p in parts):
        raise ValueError(f'Enter up to {MAX_YEARS} four-digit calendar years.')
    years = [int(p) for p in parts]
    if len(set(years)) != len(years):
        raise ValueError('Comparison years must be distinct.')
    if any(not MIN_REQUEST_YEAR <= y <= MAX_REQUEST_YEAR for y in years):
        raise ValueError('Comparison year is outside the supported calendar.')
    return years


def check_date(d):
    if not MIN_REQUEST_YEAR <= d.year <= MAX_REQUEST_YEAR:
        raise ValueError('Report date is outside the supported calendar.')
    return d


def col(label, kind='money', group=None):
    return {'label': label, 'kind': kind, 'group': group or label}


def row(key, label, cells, kind='account', section='', account_id=None, number=''):
    return {'key': key, 'label': label, 'kind': kind, 'section': section,
            'account_id': account_id, 'account_number': number or '', 'cells': cells}


def _header(rows, key, label, width):
    rows.append(row('heading:'+key, label, [None]*width, 'heading', key))


def _pl_definitions(t):
    return [('income', t('Income'), 'total_operating_income'),
            ('cogs', 'Cost of Goods Sold', 'total_cogs'),
            ('expenses', 'Expenses', 'total_operating_expenses'),
            ('other_income', t('Other Income'), 'total_other_income'),
            ('other_expense', 'Other Expense', 'total_other_expense')]


def _common_periods(kind, start_date, end_date, as_of_date, years):
    if years is not None:
        if any(x is not None for x in (start_date, end_date, as_of_date)):
            raise ValueError('Use comparison years or explicit dates, not both.')
        return [(str(y), date(y, 1, 1) if kind == 'common-size-pl' else None,
                 date(y, 12, 31)) for y in years_from_text(years)]
    if kind == 'common-size-pl':
        if as_of_date is not None or start_date is None or end_date is None:
            raise ValueError('A P&L requires both start and end dates, or comparison years.')
        start_date, end_date = check_date(start_date), check_date(end_date)
        if start_date > end_date:
            raise ValueError('Start date must not follow end date.')
        return [(f'{start_date} to {end_date}', start_date, end_date)]
    if start_date is not None or end_date is not None or as_of_date is None:
        raise ValueError('A balance sheet requires an as-of date or comparison years.')
    as_of_date = check_date(as_of_date)
    return [(as_of_date.isoformat(), None, as_of_date)]


def common_size(db, kind, basis=None, start_date=None, end_date=None,
                as_of_date=None, years=None, exclude_adjusting=False):
    from app.routes.reports import financial as f
    if kind not in ('common-size-pl', 'common-size-bs'):
        raise ValueError('Unknown common-size statement.')
    is_pl = kind == 'common-size-pl'
    if not is_pl and exclude_adjusting:
        raise ValueError('Adjusting entries cannot be excluded from this balance sheet.')
    periods = _common_periods(kind, start_date, end_date, as_of_date, years)
    basis = cash_basis.resolve_basis(db, basis)
    chart, t = f._chart_index(db), terms_from_db(db)
    order = f._account_order(db, 'number', chart)
    snapshots = []
    for _, start, end in periods:
        if is_pl:
            snapshots.append(f._pl_period(db, start, end, None, None, 'number',
                                          exclude_adjusting, chart, basis, False, exact_amounts=True))
        else:
            snapshots.append(f._bs_period(db, end, 'number', t, chart, basis, False, exact_amounts=True))
    denominator_key = 'total_income' if is_pl else 'total_assets'
    denominators = [cents(s[denominator_key]) for s in snapshots]
    denominator_label = 'total income, including other income' if is_pl else 'total assets'
    columns, notes, period_details = [], [], []
    for (label, start, end), snap, denominator in zip(periods, snapshots, denominators):
        columns.extend([col(label+' Amount', group=label), col(label+' %', 'percent', label)])
        warning = None
        if denominator <= 0:
            warning = f'{label}: percentages unavailable because {denominator_label} is not positive.'
            notes.append(warning)
        if snap.get('basis_note'):
            notes.append(f'{label}: {snap["basis_note"]}')
        period_details.append({'label': label, 'start_date': start.isoformat() if start else None,
                               'end_date': end.isoformat(), 'denominator': out(denominator),
                               'warning': warning, 'basis_note': snap.get('basis_note')})
    notes.insert(0, 'Common-size percentages use '+denominator_label+'. Expenses and liabilities retain their native signed balances. No cross-period sum.')
    if exclude_adjusting:
        notes.append('Adjusting entries excluded from every P&L period.')
    rows = []
    width = len(columns)

    def figures(values):
        return [v for amount, den in zip(values, denominators)
                for v in (out(amount), percent(amount, den))]

    def total(key, label, values=None, kind='subtotal', section=''):
        values = [cents(s[key]) for s in snapshots] if values is None else values
        rows.append(row('total:'+key, label, figures(values), kind, section))

    def accounts(key, label, lists, subtotal_key=None):
        if not any(lists) and key in ('other_income', 'other_expense'):
            return
        _header(rows, key, label, width)
        # The IDs, not account names, distinguish accounts. Computed equity
        # lines are separate identities and are never treated as GL accounts.
        identities = {}
        for group in lists:
            for item in group:
                aid = item.get('account_id')
                identity = ('account', aid) if aid is not None else ('computed', item['line'])
                identities.setdefault(identity, item)
        def account_order(identity):
            if identity[0] == 'account':
                return (0, order({'account_id': identity[1]}))
            return (1, (0 if identity[1] == 'retained_earnings' else 1,))
        lookups = [{(('account', a['account_id']) if a.get('account_id') is not None
                     else ('computed', a['line'])): cents(a['amount']) for a in group} for group in lists]
        for identity in sorted(identities, key=account_order):
            item = identities[identity]
            aid = item.get('account_id')
            number = item.get('account_number') if chart.numbered else ''
            name = item.get('account_path') or item['account_name']
            if identity == ('computed', 'retained_earnings') and t('Equity') == 'Equity':
                # Avoid ambiguity when any compared snapshot has posted RE.
                name = f.PRIOR_YEARS_WORDS
            amounts = [m.get(identity, ZERO) for m in lookups]
            rows.append(row(f'{key}:{identity[0]}:{identity[1]}', name, figures(amounts),
                            'account' if aid is not None else 'computed', key, aid, number))
        if subtotal_key:
            total(subtotal_key, 'Total '+label, section=key)

    if is_pl:
        defs = _pl_definitions(t)
        for key, label, subtotal_key in defs:
            accounts(key, label, [s[key] for s in snapshots], subtotal_key)
            if key == 'cogs':
                total('operating_gross_profit', 'Gross Profit')
            if key == 'expenses':
                total('net_operating_income', t('Net Operating Income'))
        total('total_income', 'Total Income (including other income)')
        total('net_income', t('Net Income'), kind='grand-total')
        title = t('Profit & Loss')+' - Common Size'
    else:
        for side, label in [('assets', 'Assets'), ('liabilities', 'Liabilities')]:
            _header(rows, side, label, width)
            grouped = [{k: a for _, k, a in bs_groups(s[side], side)} for s in snapshots]
            for heading, key, _ in BS_GROUPS[side]:
                accounts(key, heading, [g.get(key, []) for g in grouped], key)
            total('total_'+side, 'Total '+label, kind='subtotal')
        accounts('equity', t('Equity'), [s['equity'] for s in snapshots], 'total_equity')
        total('liabilities_equity', t('Liabilities + Equity'),
              [cents(s['total_liabilities'])+cents(s['total_equity']) for s in snapshots],
              'grand-total')
        # A nonpositive current-liability denominator is not a meaningful ratio.
        notes.append('Current ratio and liabilities-to-assets are derived from the same as-of statements.')
        title = t('Balance Sheet')+' - Common Size'
    ratios = []
    if not is_pl:
        ratios = [
            {'label': 'Current ratio', 'kind': 'ratio', 'values': [
                out(cents(s['total_current_assets'])/cents(s['total_current_liabilities']))
                if cents(s['total_current_liabilities']) > 0 else None for s in snapshots]},
            {'label': 'Liabilities / assets', 'kind': 'percent', 'values': [
                percent(cents(s['total_liabilities']), den) for s, den in zip(snapshots, denominators)]},
        ]
    return {'kind': kind, 'title': title, 'basis': basis,
            'period': '; '.join(p[0] for p in periods)+' | '+basis+' basis',
            'periods': period_details, 'columns': columns, 'rows': rows,
            'notes': notes, 'ratios': ratios}


def _sum_required(values):
    values = list(values)
    return None if any(v is None for v in values) else sum(values, ZERO)


def _favorable(actual, plan, income):
    if actual is None or plan is None:
        return None
    return actual - plan if income else plan - actual


def _budget_cells(actual, plan, missing, through, view, income=True, has_scope=True):
    if view == 'monthly':
        return [out(v) for m in range(12) for v in
                (actual[m], plan[m], _favorable(actual[m], plan[m], income))]
    if view == 'quarterly':
        values = []
        for start in range(0, 12, 3):
            stop = start + 3
            elapsed = min(stop, max(start, through))
            actual_qtd = _sum_required(actual[start:elapsed]) if elapsed > start else None
            plan_qtd = _sum_required(plan[start:elapsed]) if elapsed > start else None
            full_plan = _sum_required(plan[start:stop]) if has_scope else None
            remaining = _sum_required(plan[elapsed:stop]) if has_scope else None
            outlook = (actual_qtd or ZERO) + remaining if remaining is not None else None
            values.extend(out(v) for v in (actual_qtd, plan_qtd,
                _favorable(actual_qtd, plan_qtd, income), full_plan, outlook))
        return values
    actual_ytd = _sum_required(actual[:through])
    plan_ytd = _sum_required(plan[:through]) if has_scope else None
    plan_year = _sum_required(plan) if has_scope else None
    remaining = _sum_required(plan[through:]) if has_scope else None
    forecast = actual_ytd + remaining if remaining is not None else None
    return [out(actual_ytd), out(plan_ytd), out(_favorable(actual_ytd, plan_ytd, income)),
            out(plan_year), out(forecast), str(sum(missing))]


def budget_outlook(db, year, through_month, basis=None, view='summary', exclude_adjusting=False):
    """A calendar-year P&L plan: actual months plus explicit future budget.

    Unknown plan cells stay null. Aggregates and projections require every
    included account-month; an explicit zero is an actual budget decision.
    """
    from app.routes.reports import financial as f
    if not MIN_REQUEST_YEAR <= year <= MAX_REQUEST_YEAR or not 0 <= through_month <= 12:
        raise ValueError('Invalid budget year or actual-through month.')
    if view not in ('summary', 'monthly', 'quarterly'):
        raise ValueError('Budget view must be summary, quarterly or monthly.')
    t, chart = terms_from_db(db), f._chart_index(db)
    basis = cash_basis.resolve_basis(db, basis)
    budget_rows = db.query(Budget).filter(Budget.year == year).all()
    planned = {}
    for b in budget_rows:
        entry = chart.get(b.account_id)
        if not entry or entry[3] not in BUDGETABLE or not 1 <= b.month <= 12:
            raise ValueError('Invalid legacy budget record; review account type and month before reporting.')
        key = (b.account_id, b.month)
        if key in planned or b.amount is None:
            raise ValueError('Duplicate or incomplete legacy budget record; review the budget sheet.')
        amount = cents(b.amount)
        if amount != b.amount:
            raise ValueError('Sub-cent budget record; correct the budget sheet.')
        planned[key] = amount
    actual_months = []
    notes = [
        'Calendar-year P&L budget, not a cash-flow forecast. Budget amounts have no stored accounting basis; choose the basis that matches the plan.',
        'Positive favorable variance means revenue exceeded plan or spending was below plan. Negative means unfavorable.',
        'Scope includes accounts with a budget record or native actual activity through the selected month. Missing budget cells are unknown, never zero; enter an explicit zero where intended.',
        'Year outlook = actual through selected month + explicit remaining monthly budgets. It is unavailable when any remaining in-scope plan cell is missing.',
        'Future-month actuals are not queried. No entries are posted. Select completed months only when preparing a year outlook.',
    ]
    if exclude_adjusting:
        notes.append('Adjusting entries excluded from actuals.')
    for m in range(1, through_month+1):
        start, end = date(year, m, 1), date(year, m, monthrange(year, m)[1])
        snap = f._pl_period(db, start, end, None, None, 'number', exclude_adjusting, chart, basis, False, exact_amounts=True)
        amounts = {}
        for section in PL_SECTIONS:
            amounts.update({a['account_id']: cents(a['amount']) for a in snap[section]})
        # Tie the decimal account totals to the authoritative native net result.
        net = sum((v if chart[aid][3] == AccountType.INCOME else -v
                   for aid, v in amounts.items()), ZERO)
        if net != cents(snap['net_income']):
            raise ValueError(f'Native P&L and account detail differ in {year}-{m:02d}; review before forecasting.')
        if snap.get('basis_note'):
            notes.append(f'{year}-{m:02d}: {snap["basis_note"]}')
        actual_months.append(amounts)
    ids = {aid for aid, _ in planned} | {aid for a in actual_months for aid in a}
    data = {}
    for aid in ids:
        actual = [actual_months[m].get(aid, ZERO) if m < through_month else None for m in range(12)]
        plan = [planned.get((aid, m)) for m in range(1, 13)]
        missing = [int(p is None) for p in plan]
        data[aid] = (actual, plan, missing)
    if view == 'summary':
        columns = [col('YTD Actual'), col('YTD Budget'), col('YTD Favorable Variance'),
                   col('Full Year Budget'), col('Year Outlook'), col('Missing Plan Cells', 'count')]
    elif view == 'quarterly':
        columns = [col(f'Q{q} {label}', group=f'Q{q}') for q in range(1, 5)
                   for label in ('Elapsed Actual', 'Elapsed Budget', 'Favorable Variance',
                                 'Full Quarter Budget', 'Quarter Outlook')]
        notes.append('Quarterly variance compares only completed months in that quarter; quarter outlook adds the remaining quarterly plan. A wholly future quarter shows no actuals or elapsed variance.')
    else:
        columns = [col(f'{month_abbr[m]} {label}', group=month_abbr[m])
                   for m in range(1, 13) for label in ('Actual', 'Budget', 'Favorable Variance')]
    rows, width = [], len(columns)
    order = f._account_order(db, 'number', chart)

    def aggregate(members, signed=False):
        members = list(members)
        actual, plan, missing = [], [], []
        def sign(aid):
            return -1 if signed and chart[aid][3] != AccountType.INCOME else 1
        for m in range(12):
            actual.append(sum((data[aid][0][m]*sign(aid) for aid in members), ZERO) if m < through_month else None)
            plan.append(_sum_required(data[aid][1][m]*sign(aid) if data[aid][1][m] is not None else None for aid in members))
            missing.append(sum(data[aid][2][m] for aid in members))
        return actual, plan, missing

    for key, label, _ in _pl_definitions(t):
        members = sorted([aid for aid in ids if f._pl_section_of(chart[aid][3], chart[aid][4]) == key],
                         key=lambda aid: order({'account_id': aid}))
        if not members:
            continue
        _header(rows, key, label, width)
        income = key in ('income', 'other_income')
        for aid in members:
            path, _ = f._account_words(chart, aid)
            rows.append(row('budget:'+str(aid), path or chart[aid][1],
                            _budget_cells(*data[aid], through_month, view, income),
                            'account', key, aid, chart[aid][0] if chart.numbered else ''))
        rows.append(row('subtotal:'+key, 'Total '+label,
                        _budget_cells(*aggregate(members), through_month, view, income),
                        'subtotal', key))
    net = aggregate(ids, signed=True)
    # No plans or actual scope: never call an empty year's forecast a $0 plan.
    if not ids:
        net = (net[0], [None]*12, net[2])
        notes.append('No budget records or actual activity in the selected scope.')
    rows.append(row('net-income', t('Net Income'),
                    _budget_cells(*net, through_month, view, True, bool(ids)), 'grand-total'))
    missing_count = sum(net[2])
    if missing_count:
        notes.append(f'{missing_count} in-scope account-month plan cells are missing.')
    return {'kind': 'budget-outlook', 'title': 'Budget vs Actual and Year Outlook',
            'basis': basis, 'period': f'{year} | actual through {month_abbr[through_month] if through_month else "no months"} | {basis} basis',
            'year': year, 'through_month': through_month, 'view': view,
            'account_count': len(ids), 'missing_plan_cells': missing_count,
            'columns': columns, 'rows': rows, 'notes': notes, 'ratios': []}

"""Nonposting liquidity scenarios from native dated ledger and subledger readers.

No budgets, estimates, purchase orders or future GL entries are treated as
cash. Unapplied credits offset only the same billing party, oldest due item
first, as an explicit planning assumption, never as a ledger application.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import re
import json

from app.models.accounts import Account, AccountType, DetailType
from app.models.contacts import Customer, Vendor
from app.models.transactions import Transaction
from app.services import control_accounts, control_journal_lines, open_balances
from app.services.a1_financial_analysis import ZERO, cents, out, col, row, check_date
from app.services.contact_balances import home_amount
from app.services.currency import home_currency
from app.services.payment_terms import document_due_date
from app.services.sub_customers import billed_with_parent


FLOW_CATEGORIES = {'operations': 'Operations', 'payroll': 'Payroll', 'tax': 'Taxes',
                   'debt-service': 'Debt service', 'capital': 'Capital expenditure',
                   'owner': 'Owner / equity', 'other': 'Other'}
MAX_DATED_FLOWS = 16


@dataclass(frozen=True)
class Obligation:
    party: int
    kind: str
    source_id: int
    reference: str
    due: date
    amount: Decimal


def assumption_money(value):
    """Strict, nonnegative decimal text. No exponent, rounding or floats."""
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,13}(?:\.[0-9]{1,2})?', value):
        raise ValueError('Enter nonnegative cash assumptions to the cent (at most 13 whole digits).')
    return cents(value)


def dated_assumptions(value, cutoff, end):
    """Validate compact, bounded JSON rows [date, direction, category, amount].

    No free-text payee/reference is put into export URLs, and money must be
    exact strings. These are explicit additional scenario movements only.
    """
    if value is None:
        return []
    if not isinstance(value, str) or len(value) > 3000:
        raise ValueError('Dated cash assumptions are too long.')
    try:
        entries = json.loads(value)
    except (ValueError, RecursionError) as exc:
        raise ValueError('Dated cash assumptions must be a JSON array.') from exc
    if not isinstance(entries, list) or len(entries) > MAX_DATED_FLOWS:
        raise ValueError(f'Enter at most {MAX_DATED_FLOWS} dated cash movements.')
    result, seen = [], set()
    for item in entries:
        if not isinstance(item, list) or len(item) != 4 or not all(isinstance(x, str) for x in item):
            raise ValueError('Each dated cash movement requires a date, direction, category and exact amount.')
        on, direction, category, amount = item
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', on):
            raise ValueError('Use YYYY-MM-DD for dated cash movements.')
        try:
            day = date.fromisoformat(on)
        except ValueError as exc:
            raise ValueError('A dated cash movement has an invalid calendar date.') from exc
        if not cutoff < day <= end:
            raise ValueError('Dated cash movements must fall after the cutoff and within the forecast horizon.')
        if direction not in ('receipt', 'payment') or category not in FLOW_CATEGORIES:
            raise ValueError('Choose a supported direction and category for each dated cash movement.')
        value = assumption_money(amount)
        if value == ZERO:
            raise ValueError('Dated cash movements must have a positive amount.')
        key = (day, direction, category, value)
        if key in seen:
            raise ValueError('Duplicate dated cash movement; combine identical entries into one amount.')
        seen.add(key)
        result.append({'date':day.isoformat(), 'direction':direction, 'category':category,
                       'amount':out(value), 'week':(day-cutoff-timedelta(days=1)).days//7+1})
    return sorted(result, key=lambda x: (x['date'], x['direction'], x['category'], Decimal(x['amount'])))


def _collect(db, cutoff, receivables):
    items, credits = [], defaultdict(lambda: ZERO)
    routed = billed_with_parent(db) if receivables else {}
    owner = lambda party: routed.get(party, party)
    if receivables:
        docs = open_balances.open_invoices_as_of(db, cutoff)
        for doc, amount in docs:
            # Match the existing A/R aging reader: missing due dates are current.
            items.append(Obligation(owner(doc.customer_id), 'invoice', doc.id,
                doc.invoice_number or str(doc.id), doc.due_date or cutoff,
                home_amount(amount, doc.exchange_rate)))
        for doc, amount in open_balances.unapplied_credit_memos_as_of(db, cutoff):
            credits[owner(doc.customer_id)] += cents(amount)
        for doc, amount in open_balances.unapplied_payments_as_of(db, cutoff):
            credits[owner(doc.customer_id)] += home_amount(amount, doc.exchange_rate)
        lines = control_journal_lines.receivable_lines(db, cutoff)
    else:
        docs = open_balances.open_bills_as_of(db, cutoff)
        for doc, amount in docs:
            items.append(Obligation(doc.vendor_id, 'bill', doc.id,
                doc.bill_number or str(doc.id), doc.due_date or document_due_date(db, doc),
                home_amount(amount, doc.exchange_rate)))
        for doc, amount in open_balances.unapplied_vendor_credits_as_of(db, cutoff):
            credits[doc.vendor_id] += cents(amount)
        for doc, amount in open_balances.unapplied_bill_payments_as_of(db, cutoff):
            credits[doc.vendor_id] += home_amount(amount, doc.exchange_rate)
        lines = control_journal_lines.payable_lines(db, cutoff)
    # Same source policy as native aging: only named non-document control lines
    # may become obligations. Unnamed postings are never invented as customers.
    unnamed_count = sum(1 for line in lines if line.party_id is None)
    # Keep the native application of journal credits to journal items. The
    # remaining credit can then offset the same billing party's document items.
    for party, aged in control_journal_lines.applied(lines).items():
        pid = owner(party)
        credits[pid] += cents(aged.credit)
        for index, (on, left) in enumerate(aged.open_items):
            # Native aged items carry the entry date, not a stable journal ID.
            # Do not invent a journal identifier for the aggregated entry.
            items.append(Obligation(pid, 'named journal', index, f'{on.isoformat()} item {index+1}', on, cents(left)))
    return items, credits, unnamed_count


def _schedule(items, credits, cutoff, weeks, delay):
    first = cutoff + timedelta(days=1)
    horizon = cutoff + timedelta(days=7*weeks)
    original_credit = sum(credits.values(), ZERO)
    gross = sum((item.amount for item in items), ZERO)
    if any(item.amount < ZERO for item in items) or any(v < ZERO for v in credits.values()):
        raise ValueError('A source obligation or credit has an unexpected negative amount.')
    remaining_credit = dict(credits)
    modeled = [ZERO]*weeks
    groups = defaultdict(lambda: [ZERO]*weeks)
    detail = []
    deferred = ZERO
    for item in sorted(items, key=lambda x: (x.due, x.party, x.kind, x.source_id)):
        offset = min(item.amount, remaining_credit.get(item.party, ZERO))
        remaining_credit[item.party] = remaining_credit.get(item.party, ZERO)-offset
        amount = item.amount-offset
        scheduled = max(first, item.due + timedelta(days=delay))
        week = (scheduled-first).days//7 if scheduled <= horizon else None
        if week is None:
            deferred += amount
        else:
            modeled[week] += amount
            groups[item.party][week] += amount
        detail.append({'party_id': item.party, 'source_kind': item.kind,
                       'source_id': item.source_id if item.kind != 'named journal' else None,
                       'reference': item.reference, 'due_date': item.due.isoformat(),
                       'scheduled_date': scheduled.isoformat(), 'gross': out(item.amount),
                       'credit_offset': out(offset), 'modeled_amount': out(amount), 'week': week+1 if week is not None else None})
    unused = sum(remaining_credit.values(), ZERO)
    scheduled_total = sum(modeled, ZERO)
    if gross-original_credit != scheduled_total+deferred-unused:
        raise ValueError('Cash obligation evidence did not balance; review source records.')
    return {'gross': gross, 'credits': original_credit, 'net': gross-original_credit,
            'unused': unused, 'scheduled': scheduled_total, 'deferred': deferred,
            'amounts': modeled, 'groups': groups, 'details': detail}


def cash_forecast(db, as_of_date, weeks=13, receipt_delay=0, payment_delay=0,
                  other_receipts='0', other_payments='0', cash_floor='0', view='summary', dated_flows=None):
    """Scenario beginning the day after cutoff, with weekly ending balances.

    Receivable/payable reconciliation uses the actual native accrual ledger,
    not the company's chosen P&L basis. A control mismatch suppresses the
    net/ending-cash projections, but leaves source schedules for investigation.
    """
    from app.routes.reports import financial as f
    cutoff = check_date(as_of_date)
    if cutoff > date.today():
        raise ValueError('Forecast cutoff cannot be after today.')
    if not 1 <= weeks <= 26 or not 0 <= receipt_delay <= 90 or not 0 <= payment_delay <= 90:
        raise ValueError('Use 1–26 weeks and settlement delays of 0–90 days.')
    if view not in ('summary', 'detail'):
        raise ValueError('Choose summary or party detail for cash forecasting.')
    end = check_date(cutoff + timedelta(days=7*weeks))
    receipts, payments, floor = map(assumption_money, (other_receipts, other_payments, cash_floor))
    dated = dated_assumptions(dated_flows, cutoff, end)
    dated_receipts, dated_payments = [ZERO]*weeks, [ZERO]*weeks
    for movement in dated:
        target = dated_receipts if movement['direction']=='receipt' else dated_payments
        target[movement['week']-1] += cents(movement['amount'])
    currency = home_currency(db)
    chart = f._chart_index(db)
    accounts = {a.id: a for a in db.query(Account).all()}
    bank_ids = {i for i, a in accounts.items() if a.bank_kind == 'bank' and a.account_type == AccountType.ASSET}
    if not bank_ids:
        raise ValueError('No bank asset accounts are configured for the opening cash balance.')
    assets = f._totals_by_account(db, AccountType.ASSET, date_end=cutoff,
                                  chart=chart, basis='accrual', exact_amounts=True)
    liabilities = f._totals_by_account(db, AccountType.LIABILITY, date_end=cutoff,
                                       chart=chart, basis='accrual', exact_amounts=True)
    balances = {r['account_id']: cents(r['amount']) for r in assets+liabilities}
    bank_balances = [(accounts[i], balances.get(i, ZERO)) for i in sorted(bank_ids)]
    opening = sum((v for _, v in bank_balances), ZERO)
    sides = []
    for ar, delay, number, detail, typ in (
        (True, receipt_delay, control_accounts.RECEIVABLE, DetailType.ACCOUNTS_RECEIVABLE.value, AccountType.ASSET),
        (False, payment_delay, control_accounts.PAYABLE, DetailType.ACCOUNTS_PAYABLE.value, AccountType.LIABILITY),
    ):
        items, credits, unnamed = _collect(db, cutoff, ar)
        forecast = _schedule(items, credits, cutoff, weeks, delay)
        # Include all matching detail accounts, so an imported alternative
        # control account with nonzero balance cannot disappear from the tie.
        ids = {i for i, a in accounts.items() if a.account_type == typ and
               (a.detail_type == detail or a.account_number == number)}
        standard = any(accounts[i].account_number == number for i in ids)
        ledger = sum((balances.get(i, ZERO) for i in ids), ZERO)
        extra_nonzero = any(accounts[i].account_number != number and balances.get(i, ZERO) != ZERO for i in ids)
        forecast.update(ledger=ledger, difference=ledger-forecast['net'], unnamed=unnamed,
                        missing_control=not standard, alternate_control=extra_nonzero)
        forecast['reconciled'] = standard and not extra_nonzero and not unnamed and forecast['difference'] == ZERO
        sides.append(forecast)
    ar, ap = sides
    reconciled = all(s['reconciled'] for s in sides)
    dates = [cutoff+timedelta(days=7*(w+1)) for w in range(weeks)]
    columns = [col(f'Week ending {d.isoformat()}', group=d.isoformat()) for d in dates]
    rows = []

    def emit(key, label, amounts, kind='account', section='', number=''):
        rows.append(row(key, label, [out(v) for v in amounts], kind, section, number=number))

    def party_rows(side, model, prefix):
        if view != 'detail':
            return
        labels = dict(db.query(model.id, model.name).all())
        for pid, values in sorted(side['groups'].items(), key=lambda p: (labels.get(p[0], '').casefold(), p[0])):
            if any(v != ZERO for v in values):
                emit(f'{prefix}:party:{pid}', labels.get(pid) or f'Unknown contact #{pid}', values, section=prefix)

    def dated_rows(direction):
        for i, movement in enumerate(dated):
            if movement['direction'] != direction:
                continue
            amounts = [ZERO]*weeks
            amounts[movement['week']-1] = cents(movement['amount'])
            emit(f'dated:{i+1}', f'{movement["date"]} — {FLOW_CATEGORIES[movement["category"]]} (assumption)',
                 amounts, section='receipts' if direction=='receipt' else 'payments')

    # Only the initial bank balance is an actual amount. All subsequent
    # openings are prior projected closings and therefore may be unavailable.
    openings, closings, movements, shortages = [], [], [], []
    cash = opening
    for w in range(weeks):
        openings.append(cash if reconciled or w == 0 else None)
        if reconciled:
            net = ar['amounts'][w]+receipts+dated_receipts[w]-ap['amounts'][w]-payments-dated_payments[w]
            cash += net
            movements.append(net); closings.append(cash); shortages.append(max(ZERO, floor-cash))
        else:
            movements.append(None); closings.append(None); shortages.append(None)
    emit('opening-cash', 'Opening bank cash (actual at first week only)', openings, 'subtotal')
    emit('receipts-heading', 'Expected receipts', [None]*weeks, 'heading', 'receipts')
    party_rows(ar, Customer, 'receivables')
    emit('open-receivables', 'Modeled collection of open receivables', ar['amounts'], 'subtotal', 'receipts')
    emit('other-receipts', 'Additional weekly cash receipts (assumption)', [receipts]*weeks, section='receipts')
    dated_rows('receipt')
    emit('total-receipts', 'Total modeled receipts', [v+receipts+d for v,d in zip(ar['amounts'],dated_receipts)], 'subtotal', 'receipts')
    emit('payments-heading', 'Expected payments', [None]*weeks, 'heading', 'payments')
    party_rows(ap, Vendor, 'payables')
    emit('open-payables', 'Modeled settlement of open payables', ap['amounts'], 'subtotal', 'payments')
    emit('other-payments', 'Additional weekly cash payments (assumption)', [payments]*weeks, section='payments')
    dated_rows('payment')
    emit('total-payments', 'Total modeled payments (outflows)', [v+payments+d for v,d in zip(ap['amounts'],dated_payments)], 'subtotal', 'payments')
    emit('net-movement', 'Projected net cash movement', movements, 'subtotal')
    emit('closing-cash', 'Projected ending bank cash', closings, 'grand-total')
    emit('cash-shortfall', 'Shortfall against minimum cash target', shortages, 'subtotal')

    # Expose evidence and exclusions on every output, not just the UI.
    notes = [f'Nonposting weekly liquidity scenario in {currency}; cutoff {cutoff.isoformat()}, horizon through {end.isoformat()}.',
             'Opening cash is the dated accrual-ledger balance of bank asset accounts, not a reconciled bank statement. Undeposited funds, cards and other non-bank assets are excluded.',
             f'Scheduled dates are due dates plus collection/payment delays of {receipt_delay}/{payment_delay} days, clamped to the first forecast day. Named journal obligations use their entry date. All modeled items are assumed to settle in full on those dates.',
             'Unapplied credits/prepayments offset the same billing party’s oldest modeled obligations first; they never create a cash refund or a posting. Excess credits remain excluded from forecast cash.',
             'Foreign-currency obligations use their booked home-currency rates; no future exchange gains/losses are predicted.',
             f'Additional weekly receipts {out(receipts)}; additional weekly payments {out(payments)}; minimum cash target {out(floor)}. Include only amounts not already represented by open documents.',
             f'{len(dated)} additional dated movement(s): total receipts {out(sum(dated_receipts,ZERO))}; total payments {out(sum(dated_payments,ZERO))}. These are separate from recurring weekly assumptions and open documents.',
             'No automatic future sales, purchases, payroll, taxes, loan payments, fixed-asset acquisitions, transfers, estimates, purchase orders, retainage release or refunds are assumed. Add expected external cash movements to the assumptions.',
             'A control-total tie does not audit individual document timing or guarantee collection. Week-end balances do not establish intraperiod liquidity. Exports rerun against current records; historical open balances use the existing dated aging reconstruction, not an immutable prior snapshot.']
    for label, s in [('Receivables', ar), ('Payables', ap)]:
        notes.append(f'{label}: ledger {out(s["ledger"])}; open items {out(s["gross"])}; available credits {out(s["credits"])}; net evidence {out(s["net"])}; difference {out(s["difference"])}; scheduled {out(s["scheduled"])}; beyond horizon {out(s["deferred"])}; unused credits {out(s["unused"])}.')
        if not s['reconciled']:
            notes.append(f'{label} source review required: {s["unnamed"]} unnamed control item(s); missing standard control: {"yes" if s["missing_control"] else "no"}; alternate control with balance: {"yes" if s["alternate_control"] else "no"}.')
    later_count = db.query(Transaction.id).filter(Transaction.date > cutoff, Transaction.date <= end).count()
    if later_count:
        notes.append(f'{later_count} journal transaction(s) dated after cutoff within the horizon are excluded; the forecast is an as-of scenario, not a replay of these later postings. Review them separately and do not double count.')
    if not reconciled:
        notes.insert(0, 'REVIEW REQUIRED: receivable/payable evidence does not fully reconcile to the ledger. Net cash movement, projected closing cash and shortfalls are unavailable until the differences are resolved.')
    def evidence(s):
        return {k:out(s[k]) for k in ('ledger','gross','credits','net','difference','unused','scheduled','deferred')} | {
            k:s[k] for k in ('reconciled','unnamed','missing_control','alternate_control')}
    if view == 'detail':
        for side, model in ((ar, Customer), (ap, Vendor)):
            names = dict(db.query(model.id, model.name).all())
            for item in side['details']:
                item['party_name'] = names.get(item['party_id']) or f"Unknown contact #{item['party_id']}"
    return {'kind':'cash-forecast', 'title':'Cash flow forecast — weekly scenario', 'basis':'accrual',
            'currency':currency, 'period':f'{cutoff.isoformat()} cutoff | {weeks} weeks through {end.isoformat()} | {currency}',
            'periods':[{'label':c['label'],'end_date':d.isoformat()} for c,d in zip(columns,dates)],
            'columns':columns, 'rows':rows, 'notes':notes, 'ratios':[], 'view':view,
            'reconciled':reconciled, 'opening_cash':out(opening), 'ending_cash':out(closings[-1]),
            'minimum_week_end_cash':out(min(closings)) if reconciled else None,
            'first_shortfall_week':next((i+1 for i,v in enumerate(shortages) if v is not None and v>ZERO),None),
            'reconciliation':{'receivables':evidence(ar),'payables':evidence(ap)},
            'opening_accounts':[{'account_id':a.id,'account_number':a.account_number,'name':a.name,'amount':out(v)} for a,v in bank_balances],
            'later_posted_transaction_count':later_count, 'dated_flows':dated,
            'source_items':{'receivables':ar['details'],'payables':ap['details']} if view=='detail' else None}

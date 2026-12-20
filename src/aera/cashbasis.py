"""Cash-basis recognition from settlement lineage and saved company records.

Recognition follows the settlement date. Bank clearing dates are carried for reference but never
change recognition. Missing dates are listed as undated and never guessed.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

KINDS = ("payment", "refund", "credit")


class CashBasisError(ValueError):
    pass


def _iso_date(value, label):
    if not isinstance(value, str):
        raise CashBasisError(f"{label} must be an ISO date (YYYY-MM-DD)")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise CashBasisError(f"{label} must be an ISO date (YYYY-MM-DD)") from None
    if parsed.isoformat() != value:
        raise CashBasisError(f"{label} must be an ISO date (YYYY-MM-DD)")
    return value


@dataclass(frozen=True)
class SettlementEvent:
    event_id: str
    invoice_id: str
    kind: str
    date: str  # settlement date, ISO
    amount: Decimal
    cleared_date: str = None  # reference only

    def __post_init__(self):
        if self.kind not in KINDS:
            raise CashBasisError(f"unsupported settlement kind {self.kind!r}; credits/fees/prepayments need explicit rules")
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount <= 0:
            raise CashBasisError("amount must be a positive finite Decimal")
        _iso_date(self.date, "settlement date")
        if self.cleared_date is not None:
            _iso_date(self.cleared_date, "cleared date")


@dataclass(frozen=True)
class CashRevenue:
    amount: Decimal
    event_ids: tuple


def cash_basis_revenue(events, start, end):
    _iso_date(start, "period start")
    _iso_date(end, "period end")
    if start > end:
        raise CashBasisError("period start is after period end")
    total, ids = Decimal("0"), []
    for e in events:
        if start <= e.date <= end:
            total += e.amount if e.kind == "payment" else -e.amount
            ids.append(e.event_id)
    return CashRevenue(total, tuple(ids))


def _require_decimal_expense(value):
    if type(value) is not Decimal:
        raise TypeError("Amounts must be Decimal, not %s" % type(value).__name__)


def _paid_through_expense(bill, payments, cutoff):
    paid = sum((p["amount"] for p in payments
                if p["bill_id"] == bill["id"] and p["paid_on"] <= cutoff), Decimal("0"))
    return min(paid, bill["amount"])


def cash_basis_expense(bills, payments, period_start, period_end):
    _iso_date(period_start, "period start")
    _iso_date(period_end, "period end")
    by_id = {b["id"]: b for b in bills}
    for bill in bills:
        _require_decimal_expense(bill["amount"])
    for payment in payments:
        _require_decimal_expense(payment["amount"])
        if payment["bill_id"] not in by_id:
            raise ValueError(f"Payment references unknown bill {payment['bill_id']!r}")
    day_before = (date.fromisoformat(period_start) - timedelta(days=1)).isoformat()
    result = {}
    for bill in bills:
        recognized = (_paid_through_expense(bill, payments, period_end)
                      - _paid_through_expense(bill, payments, day_before))
        if recognized:
            result[bill["account"]] = result.get(bill["account"], Decimal("0")) + recognized
    return result


@dataclass(frozen=True)
class CashBasisSummary:
    """Cash-basis totals from saved records. Every component is exact Decimal; events list the source."""
    start: str
    end: str
    receipts: Decimal
    refunds: Decimal
    credits: Decimal
    bill_payments: Decimal
    vendor_credits: Decimal
    merchant_fees: Decimal
    prepayments: Decimal
    events: tuple
    undated: tuple

    @property
    def revenue(self):
        return self.receipts - self.refunds - self.credits

    @property
    def expenses(self):
        return self.bill_payments - self.vendor_credits + self.merchant_fees + self.prepayments

    @property
    def net_income(self):
        return self.revenue - self.expenses


def _receivables_dict(receivables):
    if receivables is None:
        return {"documents": [], "fees": []}
    if hasattr(receivables, "to_dict"):
        receivables = receivables.to_dict()
    if not isinstance(receivables, dict):
        raise CashBasisError("saved receivables must be an object")
    docs = receivables.get("documents", [])
    fees = receivables.get("fees", [])
    if not isinstance(docs, list) or not isinstance(fees, list):
        raise CashBasisError("saved receivables documents and fees must be lists")
    return {"documents": docs, "fees": fees}


def _amount(value, label):
    try:
        number = Decimal(str(value))
    except Exception:
        raise CashBasisError(f"{label} is not a valid decimal amount") from None
    if not number.is_finite() or number < 0:
        raise CashBasisError(f"{label} must be a non-negative finite decimal")
    return number


def _dated_entry(row, label, amount_index=1, date_index=2):
    """Return (amount, date or ''). Accepts [id, amount, date] or a dict with amount and date."""
    if isinstance(row, dict):
        raw_date = row.get("date") or row.get("on") or row.get("posted_on") or ""
        return _amount(row.get("amount", "0"), label), str(raw_date).strip()
    if not isinstance(row, (list, tuple)) or len(row) <= amount_index:
        raise CashBasisError(f"{label} is malformed")
    raw_date = row[date_index] if len(row) > date_index else ""
    return _amount(row[amount_index], label), str(raw_date or "").strip()


def saved_cash_basis(receivables, start, end, *, prepaids=()):
    """Build cash-basis revenue and expense totals from saved AR/AP records, fees and prepaids.

    Receivables is a ReceivablesBook or its saved dict. Payments need their saved date. Credits and
    refunds count only when a date is present; undated rows are reported in `undated` and not
    guessed. Merchant fees use the saved deposit date. A prepaid uses its `paid_on` date when
    present, else its start_date as the saved cash date.
    """
    _iso_date(start, "period start")
    _iso_date(end, "period end")
    if start > end:
        raise CashBasisError("period start is after period end")
    data = _receivables_dict(receivables)
    receipts = refunds = credits = bills = vendor_credits = fees = prepaid_total = Decimal("0")
    events, undated = [], []
    ap_bills, ap_payments = [], []

    def add(kind, source_id, day, amount, basis=""):
        if not day:
            undated.append({"kind": kind, "id": str(source_id), "amount": str(amount)})
            return Decimal("0")
        _iso_date(day, f"{kind} date")
        event = {"kind": kind, "id": str(source_id), "date": day, "amount": str(amount)}
        if basis:
            event["date_basis"] = basis
        events.append(event)
        return amount if start <= day <= end else Decimal("0")

    for doc in data["documents"]:
        if not isinstance(doc, dict) or "id" not in doc:
            raise CashBasisError("a saved document is malformed")
        doc_id = doc["id"]
        kind = doc.get("kind")
        for row in doc.get("payments", []) or []:
            raw_date = row[2] if isinstance(row, (list, tuple)) and len(row) > 2 else ""
            amount = _amount(row[1] if isinstance(row, (list, tuple)) else row.get("amount"),
                             "payment amount")
            day = str(raw_date or "").strip()
            if kind == "AR":
                receipts += add("customer_payment", row[0] if isinstance(row, (list, tuple)) else row.get("id", ""),
                                day, amount)
            elif kind == "AP":
                # Record the bill and its payment for capped cash_basis_expense calculation below.
                if not any(item["id"] == doc_id for item in ap_bills):
                    ap_bills.append({"id": doc_id, "account": "bill_payments",
                                     "amount": _amount(doc.get("total", "0"), "bill total")})
                if not day:
                    undated.append({"kind": "bill_payment", "id": str(row[0] if isinstance(row, (list, tuple))
                                                                        else row.get("id", "")),
                                    "amount": str(amount)})
                else:
                    _iso_date(day, "bill payment date")
                    ap_payments.append({"bill_id": doc_id, "amount": amount, "paid_on": day})
        for row in doc.get("credits", []) or []:
            amount, day = _dated_entry(row, "credit amount")
            if kind == "AR":
                credits += add("customer_credit", row.get("id", "") if isinstance(row, dict) else row[0], day, amount)
            elif kind == "AP":
                vendor_credits += add("vendor_credit", row.get("id", "") if isinstance(row, dict) else row[0], day, amount)
        for row in doc.get("refunds", []) or []:
            if isinstance(row, dict):
                raw_date = row.get("date") or row.get("on") or row.get("posted_on") or ""
                amount = _amount(row.get("amount"), "refund amount")
                row_id = row.get("id") or row.get("refund_id", "")
            elif isinstance(row, (list, tuple)):
                amount = _amount(row[2] if len(row) > 2 else None, "refund amount")
                raw_date = row[3] if len(row) > 3 else ""
                row_id = row[0]
            else:
                raise CashBasisError("a saved refund is malformed")
            day = str(raw_date or "").strip()
            if kind == "AR":
                refunds += add("customer_refund", row_id, day, amount)
            elif kind == "AP":
                vendor_credits += add("vendor_refund", row_id, day, amount)

    # Cash paid for bills is capped at each bill total for all payments together, matching the
    # pure cash_basis_expense rule. Overpayments never become cash-basis expense.
    if ap_bills:
        paid = cash_basis_expense(ap_bills, ap_payments, start, end).get("bill_payments", Decimal("0"))
        bills += paid
        for item in ap_payments:
            if start <= item["paid_on"] <= end:
                events.append({"kind": "bill_payment", "id": item["bill_id"], "date": item["paid_on"],
                               "amount": str(item["amount"])})

    for row in data["fees"]:
        if not isinstance(row, dict):
            raise CashBasisError("a saved merchant fee is malformed")
        amount = _amount(row.get("fee", "0"), "merchant fee")
        fees += add("merchant_fee", row.get("deposit_id", ""), str(row.get("on", "") or "").strip(), amount)

    for row in prepaids or ():
        if not isinstance(row, dict):
            raise CashBasisError("a saved prepaid is malformed")
        cost = _amount(row.get("cost", "0"), "prepaid cost")
        paid_on = str(row.get("paid_on", "") or "").strip()
        day = paid_on or str(row.get("start_date", "") or "").strip()
        prepaid_total += add("prepaid", row.get("prepaid_id", ""), day, cost,
                             "paid_on" if paid_on else "start_date")

    return CashBasisSummary(start, end, receipts, refunds, credits, bills, vendor_credits,
                            fees, prepaid_total, tuple(events), tuple(undated))

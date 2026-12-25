"""Lessee lease schedules and the journals they produce (M14).

Two treatments are computed: an ASC 842-20 operating lease (a liability at the
present value of the remaining payments, a matching right-of-use asset, one
straight-line lease cost) and the short-term lease election (straight-line rent
only). Classification itself is aera.leases.classify_lease; a finance lease, or any
other treatment, is refused rather than guessed. Payments are monthly.
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from types import MappingProxyType

from aera.leases import LeaseError

LEASE_POLICIES = MappingProxyType({
    "asc842_operating": "ASC 842-20 lessee operating lease: a liability at the present value of "
                        "the remaining payments, a matching right-of-use asset, and one "
                        "straight-line lease cost over the remaining term",
    "short_term_straight_line": "ASC 842-20-25-2 short-term lease election: nothing on the balance "
                                "sheet except accrued or prepaid rent; cost straight-line over the term",
})
_CENT = Decimal("0.01")


def _cents(value):
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def _add_months(day, months):
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _present_value(payments, monthly_rate, timing):
    with localcontext() as context:
        context.prec = 40
        total, factor = Decimal(0), Decimal(1) + monthly_rate
        for index, payment in enumerate(payments):
            total += Decimal(payment) / factor ** (index + (1 if timing == "arrears" else 0))
        return _cents(total)


class LeaseAccounting:
    """One lessee lease: its declared terms, payments, modifications, termination
    and the journals they produce. Payments are monthly; the schedule is worked out
    again from the terms on every call, so a reopened lease gives the same figures."""

    def __init__(self, *, lease_id, policy, commencement, payments, timing, annual_rate_percent,
                 source_id, approved_by, company_id=None):
        if not isinstance(lease_id, str) or not lease_id.strip():
            raise LeaseError("Lease ID is required.")
        if policy not in LEASE_POLICIES:
            raise LeaseError("Aera computes only the asc842_operating and short_term_straight_line "
                             "treatments; record any other lease in LeaseBook as unsupported.")
        if type(commencement) is not date:
            raise LeaseError("Lease commencement is required.")
        if timing not in {"advance", "arrears"}:
            raise LeaseError("Payments are due in advance or in arrears.")
        amounts = self._payments(payments)
        if policy == "short_term_straight_line" and len(amounts) > 12:
            raise LeaseError("A short-term lease is 12 months or less.")
        rate = self._rate(annual_rate_percent, policy)
        if not all(isinstance(value, str) and value.strip() for value in (source_id, approved_by)):
            raise LeaseError("The lease terms need their source and who approved the treatment.")
        if company_id is not None and (not isinstance(company_id, str) or not company_id.strip()):
            raise LeaseError("Lease company ID must be nonempty when supplied.")
        self.lease_id, self.policy, self.commencement, self.timing = (
            lease_id.strip(), policy, commencement, timing)
        self.company_id = company_id.strip() if company_id else None
        self._terms = {"payments": amounts, "annual_rate_percent": rate,
                       "source_id": source_id.strip(), "approved_by": approved_by.strip()}
        self._sources = {source_id.strip()}
        self._modifications = []
        self._payments_made = {}
        self._termination = None
        self._events = []

    @staticmethod
    def _payments(payments):
        if not isinstance(payments, (tuple, list)) or not payments:
            raise LeaseError("List each month's payment.")
        amounts = []
        for value in payments:
            if not isinstance(value, str):
                raise LeaseError("Lease payments must be exact decimal strings.")
            try:
                amount = Decimal(value)
            except InvalidOperation as error:
                raise LeaseError("Lease payment is invalid.") from error
            if not amount.is_finite() or amount < 0:
                raise LeaseError("Lease payments must be zero or more.")
            amounts.append(format(_cents(amount), "f"))
        if not any(Decimal(value) for value in amounts):
            raise LeaseError("A lease needs at least one payment above zero.")
        return tuple(amounts)

    @staticmethod
    def _rate(value, policy):
        if policy == "short_term_straight_line":
            if value not in (None, "0"):
                raise LeaseError("A short-term lease isn't discounted; leave the rate out.")
            return "0"
        try:
            rate = Decimal(value)
        except (InvalidOperation, TypeError) as error:
            raise LeaseError("An operating lease needs its discount rate.") from error
        if not rate.is_finite() or rate < 0 or rate > 100:
            raise LeaseError("The discount rate must be 0 to 100 percent.")
        return format(rate, "f")

    def _source(self, source_id):
        if not isinstance(source_id, str) or not source_id.strip():
            raise LeaseError("A source ID is required.")
        if source_id.strip() in self._sources:
            raise LeaseError("That source ID is already used on this lease.")
        return source_id.strip()

    # Dates of each month.

    def period_start(self, index):
        return _add_months(self.commencement, index)

    def period_end(self, index):
        return _add_months(self.commencement, index + 1) - timedelta(days=1)

    def due_date(self, index):
        return self.period_start(index) if self.timing == "advance" else self.period_end(index)

    @property
    def term_months(self):
        last = self._modifications[-1] if self._modifications else None
        return (last["from_period"] + len(last["payments"])) if last else len(self._terms["payments"])

    # The schedule.

    def _segments(self):
        segments = [{"from_period": 0, "payments": self._terms["payments"],
                     "annual_rate_percent": self._terms["annual_rate_percent"]}]
        segments += [dict(item) for item in self._modifications]
        return segments

    def schedule(self):
        """Each month's due payment, interest, lease cost, asset amortization and the
        closing liability and right-of-use asset."""
        rows, liability, asset, paid, cost_to_date = [], Decimal(0), Decimal(0), Decimal(0), Decimal(0)
        opening = {}
        segments = self._segments()
        for number, segment in enumerate(segments):
            payments = [Decimal(value) for value in segment["payments"]]
            monthly = Decimal(segment["annual_rate_percent"]) / 1200
            start = segment["from_period"]
            if self.policy == "asc842_operating":
                remeasured = _present_value(payments, monthly, self.timing)
                adjustment = remeasured - liability
                liability, asset = remeasured, asset + adjustment
                if asset < 0:
                    raise LeaseError("The remeasurement would take the right-of-use asset below zero; "
                                     "that is a partial termination, which Aera doesn't compute.")
            opening[number] = {"period": start, "liability": format(liability, "f"),
                               "right_of_use": format(asset, "f"),
                               "adjustment": format(liability - (Decimal(rows[-1]["liability"]) if rows
                                                                 else Decimal(0)), "f")}
            remaining_cost = sum(payments, Decimal(0)) + asset - liability
            count = len(payments)
            for offset, payment in enumerate(payments):
                index = start + offset
                cost = (_cents(remaining_cost * (offset + 1) / count)
                        - _cents(remaining_cost * offset / count))
                if self.policy == "asc842_operating":
                    if self.timing == "advance":
                        liability -= payment
                        interest = _cents(liability * monthly)
                        liability += interest
                    else:
                        interest = _cents(liability * monthly)
                        liability += interest - payment
                    if offset == count - 1:  # the last month takes the rounding
                        interest -= liability
                        liability = Decimal("0.00")
                    amortization = cost - interest
                    asset -= amortization
                else:
                    interest, amortization = Decimal(0), Decimal(0)
                    liability += cost - payment  # accrued (or, below zero, prepaid) rent
                paid += payment
                cost_to_date += cost
                rows.append({"period": index + 1, "period_start": self.period_start(index),
                             "period_end": self.period_end(index), "due_date": self.due_date(index),
                             "payment": format(payment, "f"), "interest": format(interest, "f"),
                             "lease_cost": format(cost, "f"),
                             "right_of_use_amortization": format(amortization, "f"),
                             "liability": format(liability, "f"), "right_of_use": format(asset, "f")})
            if number + 1 < len(segments):
                cut = segments[number + 1]["from_period"]
                kept = [row for row in rows if row["period"] <= cut]
                if len(kept) != cut:
                    raise LeaseError("A modification must start inside the term.")
                rows = kept
                liability = Decimal(rows[-1]["liability"]) if rows else Decimal(0)
                asset = Decimal(rows[-1]["right_of_use"]) if rows else Decimal(0)
        return MappingProxyType({"lease_id": self.lease_id, "policy": self.policy,
                                 "measurements": tuple(MappingProxyType(item) for item in opening.values()),
                                 "periods": tuple(MappingProxyType(row) for row in rows),
                                 "total_payments": format(sum((Decimal(row["payment"]) for row in rows),
                                                              Decimal(0)), "f"),
                                 "total_cost": format(sum((Decimal(row["lease_cost"]) for row in rows),
                                                          Decimal(0)), "f")})

    def balances_after(self, periods_done):
        """Liability and right-of-use asset after a number of whole months."""
        schedule = self.schedule()
        if periods_done == 0:
            first = schedule["measurements"][0]
            return Decimal(first["liability"]) if self.policy == "asc842_operating" else Decimal(0), \
                Decimal(first["right_of_use"])
        row = schedule["periods"][periods_done - 1]
        return Decimal(row["liability"]), Decimal(row["right_of_use"])

    # Payments, modifications and termination.

    def record_payment(self, period, *, paid_on, amount, source_id):
        """Record the bank payment of one month's rent; it must match the terms."""
        rows = self.schedule()["periods"]
        if type(period) is not int or not 1 <= period <= len(rows):
            raise LeaseError("That month isn't in the lease term.")
        if period in self._payments_made:
            raise LeaseError("That month's payment is already recorded.")
        if self._termination is not None and self.due_date(period - 1) >= self._termination["terminated_on"]:
            raise LeaseError("The lease was terminated before that payment was due.")
        if type(paid_on) is not date or paid_on < self.commencement:
            raise LeaseError("Payment date is invalid.")
        due = rows[period - 1]
        try:
            stated = _cents(Decimal(amount))
        except (InvalidOperation, TypeError) as error:
            raise LeaseError("Payment amount is invalid.") from error
        if stated != Decimal(due["payment"]):
            raise LeaseError(f"The terms say {due['payment']} is due for month {period}, not "
                             f"{format(stated, 'f')}; record a modification if the terms changed.")
        record = {"period": period, "paid_on": paid_on, "amount": due["payment"],
                  "due_date": due["due_date"], "source_id": self._source(source_id)}
        self._sources.add(record["source_id"])
        self._payments_made[period] = record
        self._events.append({"event": "payment", "period": period, "paid_on": paid_on.isoformat(),
                             "amount": amount, "source_id": record["source_id"]})
        return MappingProxyType(dict(record))

    def payments_made(self):
        """Recorded payments in month order, with their bank source link."""
        return tuple(MappingProxyType({"period": period, "paid_on": record["paid_on"].isoformat(),
                                       "amount": record["amount"], "due_date": record["due_date"].isoformat(),
                                       "source_id": record["source_id"]})
                     for period, record in sorted(self._payments_made.items()))

    def modify(self, *, effective_period, payments, annual_rate_percent, source_id, reason, approved_by,
               posted=()):
        """Change the remaining payments after some completed months (ASC 842-10-25-8,
        a modification that is not a separate contract): effective_period is the number of
        months kept unchanged, so the new payments start at month effective_period + 1.
        The liability is remeasured at the revised rate and the right-of-use asset moves
        by the same amount. Payments may not run past the original lease term."""
        if self._termination is not None:
            raise LeaseError("A terminated lease can't be modified.")
        if type(effective_period) is not int or not 1 <= effective_period < self.term_months:
            raise LeaseError("A modification starts at a month after the first, inside the term.")
        previous = self._modifications[-1]["from_period"] if self._modifications else 0
        if effective_period <= previous:
            raise LeaseError("Modifications must be in date order.")
        if any(period > effective_period for period in self._payments_made) or any(
                key.split(":")[0] in {"payment", "cost"} and int(key.split(":")[1]) > effective_period
                for key in posted):
            raise LeaseError("Months from the modification on already have payments or journals.")
        if not all(isinstance(value, str) and value.strip() for value in (reason, approved_by)):
            raise LeaseError("A modification needs its reason and who approved it.")
        amounts = self._payments(payments)
        if effective_period + len(amounts) > self.term_months:
            raise LeaseError("The modified payments run past the end of the lease term. A term extension "
                             "is a separate reassessment and is not done here.")
        if self.policy == "short_term_straight_line" and effective_period + len(amounts) > 12:
            raise LeaseError("The modified term is longer than 12 months, so it isn't short-term "
                             "any more; that reassessment is done by hand.")
        rate = self._rate(annual_rate_percent, self.policy)
        source = self._source(source_id)
        change = {"from_period": effective_period, "payments": amounts, "annual_rate_percent": rate,
                  "effective_on": self.period_start(effective_period), "source_id": source,
                  "reason": reason.strip(), "approved_by": approved_by.strip()}
        self._modifications.append(change)
        try:
            self.schedule()
        except LeaseError:
            self._modifications.pop()
            raise
        self._sources.add(source)
        self._events.append({"event": "modify", "effective_period": effective_period,
                             "payments": list(amounts), "annual_rate_percent": annual_rate_percent,
                             "source_id": source, "reason": change["reason"],
                             "approved_by": change["approved_by"]})
        return MappingProxyType(dict(change))

    @property
    def modifications(self):
        return tuple(MappingProxyType(dict(item)) for item in self._modifications)

    def terminate(self, *, after_period, penalty="0", source_id, reason, posted=()):
        """End the whole lease after a month: clear the liability and the asset, pay
        any penalty, and take the difference to gain or loss."""
        if self._termination is not None:
            raise LeaseError("The lease is already terminated.")
        if type(after_period) is not int or not 1 <= after_period < self.term_months:
            raise LeaseError("A termination follows a month inside the term.")
        if any(period > after_period for period in self._payments_made) or any(
                key.split(":")[0] in {"payment", "cost"} and int(key.split(":")[1]) > after_period
                for key in posted):
            raise LeaseError("Months after the termination already have payments or journals.")
        if self._modifications and self._modifications[-1]["from_period"] > after_period:
            raise LeaseError("The termination comes before a recorded modification.")
        if not isinstance(reason, str) or not reason.strip():
            raise LeaseError("A termination needs its reason.")
        try:
            fee = _cents(Decimal(penalty))
        except (InvalidOperation, TypeError) as error:
            raise LeaseError("Termination penalty is invalid.") from error
        if fee < 0:
            raise LeaseError("Termination penalty can't be negative.")
        liability, asset = self.balances_after(after_period)
        source = self._source(source_id)
        self._sources.add(source)
        self._termination = {"after_period": after_period,
                             "terminated_on": self.period_start(after_period),
                             "liability": format(liability, "f"), "right_of_use": format(asset, "f"),
                             "penalty": format(fee, "f"),
                             "gain_or_loss": format(liability - asset - fee, "f"),
                             "source_id": source, "reason": reason.strip()}
        self._events.append({"event": "terminate", "after_period": after_period, "penalty": penalty,
                             "source_id": source, "reason": reason.strip()})
        return MappingProxyType(dict(self._termination))

    @property
    def termination(self):
        return MappingProxyType(dict(self._termination)) if self._termination else None

    def reconcile_payments(self, through):
        """Every payment due through a date against what was recorded."""
        if type(through) is not date:
            raise LeaseError("Reconciliation date is required.")
        last = self._termination["after_period"] if self._termination else None
        rows = []
        for row in self.schedule()["periods"]:
            if row["due_date"] > through or (last is not None and row["period"] > last):
                continue
            made = self._payments_made.get(row["period"])
            rows.append(MappingProxyType({
                "period": row["period"], "due_date": row["due_date"].isoformat(), "due": row["payment"],
                "paid": made["amount"] if made else None,
                "paid_on": made["paid_on"].isoformat() if made else None,
                "days_late": (made["paid_on"] - row["due_date"]).days if made else None,
                "missing": made is None and Decimal(row["payment"]) > 0}))
        return MappingProxyType({"lease_id": self.lease_id, "through": through.isoformat(),
                                 "payments": tuple(rows),
                                 "missing": tuple(row["period"] for row in rows if row["missing"]),
                                 "reconciled": not any(row["missing"] for row in rows)})

    # Journals.

    def journal(self, journal_id):
        """(posted_on, [(role, value)]) for one journal: commencement, payment:N,
        cost:N or termination. Positive values are debits."""
        schedule = self.schedule()
        kind, _, number = journal_id.partition(":")
        if kind == "commencement" and not number:
            if self.policy != "asc842_operating":
                raise LeaseError("A short-term lease has no commencement journal.")
            amount = Decimal(schedule["measurements"][0]["liability"])
            return self.commencement, [("right_of_use", amount), ("liability", -amount)]
        if kind == "remeasurement" and number.isdigit():
            measure = next((item for item in schedule["measurements"][1:]
                            if item["period"] == int(number)), None)
            if measure is None or self.policy != "asc842_operating":
                raise LeaseError("There is no remeasurement starting at that month.")
            amount = Decimal(measure["adjustment"])
            if not amount:
                raise LeaseError("That remeasurement didn't change the liability.")
            return self.period_start(int(number)), [("right_of_use", amount), ("liability", -amount)]
        if kind in {"payment", "cost"} and number.isdigit():
            period = int(number)
            rows = schedule["periods"]
            if not 1 <= period <= len(rows) or (self._termination
                                                and period > self._termination["after_period"]):
                raise LeaseError("That month isn't in the lease term.")
            row = rows[period - 1]
            if kind == "payment":
                made = self._payments_made.get(period)
                if made is None:
                    raise LeaseError("Record that month's payment first.")
                amount = Decimal(made["amount"])
                return made["paid_on"], [("liability", amount), ("cash", -amount)]
            lines = [("expense", Decimal(row["lease_cost"]))]
            if self.policy == "asc842_operating":
                lines += [("right_of_use", -Decimal(row["right_of_use_amortization"])),
                          ("liability", -Decimal(row["interest"]))]
            else:
                lines += [("liability", -Decimal(row["lease_cost"]))]
            return row["period_end"], [line for line in lines if line[1]]
        if kind == "termination" and not number:
            ended = self._termination
            if ended is None:
                raise LeaseError("The lease hasn't been terminated.")
            lines = [("liability", Decimal(ended["liability"])),
                     ("right_of_use", -Decimal(ended["right_of_use"])),
                     ("cash", -Decimal(ended["penalty"]))]
            result = Decimal(ended["gain_or_loss"])
            lines.append(("gain", -result) if result > 0 else ("loss", -result))
            return ended["terminated_on"], [line for line in lines if line[1]]
        raise LeaseError("Unknown lease journal.")

    def reconcile_ledger(self, through_period, *, posted, ledger_liability, ledger_right_of_use):
        """Tie the schedule after a month to the journals posted so far (journal ids)
        and to the ledger's lease liability (shown positive) and right-of-use balances."""
        if type(through_period) is not int or through_period < 0:
            raise LeaseError("Say how many months to tie out.")
        if self._termination and through_period > self._termination["after_period"]:
            liability = asset = Decimal("0.00")
        else:
            liability, asset = self.balances_after(through_period)
        totals = {}
        for journal_id in posted:
            for role, value in self.journal(journal_id)[1]:
                totals[role] = totals.get(role, Decimal(0)) + value
        posted_liability = -totals.get("liability", Decimal(0))
        posted_asset = totals.get("right_of_use", Decimal(0))
        ledger_l, ledger_a = Decimal(ledger_liability), Decimal(ledger_right_of_use)
        return MappingProxyType({
            "lease_id": self.lease_id, "through_period": through_period,
            "scheduled_liability": format(liability, "f"), "posted_liability": format(posted_liability, "f"),
            "ledger_liability": format(ledger_l, "f"),
            "scheduled_right_of_use": format(asset, "f"), "posted_right_of_use": format(posted_asset, "f"),
            "ledger_right_of_use": format(ledger_a, "f"),
            "reconciled": liability == posted_liability == ledger_l and asset == posted_asset == ledger_a})

    # Saving.

    def to_payload(self):
        return {"schema_version": 1, "lease_id": self.lease_id, "policy": self.policy,
                "commencement": self.commencement.isoformat(), "timing": self.timing,
                "payments": list(self._terms["payments"]),
                "annual_rate_percent": self._terms["annual_rate_percent"],
                "source_id": self._terms["source_id"], "approved_by": self._terms["approved_by"],
                "company_id": self.company_id, "events": [dict(event) for event in self._events]}

    @classmethod
    def from_payload(cls, payload):
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise LeaseError("Saved lease has an unsupported shape.")
        try:
            lease = cls(lease_id=payload["lease_id"], policy=payload["policy"],
                        commencement=date.fromisoformat(payload["commencement"]),
                        payments=tuple(payload["payments"]), timing=payload["timing"],
                        annual_rate_percent=(None if payload["policy"] == "short_term_straight_line"
                                             else payload["annual_rate_percent"]),
                        source_id=payload["source_id"], approved_by=payload["approved_by"],
                        company_id=payload["company_id"])
            for event in payload["events"]:
                values = {key: value for key, value in event.items() if key != "event"}
                if event["event"] == "payment":
                    lease.record_payment(values.pop("period"), paid_on=date.fromisoformat(values.pop("paid_on")),
                                         **values)
                elif event["event"] == "modify":
                    lease.modify(**values)
                elif event["event"] == "terminate":
                    lease.terminate(**values)
                else:
                    raise LeaseError("Saved lease has an unknown event.")
        except LeaseError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise LeaseError("Saved lease is incomplete or invalid.") from error
        if lease.to_payload() != payload:
            raise LeaseError("Saved lease does not match its replayed history.")
        return lease


def book_tax_worksheet(lease):
    """Per-month book lease cost beside the cash rent paid, for tax preparation.

    This is a worksheet from the same schedule the journals use. It does not decide
    whether rent is deductible or how a tax return treats it, and it posts nothing.
    Rows stop at a recorded termination.
    """
    periods = lease.schedule()["periods"]
    ended = lease.termination
    stop = ended["after_period"] if ended is not None else len(periods)
    rows, cumulative = [], Decimal("0")
    for row in periods[:stop]:
        book = Decimal(row["lease_cost"])
        rent = Decimal(row["payment"])
        difference = book - rent
        cumulative += difference
        rows.append(MappingProxyType({
            "period": row["period"], "due_date": row["due_date"],
            "book_cost": format(book, "f"), "cash_rent": format(rent, "f"),
            "difference": format(difference, "f"), "cumulative_difference": format(cumulative, "f")}))
    return tuple(rows)



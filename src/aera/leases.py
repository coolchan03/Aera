"""Explicit lease-policy records; unsupported treatments fail closed."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class LeaseError(ValueError):
    pass


@dataclass(frozen=True)
class LeasePolicyRecord:
    lease_id: str
    commencement: date
    status: str
    policy_id: str | None
    reason: str | None
    source_id: str


def _money(value):
    if not isinstance(value, str):
        raise LeaseError("Lease payment must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise LeaseError("Lease payment is invalid.") from error
    if not amount.is_finite() or amount <= 0:
        raise LeaseError("Lease payment must be positive and finite.")
    return format(amount, "f")


class LeaseBook:
    def __init__(self):
        self._leases = {}
        self._payments = {}
        self._modifications = {}
        self._terminations = {}
        self._sources = set()

    @staticmethod
    def _lease_key(lease_id):
        if not isinstance(lease_id, str) or not lease_id.strip():
            raise LeaseError("Lease ID is required.")
        return lease_id.strip()

    @property
    def leases(self):
        return tuple(self._leases[key] for key in sorted(self._leases))

    def _source_in_use(self, lease_id, source_id):
        if self._leases[lease_id].source_id == source_id:
            return True
        if any(row["source_id"] == source_id for row in self._payments.get(lease_id, ())):
            return True
        if any(row["source_id"] == source_id for row in self._modifications.get(lease_id, ())):
            return True
        return self._terminations.get(lease_id, {}).get("source_id") == source_id

    def record(self, *, lease_id, commencement, source_id, supported=False, policy_id=None, reason=None):
        if not all(isinstance(value, str) and value.strip() for value in (lease_id, source_id)):
            raise LeaseError("Lease and source IDs are required.")
        if not isinstance(supported, bool):
            raise LeaseError("Lease support status must be a boolean.")
        if not isinstance(commencement, date):
            raise LeaseError("Lease commencement is required.")
        key = lease_id.strip()
        if key in self._leases:
            raise LeaseError("Lease ID already exists.")
        source = source_id.strip()
        if source in self._sources:
            raise LeaseError("Lease source ID already exists.")
        if supported:
            if not isinstance(policy_id, str) or not policy_id.strip():
                raise LeaseError("Supported lease treatments require a policy ID.")
            status, effective_policy, effective_reason = "supported", policy_id.strip(), None
        else:
            if not isinstance(reason, str) or not reason.strip():
                raise LeaseError("Unsupported lease treatments require a reason.")
            status, effective_policy, effective_reason = "unavailable", None, reason.strip()
        record = LeasePolicyRecord(key, commencement, status, effective_policy,
                                   effective_reason, source)
        self._leases[key] = record
        self._sources.add(source)
        return record

    def add_payment(self, lease_id, payment_date, amount, source_id):
        lease_id = self._lease_key(lease_id)
        lease = self._leases.get(lease_id)
        if lease is None:
            raise LeaseError("Lease was not found.")
        if lease_id in self._terminations:
            raise LeaseError("Terminated leases cannot receive payments.")
        if not isinstance(payment_date, date) or payment_date < lease.commencement:
            raise LeaseError("Lease payment date is invalid.")
        if self._payments.get(lease_id) and payment_date < self._payments[lease_id][-1]["payment_date"]:
            raise LeaseError("Lease payments must be chronological.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise LeaseError("Lease payment source ID is required.")
        source = source_id.strip()
        if source in self._sources:
            raise LeaseError("Lease source ID already exists.")
        if any(row["source_id"] == source for row in self._payments.get(lease_id, ())):
            raise LeaseError("Lease payment source ID already exists.")
        row = MappingProxyType({"lease_id": lease_id, "payment_date": payment_date,
                                "amount": _money(amount), "source_id": source})
        self._payments.setdefault(lease_id, []).append(row)
        self._sources.add(source)
        return row

    def modify(self, lease_id, effective_on, source_id, reason):
        lease_id = self._lease_key(lease_id)
        lease = self._leases.get(lease_id)
        if lease is None:
            raise LeaseError("Lease was not found.")
        if lease_id in self._terminations:
            raise LeaseError("Terminated leases cannot be modified.")
        if not isinstance(effective_on, date) or effective_on < lease.commencement:
            raise LeaseError("Lease modification date is invalid.")
        if any(row["payment_date"] > effective_on for row in self._payments.get(lease_id, ())):
            raise LeaseError("Lease modification must follow all recorded payments.")
        if not all(isinstance(value, str) and value.strip() for value in (source_id, reason)):
            raise LeaseError("Lease modification source and reason are required.")
        source = source_id.strip()
        if source in self._sources:
            raise LeaseError("Lease source ID already exists.")
        if self._source_in_use(lease_id, source):
            raise LeaseError("Lease source ID already exists.")
        if any(row["effective_on"] > effective_on for row in self._modifications.get(lease_id, ())):
            raise LeaseError("Lease modifications must be chronological.")
        if any(row["effective_on"] == effective_on for row in self._modifications.get(lease_id, ())):
            raise LeaseError("Lease modification date already exists.")
        row = MappingProxyType({"lease_id": lease_id, "effective_on": effective_on,
                                "source_id": source, "reason": reason.strip()})
        self._modifications.setdefault(lease_id, []).append(row)
        self._sources.add(source)
        return row

    def terminate(self, lease_id, terminated_on, source_id, reason):
        lease_id = self._lease_key(lease_id)
        lease = self._leases.get(lease_id)
        if lease is None:
            raise LeaseError("Lease was not found.")
        if lease_id in self._terminations:
            raise LeaseError("Lease has already been terminated.")
        if not isinstance(terminated_on, date) or terminated_on < lease.commencement:
            raise LeaseError("Lease termination date is invalid.")
        if (any(row["effective_on"] > terminated_on for row in self._modifications.get(lease_id, ())) or
                any(row["payment_date"] > terminated_on for row in self._payments.get(lease_id, ()) )):
            raise LeaseError("Lease termination must follow all recorded lifecycle events.")
        if not all(isinstance(value, str) and value.strip() for value in (source_id, reason)):
            raise LeaseError("Lease termination source and reason are required.")
        source = source_id.strip()
        if source in self._sources:
            raise LeaseError("Lease source ID already exists.")
        if self._source_in_use(lease_id, source):
            raise LeaseError("Lease source ID already exists.")
        row = MappingProxyType({"lease_id": lease_id, "terminated_on": terminated_on,
                                "source_id": source, "reason": reason.strip()})
        self._terminations[lease_id] = row
        self._sources.add(source)
        return row

    def payments(self, lease_id):
        lease_id = self._lease_key(lease_id)
        if lease_id not in self._leases:
            raise LeaseError("Lease was not found.")
        return tuple(self._payments.get(lease_id, ()))

    def modifications(self, lease_id):
        lease_id = self._lease_key(lease_id)
        if lease_id not in self._leases:
            raise LeaseError("Lease was not found.")
        return tuple(self._modifications.get(lease_id, ()))

    def termination(self, lease_id):
        lease_id = self._lease_key(lease_id)
        if lease_id not in self._leases:
            raise LeaseError("Lease was not found.")
        return self._terminations.get(lease_id)

    def payment_summary(self, lease_id):
        lease_id = self._lease_key(lease_id)
        rows = self.payments(lease_id)
        return MappingProxyType({"lease_id": lease_id, "payment_count": len(rows),
                                 "total_paid": format(sum((Decimal(row["amount"]) for row in rows), Decimal("0")), "f"),
                                 "source_ids": tuple(row["source_id"] for row in rows)})

    def lifecycle(self, lease_id):
        lease_id = self._lease_key(lease_id)
        lease = self._leases.get(lease_id)
        if lease is None:
            raise LeaseError("Lease was not found.")
        return MappingProxyType({"lease": lease, "payments": self.payments(lease_id),
                                 "modifications": self.modifications(lease_id),
                                 "termination": self.termination(lease_id)})


# Lessee lease accounting under a declared policy (M14.04).
#
# Two treatments are computed; everything else (finance leases, lessor
# accounting, partial terminations, initial direct costs, incentives, variable
# payments) is refused with a reason rather than guessed.

from contextlib import closing
import calendar
import hashlib
import json
from pathlib import Path
import sqlite3
from datetime import timedelta
from decimal import ROUND_HALF_UP, localcontext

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
        self._receipts = {}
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

    def modify(self, *, effective_period, payments, annual_rate_percent, source_id, reason, approved_by):
        """Change the remaining payments from the start of a month (ASC 842-10-25-8,
        a modification that is not a separate contract): the liability is remeasured
        at the revised rate and the right-of-use asset moves by the same amount."""
        if self._termination is not None:
            raise LeaseError("A terminated lease can't be modified.")
        if type(effective_period) is not int or not 1 <= effective_period < self.term_months:
            raise LeaseError("A modification starts at a month after the first, inside the term.")
        previous = self._modifications[-1]["from_period"] if self._modifications else 0
        if effective_period <= previous:
            raise LeaseError("Modifications must be in date order.")
        if any(period > effective_period for period in self._payments_made) or any(
                key.split(":")[0] in {"payment", "cost"} and int(key.split(":")[1]) > effective_period
                for key in self._receipts):
            raise LeaseError("Months from the modification on already have payments or journals.")
        if not all(isinstance(value, str) and value.strip() for value in (reason, approved_by)):
            raise LeaseError("A modification needs its reason and who approved it.")
        amounts = self._payments(payments)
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

    def terminate(self, *, after_period, penalty="0", source_id, reason):
        """End the whole lease after a month: clear the liability and the asset, pay
        any penalty, and take the difference to gain or loss."""
        if self._termination is not None:
            raise LeaseError("The lease is already terminated.")
        if type(after_period) is not int or not 1 <= after_period < self.term_months:
            raise LeaseError("A termination follows a month inside the term.")
        if any(period > after_period for period in self._payments_made) or any(
                key.split(":")[0] in {"payment", "cost"} and int(key.split(":")[1]) > after_period
                for key in self._receipts):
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

    @property
    def ledger_receipts(self):
        return MappingProxyType({key: MappingProxyType(dict(value)) for key, value in self._receipts.items()})

    def record_ledger_receipt(self, journal_id, receipt):
        posted_on, lines = self.journal(journal_id)
        required = {"command_id", "generation", "payload_hash", "native_transaction_id",
                    "posted_on", "splits"}
        if not isinstance(receipt, dict) or set(receipt) != required:
            raise LeaseError("A lease ledger receipt has an unsupported shape.")
        record = json.loads(json.dumps(receipt, sort_keys=True))
        if record["posted_on"] != posted_on.isoformat():
            raise LeaseError("A lease journal posts on its own date.")
        if sorted(Decimal(split["value"]) for split in record["splits"]) != sorted(
                value for _role, value in lines):
            raise LeaseError("The receipt's amounts don't match the lease journal.")
        prior = self._receipts.get(journal_id)
        if prior is not None:
            if prior != record:
                raise LeaseError("This lease journal already has a different ledger receipt.")
            return MappingProxyType(dict(prior))
        self._receipts[journal_id] = record
        self._events.append({"event": "ledger_receipt", "journal_id": journal_id, "receipt": record})
        return MappingProxyType(dict(record))

    def reconcile_ledger(self, through_period, *, ledger_liability, ledger_right_of_use):
        """Tie the schedule after a month to the posted journals and the ledger's
        lease liability (a credit, so a positive figure) and right-of-use balances."""
        liability, asset = (self.balances_after(through_period) if not self._termination
                            or through_period <= self._termination["after_period"]
                            else (Decimal(0), Decimal(0)))
        posted_liability = posted_asset = Decimal(0)
        accounts = {}
        for receipt in self._receipts.values():
            for split in receipt["splits"]:
                role = split["memo"].rsplit(" ", 1)[-1]
                accounts.setdefault(role, Decimal(0))
                accounts[role] += Decimal(split["value"])
        posted_liability = -accounts.get("liability", Decimal(0))
        posted_asset = accounts.get("right_of_use", Decimal(0))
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
                elif event["event"] == "ledger_receipt":
                    lease.record_ledger_receipt(values["journal_id"], values["receipt"])
                else:
                    raise LeaseError("Saved lease has an unknown event.")
        except LeaseError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise LeaseError("Saved lease is incomplete or invalid.") from error
        if lease.to_payload() != payload:
            raise LeaseError("Saved lease does not match its replayed history.")
        return lease


class SQLiteLeaseStore:
    """Revision-checked, integrity-hashed storage for leases."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS lease (lease_id TEXT PRIMARY KEY,"
                               " revision INTEGER NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL)")

    def load(self, lease_id):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            row = connection.execute("SELECT revision,payload,digest FROM lease WHERE lease_id=?",
                                     (lease_id,)).fetchone()
        if row is None:
            raise LeaseError("Lease was not found.")
        revision, payload, digest = row
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
            raise LeaseError("Saved lease failed its integrity check.")
        lease = LeaseAccounting.from_payload(json.loads(payload))
        lease._store_revision = revision
        return lease

    def save(self, lease):
        if not isinstance(lease, LeaseAccounting):
            raise LeaseError("A lease is required.")
        payload = json.dumps(lease.to_payload(), sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        expected = getattr(lease, "_store_revision", 0)
        with closing(sqlite3.connect(self.path, timeout=10)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT revision FROM lease WHERE lease_id=?",
                                     (lease.lease_id,)).fetchone()
            current = row[0] if row else 0
            if current != expected:
                raise LeaseError("Lease changed since it was opened; reload before saving.")
            connection.execute("INSERT OR REPLACE INTO lease VALUES (?,?,?,?)",
                               (lease.lease_id, current + 1, payload, digest))
        lease._store_revision = current + 1
        return current + 1

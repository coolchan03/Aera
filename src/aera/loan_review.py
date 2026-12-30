"""Loan payment review for bank-feed lines: suggestion, manual override, approval and idempotent posting.

Read-only review functions (`suggest_loans`, `review_payment`, `schedule_rows`, `active_rule`,
`approval_history`) never write. `approve_rule` saves an approved automatic split rule for a loan, with
the schedule figures it was approved against. `post_payment` posts one approved split through the ledger
engine boundary, matches the bank line to that entry and records the approval in the company file.

Principal always reduces the loan and is never expensed by default. Interest and fees go to the expense
accounts chosen by the user; escrow goes to an asset account. Suggested, manual and automatic splits all
need an explicit approver and source before anything posts. A repeated call for the same line and payment
never posts a second time.

All amounts use exact Decimal arithmetic. Nothing here keeps a second ledger.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re

from aera import bank_review, security
from aera.bank_lines import BankLineError
from aera.bank_review import BankReviewError
from aera.company_records import load_state, update_group
from aera.loan_split_plan import MODES
from aera.loans import LoanError, allocate_payment
from aera.storage import CompanyStore
from aera.ui import book_links, services

CENT = Decimal("0.01")
APPROVAL_KIND = "loan_split_approval"
SUPPORTED_MODES = MODES
MODE_LABELS = {"suggested": "Suggested split (needs approval)",
               "manual": "Manual override (needs approval)",
               "automatic": "Approved automatic rule"}
_STOP_WORDS = frozenset({"the", "and", "for", "of", "a", "an", "to", "in", "on"})
_NOTHING_POSTED = "Nothing was posted."


class LoanReviewError(ValueError):
    """A loan payment split was refused. Nothing was written."""


@dataclass(frozen=True)
class LoanCandidate:
    """A loan that looks like a bank line, with the period and expected payment it suggests."""
    loan_id: str
    name: str
    reason: str
    period: object  # int or None
    expected_payment: object  # Decimal or None
    score: int


@dataclass(frozen=True)
class LoanReview:
    """What the user sees before approving a split. Nothing has been written by building this."""
    loan_id: str
    loan_name: str
    provider_id: str
    line_date: str
    line_description: str
    bank_amount: Decimal
    period: int
    periods: int
    due: str
    rate: Decimal
    mode: str
    fees: Decimal
    escrow: Decimal
    interest: Decimal
    principal: Decimal
    total: Decimal
    scheduled_payment: Decimal
    scheduled_interest: Decimal
    scheduled_principal: Decimal
    scheduled_balance: Decimal
    expected_total: Decimal
    needs_approval: bool
    can_post: bool
    blockers: tuple = ()
    warnings: tuple = ()
    notes: tuple = ()
    rule_matches: bool = False
    rule: object = None  # dict or None
    schedule: tuple = ()

    def issue_lines(self):
        """Plain lines for the warning area: blockers first, then warnings, then notes."""
        lines = [f"Cannot post: {item}" for item in self.blockers]
        lines += [f"Warning: {item}" for item in self.warnings]
        lines += list(self.notes)
        return lines


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _percent(rate):
    return format((Decimal(rate) * 100).normalize(), "f") + "%"


def _money(value, label):
    """An exact amount with at most two decimal places. Booleans, floats and text that is not a number are refused."""
    if isinstance(value, bool) or not isinstance(value, (str, Decimal, int)):
        raise LoanReviewError(f"{label} must be an exact decimal amount, not {type(value).__name__}.")
    text = str(value).strip()
    if not text:
        raise LoanReviewError(f"{label} is required.")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise LoanReviewError(f"{label} must be a decimal amount.") from None
    if not number.is_finite():
        raise LoanReviewError(f"{label} must be finite.")
    if number != number.quantize(CENT):
        raise LoanReviewError(f"{label} can have at most two decimal places.")
    return number.quantize(CENT)


def _rate(value, label="Rate"):
    if isinstance(value, bool) or not isinstance(value, (str, Decimal)):
        raise LoanReviewError(f"{label} must be a decimal rate.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise LoanReviewError(f"{label} must be a decimal rate.") from None
    if not number.is_finite() or number < 0:
        raise LoanReviewError(f"{label} must be zero or more.")
    return number


def _store(workspace):
    if workspace is None:
        raise LoanReviewError("No company is open.")
    return CompanyStore(workspace.path)


def _loan(workspace, loan_id):
    loan = next((item for item in services.list_loans(workspace) if item.loan_id == loan_id), None)
    if loan is None:
        raise LoanReviewError("That loan is not in this company.")
    return loan


def _rules(store):
    raw = load_state(store).get("loan_split_rules") or []
    return raw if isinstance(raw, list) else []


def active_rule(workspace, loan_id):
    """The active approved automatic split rule for a loan, or None.

    Approval records share the same saved list but have no `loan_id` key, so the existing rule lookup
    used by the web and test paths still finds only the rule.
    """
    for record in _rules(_store(workspace)):
        if isinstance(record, dict) and record.get("loan_id") == loan_id:
            return dict(record)
    return None


def approval_history(workspace, loan_id):
    """Approval records for a loan's splits (rule approvals and posted payments), oldest first."""
    return [dict(record) for record in _rules(_store(workspace))
            if isinstance(record, dict) and record.get("kind") == APPROVAL_KIND
            and record.get("loan_id_target") == loan_id]


def _rule_values(rule):
    """(amount, fees, escrow) from a saved rule, or None when the saved rule is damaged."""
    if not isinstance(rule, dict):
        return None
    try:
        amount = _money(rule.get("amount", ""), "rule amount")
        fees = _money(rule.get("fees", "0"), "rule fees")
        escrow = _money(rule.get("escrow", "0"), "rule escrow")
    except LoanReviewError:
        return None
    if fees < 0 or escrow < 0:
        return None
    return amount, fees, escrow


def _book_line(store, provider_id):
    book = bank_review.read_book(store)
    if book is None:
        raise LoanReviewError("No bank feed has been synced into this company file. Nothing was posted.")
    try:
        return book, book.line(provider_id)
    except BankLineError as error:
        raise LoanReviewError(f"{error}. Nothing was posted.") from None


def schedule_rows(workspace, loan_id):
    """Every scheduled payment with due date, rate in force, split, closing balance and posted flag."""
    store = _store(workspace)
    loan = _loan(workspace, loan_id)
    try:
        rows = loan.schedule()
    except LoanError as error:
        raise LoanReviewError(str(error)) from None
    out = []
    for row in rows:
        out.append({"number": row.period, "due": loan.due(row.period), "rate": loan.rate_for(row.period),
                    "payment": row.payment, "interest": row.interest, "principal": row.principal,
                    "balance": row.closing_balance,
                    "posted": book_links.already_posted(workspace, f"loan:{loan_id}:{row.period}")})
    return out


def _rate_note(loan, period):
    if not loan.rate_changes:
        return ""
    rate = loan.rate_for(period)
    applied = sorted((number, new_rate, source) for number, new_rate, source in loan.rate_changes
                     if number <= period)
    if applied:
        number, _new_rate, source = applied[-1]
        return f"Variable rate: {_percent(rate)} applies from payment {number} ({source})."
    number, new_rate, source = sorted(loan.rate_changes)[0]
    return (f"Fixed at {_percent(rate)} until payment {number - 1}; "
            f"{_percent(new_rate)} from payment {number} ({source}).")


def _snapshot_mismatch(rule, period, row, rate):
    """Describe schedule changes since the rule snapshot for the same payment; empty when it still matches."""
    if not isinstance(rule, dict) or rule.get("snapshot_period") in (None, ""):
        return ""
    try:
        snapshot_period = int(rule["snapshot_period"])
        snapshot_payment = Decimal(str(rule["snapshot_payment"]))
        snapshot_interest = Decimal(str(rule["snapshot_interest"]))
        snapshot_principal = Decimal(str(rule["snapshot_principal"]))
        snapshot_rate = Decimal(str(rule.get("snapshot_rate", rate)))
    except (KeyError, InvalidOperation, TypeError, ValueError):
        return "the saved rule snapshot is damaged"
    if snapshot_period != period:
        return ""
    parts = []
    if snapshot_payment != row.payment:
        parts.append(f"payment {snapshot_payment} is now {row.payment}")
    if snapshot_interest != row.interest:
        parts.append(f"interest {snapshot_interest} is now {row.interest}")
    if snapshot_principal != row.principal:
        parts.append(f"principal {snapshot_principal} is now {row.principal}")
    if snapshot_rate != rate:
        parts.append(f"rate {_percent(snapshot_rate)} is now {_percent(rate)}")
    return "; ".join(parts)


def _snapshot_text(rule):
    if not isinstance(rule, dict) or rule.get("snapshot_payment") in (None, ""):
        return ""
    return f" (for payment {rule.get('snapshot_period', '?')})"


def suggest_loans(workspace, provider_id):
    """Loans that look like this bank line, best match first. Read-only; [] when none looks close."""
    if workspace is None:
        return ()
    store = CompanyStore(workspace.path)
    try:
        _book, line = _book_line(store, provider_id)
    except LoanReviewError:
        return ()
    if line.amount >= 0:
        return ()
    paid = -line.amount
    text = line.description.lower()
    out = []
    for loan in services.list_loans(workspace):
        try:
            rows = schedule_rows(workspace, loan.loan_id)
        except (LoanReviewError, LoanError):
            continue
        unpaid = [row for row in rows if not row["posted"]]
        if not unpaid:
            continue
        first = unpaid[0]
        rule = active_rule(workspace, loan.loan_id)
        rule_values = _rule_values(rule) if rule else None
        rule_amount = rule_values[0] if rule_values else None
        rule_fees = rule_values[1] if rule_values else Decimal("0")
        rule_escrow = rule_values[2] if rule_values else Decimal("0")
        words = [word for word in re.split(r"[^a-z0-9]+", loan.name.lower())
                 if len(word) >= 3 and word not in _STOP_WORDS]
        hits = list(dict.fromkeys(word for word in words if word in text))
        score, reasons, period, expected, amount_hit = 0, [], None, None, False
        if any(word not in ("loan", "payment") for word in hits):
            score += 2
            reasons.append("description mentions " + " and ".join(hits))
        elif hits:
            score += 1
            reasons.append("description mentions loan")
        if paid == first["payment"]:
            score += 6
            period, expected, amount_hit = first["number"], paid, True
            reasons.append(f"amount matches payment {first['number']} scheduled {paid}")
        elif rule_amount is not None and paid == rule_amount:
            score += 6
            period, expected, amount_hit = first["number"], paid, True
            reasons.append(f"amount matches the approved rule {paid}")
        else:
            for row in unpaid:
                totals = [row["payment"]]
                if rule_amount is not None:
                    totals.append(row["payment"] + rule_fees + rule_escrow)
                if paid in totals:
                    score += 3
                    period, expected, amount_hit = row["number"], paid, True
                    reasons.append(f"amount matches payment {row['number']}")
                    break
            if period is None and score > 0:
                period = first["number"]
                expected = first["payment"] + (rule_fees + rule_escrow if rule_amount is not None else Decimal("0"))
        # A loan-like payee name alone is not enough unless the description also says loan, lender or mortgage.
        loan_words = ("loan", "lender", "mortgage", "financ")
        if score >= 2 and (amount_hit or (hits and any(word in text for word in loan_words))):
            out.append(LoanCandidate(loan.loan_id, loan.name, "; ".join(reasons), period, expected, score))
    out.sort(key=lambda item: (-item.score, item.loan_id))
    return tuple(out)


def _manual_values(manual, paid):
    """((interest, principal, fees, escrow), '') or (None, reason) for a manual split."""
    if manual is None:
        return None, "Manual mode needs interest, principal, fees and escrow amounts."
    if isinstance(manual, dict):
        raw_values = [manual.get(key) for key in ("interest", "principal", "fees", "escrow")]
    elif isinstance(manual, (tuple, list)) and len(manual) == 4:
        raw_values = list(manual)
    else:
        return None, "Manual mode needs interest, principal, fees and escrow amounts."
    values = []
    for label, raw in zip(("interest", "principal", "fees", "escrow"), raw_values):
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return None, f"Manual {label} is required."
        try:
            value = _money(raw, f"Manual {label}")
        except LoanReviewError as error:
            return None, str(error)
        if value < 0:
            return None, f"Manual {label} cannot be negative."
        values.append(value)
    total = sum(values, Decimal("0"))
    if total != paid:
        return None, f"Manual split must add up to the bank payment {paid}; the entries add up to {total}."
    return tuple(values), ""


def review_payment(workspace, provider_id, loan_id, *, period=None, mode="suggested", fees="0", escrow="0",
                   manual=None):
    """Read-only review of one bank line against one loan: schedule, expected split, warnings and blockers.

    mode is suggested, manual or automatic. Suggested and automatic always need explicit human approval
    before `post_payment` posts anything; manual values must be exact decimals that add up to the bank
    payment. Invalid manual amounts come back as blockers instead of raising, so a screen can show them.
    """
    if mode not in SUPPORTED_MODES:
        raise LoanReviewError(f"Unknown split mode {mode!r}.")
    store = _store(workspace)
    book, line = _book_line(store, provider_id)
    loan = _loan(workspace, loan_id)
    if line.amount >= 0:
        raise LoanReviewError("A loan payment is money leaving the account; this line is money in.")
    paid = -line.amount
    try:
        schedule_raw = loan.schedule()
    except LoanError as error:
        raise LoanReviewError(str(error)) from None
    row_map = {row.period: row for row in schedule_raw}
    schedule = schedule_rows(workspace, loan_id)
    unpaid = [row["number"] for row in schedule if not row["posted"]]
    if period is None:
        period = unpaid[0] if unpaid else (schedule_raw[-1].period if schedule_raw else None)
    if isinstance(period, bool) or not isinstance(period, int) or period not in row_map:
        raise LoanReviewError(f"Payment {period!r} is not in the loan's schedule.")
    row = row_map[period]
    entry = next(item for item in schedule if item["number"] == period)
    rate = loan.rate_for(period)
    blockers, warnings, notes = [], [], []
    rule = active_rule(workspace, loan_id)
    rule_values = _rule_values(rule) if rule is not None else None
    if rule is not None and rule_values is None:
        blockers.append("The saved automatic split rule is damaged. Choose Suggested or Manual, or save a new rule.")
    rule_amount, rule_fees, rule_escrow = rule_values if rule_values is not None else (None, Decimal("0"), Decimal("0"))

    if line.status in ("matched", "posted"):
        blockers.append(f"That bank line is already {line.status}. Nothing was posted.")
    if entry["posted"]:
        blockers.append(f"Payment {period} is already in the books.")

    # Possible duplicate import: another line with the same date, amount and matching description.
    norm = " ".join(line.description.lower().split())
    for other in book.lines:
        if other.provider_id == provider_id or other.amount != line.amount or other.date != line.date:
            continue
        other_norm = " ".join(other.description.lower().split())
        if other_norm == norm or (norm and other_norm and (norm in other_norm or other_norm in norm)):
            if other.status in ("matched", "posted"):
                blockers.append(f"Possible duplicate import: bank line {other.provider_id} on {other.date} has the "
                                f"same amount and a matching description and is already {other.status}. Choose "
                                f"another payment or dismiss the duplicate.")
            else:
                warnings.append(f"Possible duplicate import: bank line {other.provider_id} on {other.date} has the "
                                f"same amount and a matching description ({other.status}).")
            break

    fees_value = escrow_value = None
    if mode != "manual":
        fees_value = _money(fees, "Fees")
        escrow_value = _money(escrow, "Escrow")
        if fees_value < 0:
            raise LoanReviewError("Fees must be zero or more.")
        if escrow_value < 0:
            raise LoanReviewError("Escrow must be zero or more.")

    interest = principal = fees_out = escrow_out = Decimal("0")
    expected_total = row.payment
    rule_matches = False
    if mode == "manual":
        values, manual_error = _manual_values(manual, paid)
        if values is None:
            blockers.append(manual_error)
        else:
            interest, principal, fees_out, escrow_out = values
            expected_total = row.payment + fees_out + escrow_out
            differences = []
            if interest != row.interest:
                differences.append(f"interest {interest} vs scheduled {row.interest}")
            if principal != row.principal:
                differences.append(f"principal {principal} vs scheduled {row.principal}")
            if differences:
                warnings.append("Manual split differs from the lender schedule: " + "; ".join(differences) + ".")
    elif mode == "suggested":
        expected_total = row.payment + fees_value + escrow_value
        allocation = allocate_payment(paid, row.interest, fees_value, escrow_value)
        interest, fees_out, escrow_out, principal = (allocation.interest, allocation.fees,
                                                    allocation.escrow, allocation.principal)
        if allocation.shortfall:
            blockers.append(f"The bank payment {paid} does not cover scheduled interest {row.interest}, fees "
                            f"{fees_value} and escrow {escrow_value}. Choose Manual and enter a split that adds "
                            f"up to {paid}.")
        elif paid != expected_total:
            difference = paid - expected_total
            if difference > 0:
                warnings.append(f"The bank payment {paid} is {difference} more than the schedule total "
                                f"{expected_total} for payment {period}. The suggestion adds that amount to "
                                f"principal.")
            else:
                warnings.append(f"The bank payment {paid} is {-difference} less than the schedule total "
                                f"{expected_total} for payment {period}. The suggestion reduces principal by "
                                f"{-difference}.")
        if rule_values is not None and paid == expected_total and (
                fees_value != rule_fees or escrow_value != rule_escrow):
            notes.append(f"An approved automatic rule uses fees {rule_fees} and escrow {rule_escrow}.")
    else:  # automatic
        interest, principal = row.interest, row.principal
        fees_out, escrow_out = (rule_fees, rule_escrow) if rule_values is not None else (fees_value, escrow_value)
        expected_total = row.payment + (rule_fees + rule_escrow if rule_values is not None
                                        else fees_value + escrow_value)
        if rule is None:
            blockers.append(f"No approved automatic split rule exists for {loan.name}. Choose Suggested or "
                            f"Manual, or save an automatic rule first.")
        elif rule_values is not None:
            if unpaid and period > unpaid[0]:
                blockers.append(f"An automatic rule applies only to the next unpaid payment (payment "
                                f"{unpaid[0]}), not payment {period}.")
            if fees_value != rule_fees or escrow_value != rule_escrow:
                blockers.append(f"The approved rule uses fees {rule_fees} and escrow {rule_escrow}; the entered "
                                f"fees {fees_value} and escrow {escrow_value} differ. Choose Suggested or Manual, "
                                f"or save a new rule.")
            if paid != rule_amount:
                blockers.append(f"The bank payment {paid} differs from the approved automatic amount "
                                f"{rule_amount}. Choose Suggested or Manual to review the difference.")
            if rule_amount != expected_total:
                blockers.append(f"The approved rule no longer matches the schedule: it expected a payment of "
                                f"{rule_amount}{_snapshot_text(rule)}, but payment {period} with fees {rule_fees} "
                                f"and escrow {rule_escrow} totals {expected_total}. The rate or schedule changed; "
                                f"review the split and save a new rule.")
            else:
                mismatch = _snapshot_mismatch(rule, period, row, rate)
                if mismatch:
                    blockers.append(f"The schedule changed since the rule was approved for payment {period}: "
                                    f"{mismatch}. Choose Suggested or Manual, or save a new rule.")
                elif (paid == expected_total and fees_value == rule_fees and escrow_value == rule_escrow
                      and not (unpaid and period > unpaid[0])):
                    rule_matches = True

    note = _rate_note(loan, period)
    if note:
        notes.append(note)
    if rule is not None and rule_values is not None:
        notes.append(f"Approved automatic rule: payment {rule_amount} with fees {rule_fees} and escrow "
                     f"{rule_escrow}, approved by {rule.get('approved_by', '')} ({rule.get('source', '')}).")

    total = interest + principal + fees_out + escrow_out
    return LoanReview(loan_id=loan.loan_id, loan_name=loan.name, provider_id=provider_id, line_date=line.date,
                      line_description=line.description, bank_amount=paid, period=period, periods=loan.periods,
                      due=loan.due(period), rate=rate, mode=mode, fees=fees_out, escrow=escrow_out,
                      interest=interest, principal=principal, total=total, scheduled_payment=row.payment,
                      scheduled_interest=row.interest, scheduled_principal=row.principal,
                      scheduled_balance=row.closing_balance, expected_total=expected_total, needs_approval=True,
                      can_post=not blockers, blockers=tuple(blockers), warnings=tuple(warnings),
                      notes=tuple(notes), rule_matches=rule_matches,
                      rule=dict(rule) if rule is not None else None, schedule=tuple(schedule))


def _signed_in_user(path):
    """The desktop session or web request user whose name is bound to an approval, or None in owner mode."""
    session = security.current_user(path)
    if session is not None:
        return session
    scope = security.current_request(path)
    if scope is not None and scope[0]:
        return scope
    return None


def approve_rule(workspace, loan_id, *, period, fees="0", escrow="0", approved_by="", source="", actor=None):
    """Save an approved automatic split rule for one payment of a loan, with the schedule figures it used.

    The rule applies to the next unpaid payment whose total matches; a changed amount or schedule is
    reported for review instead of posting. An append-only approval record is kept beside the rule.
    """
    if workspace is None:
        raise LoanReviewError("No company is open. Nothing was saved.")
    services.require(workspace, "records")
    session = _signed_in_user(workspace.path)
    if session is not None:  # the signed-in user is the approver; a typed name cannot stand in for them
        approved_by = session[0]
        actor = session[0]
    store = _store(workspace)
    loan = _loan(workspace, loan_id)
    if not isinstance(approved_by, str) or not approved_by.strip():
        raise LoanReviewError("Enter who approved this automatic rule.")
    if not isinstance(source, str) or not source.strip():
        raise LoanReviewError("Enter the source of this automatic rule, such as the loan agreement.")
    try:
        rows = loan.schedule()
    except LoanError as error:
        raise LoanReviewError(str(error)) from None
    row = next((item for item in rows if item.period == period), None)
    if row is None:
        raise LoanReviewError(f"Payment {period!r} is not in the loan's schedule.")
    fees_value = _money(fees, "Fees")
    escrow_value = _money(escrow, "Escrow")
    if fees_value < 0 or escrow_value < 0:
        raise LoanReviewError("Fees and escrow must be zero or more.")
    rate = loan.rate_for(period)
    amount = row.payment + fees_value + escrow_value
    approved_at = _utc_now()
    rule = {"loan_id": loan_id, "amount": str(amount), "fees": str(fees_value), "escrow": str(escrow_value),
            "approved_by": approved_by.strip(), "source": source.strip(), "approved_at": approved_at,
            "mode": "automatic", "snapshot_period": period, "snapshot_payment": str(row.payment),
            "snapshot_interest": str(row.interest), "snapshot_principal": str(row.principal),
            "snapshot_rate": format(rate, "f"), "snapshot_balance": str(row.closing_balance)}
    approval = {"kind": APPROVAL_KIND, "loan_id_target": loan_id, "period": period, "amount": str(amount),
                "fees": str(fees_value), "escrow": str(escrow_value), "mode": "automatic",
                "interest": str(row.interest), "principal": str(row.principal),
                "approved_by": approved_by.strip(), "source": source.strip(), "approved_at": approved_at,
                "actor": actor or "aera-desktop-banking", "action": "rule_approved"}

    def mutate(current):
        rows_now = [record for record in (current if isinstance(current, list) else [])
                    if not (isinstance(record, dict) and record.get("loan_id") == loan_id)]
        return rows_now + [rule, approval], rule

    return update_group(store, "loan_split_rules", list, mutate)


def _posting(workspace, command_id):
    return next((entry for entry in services.read_accounts(workspace)["postings"]
                 if entry.get("command_id") == command_id), None)


def _latest_payment_record(store, **match):
    for record in reversed(_rules(store)):
        if (isinstance(record, dict) and record.get("kind") == APPROVAL_KIND
                and record.get("action") == "payment_posted"
                and all(record.get(key) == value for key, value in match.items())):
            return dict(record)
    return None


def _already_result(record):
    return {"status": "already_posted", "number": record["period"], "mode": record["mode"],
            "interest": Decimal(record["interest"]), "principal": Decimal(record["principal"]),
            "fees": Decimal(record["fees"]), "escrow": Decimal(record["escrow"]),
            "command_id": record["command_id"], "matched": True, "provider_id": record.get("provider_id"),
            "loan_id": record.get("loan_id_target"), "tie_out": {"matches_approved_split": bool(record.get("tie_out_ok"))},
            "approved_by": record.get("approved_by", ""), "source": record.get("source", "")}


def _account_problem(types, review, loan_account, interest_account, fee_account, escrow_account, bank_account):
    checks = [(loan_account, ("LIABILITY",), "loan account"),
              (interest_account, ("EXPENSE",), "interest account")]
    if review.fees:
        checks.append((fee_account, ("EXPENSE",), "fee account"))
    if review.escrow:
        checks.append((escrow_account, ("ASSET",), "escrow account"))
    for account, kinds, label in checks:
        if types.get(account) not in kinds:
            return f"Choose the {label} ({' or '.join(kind.lower() for kind in kinds)})."
    if escrow_account and review.escrow and escrow_account == bank_account:
        return "Choose an escrow asset account other than the bank account."
    return ""


def post_payment(workspace, provider_id, loan_id, *, period=None, mode="suggested", fees="0", escrow="0",
                 manual=None, loan_account, interest_account, fee_account=None, escrow_account=None,
                 approved_by="", source="", actor=None):
    """Post one approved loan split from a bank line, match the line, and record the approval.

    Every mode needs an explicit approver and source. A retry for the same line and payment returns
    {"status": "already_posted"} without posting a second time. Nothing is written when this raises.
    """
    if workspace is None:
        raise LoanReviewError("No company is open. Nothing was posted.")
    services.require(workspace, "post")
    services.require(workspace, "records")
    session = _signed_in_user(workspace.path)
    if session is not None:  # approval is bound to the signed-in user; a typed name cannot spoof them
        approved_by = session[0]
        actor = session[0]
    if not isinstance(approved_by, str) or not approved_by.strip():
        raise LoanReviewError("Enter who approved this split. Nothing was posted.")
    if not isinstance(source, str) or not source.strip():
        raise LoanReviewError("Enter the source or reason for this split. Nothing was posted.")
    store = _store(workspace)
    book, line = _book_line(store, provider_id)
    loan = _loan(workspace, loan_id)

    if line.status in ("matched", "posted"):
        record = _latest_payment_record(store, provider_id=provider_id)
        if record is not None and line.status == "matched" and line.command_id == record.get("command_id"):
            return _already_result(record)
        raise LoanReviewError(f"That bank line is already {line.status}. Nothing was posted.")

    review = review_payment(workspace, provider_id, loan_id, period=period, mode=mode, fees=fees,
                            escrow=escrow, manual=manual)
    if review.blockers:
        raise LoanReviewError(" ".join(review.blockers) + " Nothing was posted.")

    types = services.read_accounts(workspace)["types"]
    problem = _account_problem(types, review, loan_account, interest_account, fee_account, escrow_account,
                               book.bank_account_id)
    if problem:
        raise LoanReviewError(problem + " Nothing was posted.")

    key = f"loan:{loan_id}:{review.period}"
    if book_links.already_posted(workspace, key):
        record = _latest_payment_record(store, posting_key=key)
        if record is not None and _posting(workspace, record["command_id"]) is not None:
            try:
                bank_review.match(store, provider_id, record["command_id"])
            except (BankReviewError, ValueError) as error:
                raise LoanReviewError(f"Payment {review.period} is already in the books, but the bank line "
                                      f"could not be matched to it: {error}") from None
            return _already_result(record)
        raise LoanReviewError(f"Payment {review.period} is already in the books. Nothing was posted.")

    suffix = {"automatic": " (approved automatic split)", "manual": " (manual split, approved)",
              "suggested": " (suggested split, approved)"}[mode]
    description = f"{loan.name}: payment {review.period} of {loan.periods}{suffix}"
    lines = [(loan_account, review.principal, "Principal"), (interest_account, review.interest, "Interest"),
             (fee_account, review.fees, "Fees"), (escrow_account, review.escrow, "Escrow"),
             (book.bank_account_id, -review.bank_amount, "")]
    lines = [item for item in lines if item[1] != 0]
    before = {entry["command_id"] for entry in services.read_accounts(workspace)["postings"]}
    try:
        book_links.post_lines_once(workspace, key, line.date, description, lines)
    except (ValueError, PermissionError) as error:
        message = str(error).strip()
        if not message.endswith(_NOTHING_POSTED):
            message = f"{message} {_NOTHING_POSTED}"
        raise LoanReviewError(message) from None

    new_entries = [entry for entry in services.read_accounts(workspace)["postings"]
                   if entry["command_id"] not in before]
    entry = next((item for item in new_entries if item.get("description") == description
                  and item.get("posted_on") == line.date), None)
    if entry is None and len(new_entries) == 1:
        entry = new_entries[0]
    if entry is None:
        raise LoanReviewError("The payment was posted, but its saved entry could not be found to match the "
                              "line. Check the register before trying again.")
    command_id = entry["command_id"]
    try:
        bank_review.match(store, provider_id, command_id)
    except (BankReviewError, ValueError) as error:
        raise LoanReviewError(f"The payment posted as entry {command_id}, but the bank line could not be "
                              f"matched: {error}") from None

    by_account = {}
    for account, value in entry["splits"]:
        by_account[account] = by_account.get(account, Decimal("0")) + Decimal(str(value))
    bank_split = by_account.get(book.bank_account_id, Decimal("0"))
    loan_split = by_account.get(loan_account, Decimal("0"))
    expense_split = by_account.get(interest_account, Decimal("0"))
    if fee_account and fee_account != interest_account:
        expense_split += by_account.get(fee_account, Decimal("0"))
    escrow_split = by_account.get(escrow_account, Decimal("0")) if escrow_account else Decimal("0")
    balanced = sum(by_account.values(), Decimal("0")) == 0
    tie_out = {"bank_split": str(bank_split), "line_amount": str(line.amount),
               "loan_split": str(loan_split), "expense_split": str(expense_split),
               "escrow_split": str(escrow_split), "balanced": balanced,
               "matches_approved_split": (bank_split == line.amount and loan_split == review.principal
                                          and expense_split == review.interest + review.fees
                                          and escrow_split == review.escrow and balanced),
               "differs_from_schedule": (review.principal != review.scheduled_principal
                                         or review.interest != review.scheduled_interest)}

    record = {"kind": APPROVAL_KIND, "loan_id_target": loan_id, "period": review.period,
              "provider_id": provider_id, "posted_on": line.date, "amount": str(review.bank_amount),
              "mode": review.mode, "interest": str(review.interest), "principal": str(review.principal),
              "fees": str(review.fees), "escrow": str(review.escrow),
              "scheduled_interest": str(review.scheduled_interest),
              "scheduled_principal": str(review.scheduled_principal),
              "scheduled_payment": str(review.scheduled_payment), "approved_by": approved_by.strip(),
              "source": source.strip(), "approved_at": _utc_now(), "actor": actor or "aera-desktop-banking",
              "action": "payment_posted", "command_id": command_id, "posting_key": key,
              "tie_out_ok": tie_out["matches_approved_split"],
              "differs_from_schedule": tie_out["differs_from_schedule"]}

    def append(current):
        return list(current if isinstance(current, list) else []) + [record], record

    update_group(store, "loan_split_rules", list, append)
    return {"status": "posted", "number": review.period, "interest": review.interest, "principal": review.principal,
            "fees": review.fees, "escrow": review.escrow, "mode": review.mode, "command_id": command_id,
            "matched": True, "provider_id": provider_id, "loan_id": loan_id, "tie_out": tie_out,
            "approved_by": approved_by.strip(), "source": source.strip()}


# Read-only helpers for screens (Qt code uses these instead of private names).
def rate_text(rate):
    return _percent(rate)


def parse_money(value, label):
    return _money(value, label)


def rule_values(rule):
    return _rule_values(rule)


def account_problem(types, review, loan_account, interest_account, fee_account, escrow_account, bank_account):
    return _account_problem(types, review, loan_account, interest_account, fee_account, escrow_account, bank_account)

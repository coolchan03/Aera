"""Check numbering, void and reprint history. Immutable: every operation returns a new register."""
from dataclasses import dataclass, replace, field
from decimal import Decimal


class CheckError(ValueError):
    pass


@dataclass(frozen=True)
class Check:
    number: int
    date: str
    payee: str
    amount: Decimal
    status: str = "issued"  # "issued" or "void"
    print_count: int = 1
    reprints: tuple = ()    # (reason, actor) per reprint
    void_reason: str = ""


@dataclass(frozen=True)
class CheckRegister:
    account: str
    next_number: int
    checks: tuple = field(default=())

    def get(self, number):
        match = next((c for c in self.checks if c.number == number), None)
        if match is None:
            raise CheckError(f"unknown check number {number}")
        return match

    def _replace_check(self, check):
        return replace(self, checks=tuple(check if c.number == check.number else c for c in self.checks))

    def issue(self, date, payee, amount):
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise CheckError("amount must be a positive finite Decimal")
        if not payee or not payee.strip():
            raise CheckError("payee is required")
        check = Check(self.next_number, date, payee, amount)
        return replace(self, next_number=self.next_number + 1, checks=self.checks + (check,)), check

    def reprint(self, number, reason, by):
        check = self.get(number)
        if check.status == "void":
            raise CheckError(f"check {number} is void and cannot be reprinted")
        if not reason.strip() or not by.strip():
            raise CheckError("a reprint requires a reason and a named actor")
        return self._replace_check(replace(check, print_count=check.print_count + 1,
                                           reprints=check.reprints + ((reason, by),)))

    def void(self, number, reason, by):
        check = self.get(number)
        if check.status == "void":
            raise CheckError(f"check {number} is already void")
        if not reason.strip() or not by.strip():
            raise CheckError("voiding requires a reason and a named actor")
        return self._replace_check(replace(check, status="void", void_reason=reason))


def positive_pay_csv(register):
    """GENERIC positive-pay CSV (issued and void checks with control totals).
    Banks require their own layouts; no bank format is certified by this function."""
    import csv
    import io
    issued = [c for c in register.checks if c.status == "issued"]
    total = sum((c.amount for c in issued), Decimal("0"))
    buffer = io.StringIO()
    buffer.write("# Generic positive pay file - not a certified bank format\n")
    buffer.write(f"# issued_count={len(issued)} issued_total={total:.2f}\n")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["account", "check_number", "issue_date", "amount", "payee", "status"])
    for c in register.checks:
        writer.writerow([register.account, c.number, c.date, f"{c.amount:.2f}", c.payee, c.status])
    return buffer.getvalue()

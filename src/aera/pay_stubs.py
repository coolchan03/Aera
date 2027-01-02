"""Pay stub PDF and check voucher draft for one employee on an approved pay run.

The page geometry (StubLayout) is supplied by the caller. Nothing here claims that the output
lines up with any printer or pre-printed check stock. Only approved runs produce stubs.
The PDF is a single page with Helvetica text and is built directly from the stub lines.
"""
from dataclasses import dataclass
from decimal import Decimal

from aera.state_programs import LABELS
from aera.check_flow import CheckDraft
from aera.payroll_v1 import RETIREMENT_PLANS, PayRun, SECOND_RATE_STATES


class PayStubError(ValueError):
    pass


@dataclass(frozen=True)
class StubLayout:
    page_width: Decimal
    page_height: Decimal
    left: Decimal
    top: Decimal
    line_height: Decimal
    font_size: Decimal


def _money(value):
    return f"{value:.2f}"


def _check_run(run):
    if not isinstance(run, PayRun):
        raise PayStubError("a PayRun is required")
    if run.status != "approved":
        raise PayStubError(f"pay stubs need an approved run; this run is {run.status}")


def stub_lines(result, run, period, check_number):
    _check_run(run)
    start, end = period
    if end < start:
        raise PayStubError("the pay period ends before it starts")
    if result.net_pay <= 0:
        raise PayStubError("net pay must be positive to print a check")
    return (
        f"Employee: {result.name} ({result.employee_id})",
        f"Pay date: {run.pay_date.isoformat()}   Check No. {check_number}",
        f"Pay period: {start.isoformat()} to {end.isoformat()}",
        f"Gross pay {_money(result.gross)}",
        f"Pre-tax deductions {_money(result.pretax)}",
        *((f"{RETIREMENT_PLANS[result.retirement_plan][0]} contribution {_money(result.retirement)}",)
          if result.retirement else ()),
        *((f"HSA contribution {_money(result.hsa)}",) if result.hsa else ()),
        *((f"Roth {RETIREMENT_PLANS[result.retirement_plan][0]} contribution {_money(result.roth)}",)
          if result.roth else ()),
        *((f"Employer HSA contribution {_money(result.employer_hsa)} (not deducted from pay)",)
          if result.employer_hsa else ()),
        f"Post-tax deductions {_money(result.posttax)}",
        f"Federal income tax withholding {_money(result.income_tax)}",
        f"Social Security {_money(result.ss_employee)}",
        f"Medicare {_money(result.medicare_employee)}",
        f"Additional Medicare {_money(result.additional_medicare)}",
        *((f"State income tax {_money(result.state_income_tax)}",) if not getattr(result, "state_splits", ())
          else tuple(f"State income tax, {code} on {_money(wages)} {_money(tax)}"
                     for code, wages, tax in result.state_splits)),
        *((f"Local tax, {result.local_name} {_money(result.local_tax)}",) if result.local_tax else ()),
        *(f"{LABELS[code]} {_money(ee)}" for code, ee, _er in result.programs if ee),
        *(f"Employer {LABELS[code]} {_money(er)}" for code, _ee, er in result.programs if er),
        f"Employer Social Security {_money(result.ss_employer)}",
        f"Employer Medicare {_money(result.medicare_employer)}",
        f"FUTA {_money(result.futa_employer)}",
        *((f"State unemployment {_money(result.suta_employer)}",) if result.suta_figured else ()),
        *((f"{SECOND_RATE_STATES.get(result.state, 'Training contribution')} {_money(result.training_employer)}",) if result.training_employer else ()),
        *((f"Employer {RETIREMENT_PLANS[result.retirement_plan][0]} match {_money(result.employer_match)}",) if result.employer_match else ()),
        f"Net pay {_money(result.net_pay)}",
    )


def _escape(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def render_stub_pdf(result, run, period, check_number, layout):
    lines = stub_lines(result, run, period, check_number)
    if layout.left < 0 or layout.top > layout.page_height or layout.line_height <= 0:
        raise PayStubError("layout geometry is invalid")
    lowest = layout.top - layout.line_height * (len(lines) - 1)
    if lowest < 0 or layout.left > layout.page_width:
        raise PayStubError("caller layout cannot fit the stub lines on the page")
    ops = ["BT", f"/F1 {_money(layout.font_size)} Tf", f"{_money(layout.line_height)} TL"]
    ops.append(f"{_money(layout.left)} {_money(layout.top)} Td")
    for line in lines:
        ops.append(f"({_escape(line)}) Tj T*")
    ops.append("ET")
    content = "\n".join(ops).encode("latin-1", errors="strict")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_money(layout.page_width)} "
         f"{_money(layout.page_height)}] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>").encode(),
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n").encode()
    return bytes(out)


def check_draft_for_result(result, run, period, draft_id):
    _check_run(run)
    if result.net_pay <= 0:
        raise PayStubError("net pay must be positive to print a check")
    # check_flow requires positive voucher lines, so the check carries the net amount as one line.
    # The gross-to-net breakdown is printed on the stub.
    voucher = (("Net pay to employee", "net pay", result.net_pay),)
    return CheckDraft(draft_id, result.name, result.net_pay, run.pay_date.isoformat(),
                      f"Pay period {period[0].isoformat()} to {period[1].isoformat()}", voucher)

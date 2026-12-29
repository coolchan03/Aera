"""Check creation flow as data: draft -> print (issue number) -> void or reprint, linked to the
register. Layout is caller-supplied (page size and field boxes); no printer alignment is claimed.
Void and reprint are gated by check_access; a denied action raises and changes nothing.
"""
import json
from dataclasses import dataclass, field
from decimal import Decimal

from aera.check_access import AccessEvent, CheckAccessPolicy
from aera.checks import CheckLayout, CheckRegister, LayoutField, register_from_json, register_to_json

REQUIRED_LAYOUT_FIELDS = ("date", "payee", "amount", "memo")
MAX_MEMO = 200


class CheckFlowError(ValueError):
    pass


def _positive(value, name):
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise CheckFlowError(f"{name} must be a positive finite Decimal")
    return value


@dataclass(frozen=True)
class CheckDraft:
    draft_id: str
    payee: str
    amount: Decimal
    date: str
    memo: str
    voucher_lines: tuple

    def __post_init__(self):
        if not self.payee or not self.payee.strip():
            raise CheckFlowError("payee is required")
        _positive(self.amount, "amount")
        if not self.date:
            raise CheckFlowError("date is required")
        if len(self.memo) > MAX_MEMO:
            raise CheckFlowError("memo is too long")
        if not self.voucher_lines:
            raise CheckFlowError("at least one voucher line is required")
        total = Decimal("0")
        for account, description, amount in self.voucher_lines:
            if not account or not description:
                raise CheckFlowError("voucher lines need an account and a description")
            _positive(amount, "voucher line amount")
            total += amount
        if total != self.amount:
            raise CheckFlowError(f"voucher lines total {total} does not equal check amount {self.amount}")


@dataclass(frozen=True)
class CheckVoucher:
    number: int
    draft_id: str
    payee: str
    amount: Decimal
    date: str
    memo: str
    voucher_lines: tuple


@dataclass(frozen=True)
class CheckBook:
    register: CheckRegister
    layout: CheckLayout
    vouchers: tuple = ()
    access_log: tuple = ()

    @classmethod
    def open(cls, account, first_number, layout):
        names = {f.name for f in layout.fields}
        missing = [n for n in REQUIRED_LAYOUT_FIELDS if n not in names]
        if missing:
            raise CheckFlowError(f"layout is missing required fields: {', '.join(missing)}")
        return cls(CheckRegister(account, first_number, ()), layout)

    @classmethod
    def open_designer(cls, account, first_number, designer_layout):
        """Open a check book from a validated CheckDesignerLayout."""
        from aera.check_designer import CheckDesignerLayout
        if not isinstance(designer_layout, CheckDesignerLayout):
            raise CheckFlowError("a CheckDesignerLayout is required")
        return cls.open(account, first_number, designer_layout.to_check_layout())

    def designer_layout(self, name="Current check layout"):
        """This book's CheckLayout as an editable designer layout (offsets 0 unless saved elsewhere)."""
        from aera.check_designer import CheckDesignerLayout
        return CheckDesignerLayout.from_check_layout(self.layout, name=name)

    def with_designer_layout(self, designer_layout):
        """A new CheckBook using a CheckDesignerLayout, keeping register, vouchers and access log."""
        from aera.check_designer import CheckDesignerLayout
        if not isinstance(designer_layout, CheckDesignerLayout):
            raise CheckFlowError("a CheckDesignerLayout is required")
        return CheckBook(self.register, designer_layout.to_check_layout(), self.vouchers, self.access_log)

    def _voucher(self, voucher=None):
        if voucher is None:
            if not self.vouchers:
                raise CheckFlowError("there is no printed check voucher to render")
            return self.vouchers[-1]
        if isinstance(voucher, int) and not isinstance(voucher, bool):
            match = next((item for item in self.vouchers if item.number == voucher), None)
            if match is None:
                raise CheckFlowError(f"no printed voucher for check {voucher}")
            return match
        if isinstance(voucher, CheckVoucher):
            return voucher
        raise CheckFlowError("voucher must be a CheckVoucher, a check number or omitted")

    def render_check_pdf(self, voucher=None, designer_layout=None, *, test_page=False,
                         offset_x_mm=None, offset_y_mm=None, show_boxes=False):
        """Render a printed voucher (or a calibration test page) to PDF bytes.

        ``designer_layout`` defaults to this book's layout converted to the designer model.
        A test page renders sample text and field boxes; the physical printer is still
        calibrated by printing it on real check stock and saving the offsets.
        """
        from aera import check_designer
        designer = designer_layout or self.designer_layout()
        if test_page:
            return check_designer.render_pdf(designer, test_page=True, offset_x_mm=offset_x_mm,
                                             offset_y_mm=offset_y_mm, show_boxes=True)
        record = self._voucher(voucher)
        values = {
            "check_number": record.number, "date": record.date, "payee": record.payee,
            "amount": record.amount, "memo": record.memo,
            "voucher_lines": record.voucher_lines,
        }
        return check_designer.render_pdf(designer, values, test_page=False, offset_x_mm=offset_x_mm,
                                         offset_y_mm=offset_y_mm, show_boxes=show_boxes)

    def sample_pdf(self, designer_layout=None, *, offset_x_mm=None, offset_y_mm=None):
        """Render the calibration test page for this book's layout, changing nothing."""
        return self.render_check_pdf(designer_layout=designer_layout, test_page=True,
                                     offset_x_mm=offset_x_mm, offset_y_mm=offset_y_mm)

    def render_positive_pay(self, profile):
        """Render this book's check register in a bank-specific PositivePayProfile."""
        from aera.positive_pay import render_positive_pay
        return render_positive_pay(self.register, profile)

    def export_positive_pay(self, profile, path):
        """Atomically write a positive-pay export for this register; nothing is posted."""
        import os
        from pathlib import Path
        text = self.render_positive_pay(profile)
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f".{target.name}.{os.getpid()}.partial")
        try:
            staged.write_text(text, encoding="utf-8", newline="")
            os.replace(staged, target)
        finally:
            if staged.exists():
                staged.unlink()
        return target

    def print_check(self, draft):
        if not isinstance(draft, CheckDraft):
            raise CheckFlowError("a CheckDraft is required")
        register, check = self.register.issue(draft.date, draft.payee, draft.amount)
        voucher = CheckVoucher(check.number, draft.draft_id, draft.payee, draft.amount, draft.date,
                               draft.memo, draft.voucher_lines)
        return CheckBook(register, self.layout, self.vouchers + (voucher,), self.access_log)

    def _authorize(self, role, action, number, actor, reason):
        policy = CheckAccessPolicy()
        policy.authorize(role, action, check_number=number, actor=actor, reason=reason)
        return self.access_log + tuple(policy.log)

    def void_check(self, number, role, reason, actor):
        log = self._authorize(role, "void", number, actor, reason)
        return CheckBook(self.register.void(number, reason, actor), self.layout, self.vouchers, log)

    def reprint_check(self, number, role, reason, actor):
        log = self._authorize(role, "reprint", number, actor, reason)
        return CheckBook(self.register.reprint(number, reason, actor), self.layout, self.vouchers, log)

    def to_json(self):
        payload = {
            "register": json.loads(register_to_json(self.register)),
            "layout": {
                "page_width": str(self.layout.page_width),
                "page_height": str(self.layout.page_height),
                "fields": [[f.name, str(f.x), str(f.y), str(f.width), str(f.height)]
                           for f in self.layout.fields],
            },
            "vouchers": [{"number": v.number, "draft_id": v.draft_id, "payee": v.payee,
                          "amount": str(v.amount), "date": v.date, "memo": v.memo,
                          "voucher_lines": [[a, d, str(x)] for a, d, x in v.voucher_lines]}
                         for v in self.vouchers],
            "access_log": [{"outcome": e.outcome, "role": e.role, "action": e.action,
                            "check_number": e.check_number, "actor": e.actor, "reason": e.reason}
                           for e in self.access_log],
        }
        return json.dumps(payload, sort_keys=True, indent=2)

    @classmethod
    def from_json(cls, text):
        data = json.loads(text)
        lay = data["layout"]
        layout = CheckLayout(Decimal(lay["page_width"]), Decimal(lay["page_height"]), tuple(
            LayoutField(n, Decimal(x), Decimal(y), Decimal(w), Decimal(h)) for n, x, y, w, h in lay["fields"]))
        vouchers = tuple(CheckVoucher(v["number"], v["draft_id"], v["payee"], Decimal(v["amount"]), v["date"],
                                      v["memo"], tuple((a, d, Decimal(x)) for a, d, x in v["voucher_lines"]))
                         for v in data["vouchers"])
        log = tuple(AccessEvent(e["outcome"], e["role"], e["action"], e["check_number"], e["actor"], e["reason"])
                    for e in data["access_log"])
        register = register_from_json(json.dumps(data["register"]))
        return cls(register, layout, vouchers, log)

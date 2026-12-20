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
    payment_id: str = ""

    def __post_init__(self):
        if not self.payee or not self.payee.strip():
            raise CheckFlowError("payee is required")
        _positive(self.amount, "amount")
        if not self.date:
            raise CheckFlowError("date is required")
        if len(self.memo) > MAX_MEMO:
            raise CheckFlowError("memo is too long")
        if not isinstance(self.payment_id, str) or len(self.payment_id) > 128:
            raise CheckFlowError("payment link must be text of at most 128 characters")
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

    def print_check(self, draft):
        if not isinstance(draft, CheckDraft):
            raise CheckFlowError("a CheckDraft is required")
        register, check = self.register.issue(draft.date, draft.payee, draft.amount,
                                              payment_id=draft.payment_id)
        voucher = CheckVoucher(check.number, draft.draft_id, draft.payee, draft.amount, draft.date,
                               draft.memo, draft.voucher_lines)
        return CheckBook(register, self.layout, self.vouchers + (voucher,), self.access_log)

    def link_payment(self, number, payment_id):
        """Link one issued check to a saved payment id."""
        return CheckBook(self.register.link_payment(number, payment_id), self.layout,
                         self.vouchers, self.access_log)

    def mark_waiting_to_print(self, number):
        """Mark one issued check as waiting to print."""
        return CheckBook(self.register.set_print_state(number, "waiting_to_print"), self.layout,
                         self.vouchers, self.access_log)

    def mark_printed(self, number):
        """Mark one issued check as printed."""
        return CheckBook(self.register.set_print_state(number, "printed"), self.layout,
                         self.vouchers, self.access_log)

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

"""Receivables and payables book: invoice/bill lifecycle over the settlement rules in receivables.py.

Works on exact Decimal amounts and never posts to a ledger. Deposits apply oldest-first, the
merchant fee is recorded separately, and any excess is held as unapplied.
"""
import copy
from dataclasses import dataclass, field, replace
from decimal import Decimal

from aera.receivables import (CreditApplication, Invoice, PaymentApplication, RefundApplication,
                              SettlementError, allocate_deposit, apply_credit, apply_payment,
                              party_center, refund_payment)
from datetime import date as _date


class BookError(ValueError):
    pass


_KINDS = ("AR", "AP")
GROSS_BASIS = "gross"  # deposits saved from this rule on: invoices cleared by the gross amount


@dataclass
class _Doc:
    kind: str
    party: str
    posted_on: str
    invoice: Invoice
    details: dict = field(default_factory=dict)


class ReceivablesBook:
    def __init__(self):
        self._docs = {}
        self._fees = []
        self._pay_dates = {}  # (doc_id, payment_id) -> ISO date the payment was recorded
        self._drafts = {}  # draft_id -> itemized draft fields (not yet approved; not in balances)
        self._voided = []  # snapshots of approved documents voided before posting

    def _doc(self, doc_id):
        if doc_id not in self._docs:
            raise BookError(f"unknown document {doc_id!r}")
        return self._docs[doc_id]

    def create(self, kind, doc_id, party, total, posted_on, details=None):
        if kind not in _KINDS:
            raise BookError("kind must be AR or AP")
        if doc_id in self._docs:
            raise BookError(f"document {doc_id!r} already exists")
        if not isinstance(total, Decimal) or not total.is_finite() or total <= 0:
            raise BookError("total must be a positive finite Decimal")
        _date.fromisoformat(posted_on)
        saved = copy.deepcopy(details) if details else {}
        self._docs[doc_id] = _Doc(kind, party, posted_on, Invoice(doc_id, party, total), saved)

    def details(self, doc_id):
        """Saved itemized details for one document, or an empty dict for a single-amount document."""
        return copy.deepcopy(self._doc(doc_id).details)

    def has_activity(self, doc_id):
        """True when a document has any payment, credit or refund applied."""
        inv = self._doc(doc_id).invoice
        return bool(inv.payments or inv.credits or inv.refunds)

    def edit_itemized(self, doc_id, party, total, posted_on, details):
        """Replace an approved itemized document that has no activity yet. Kind and id stay fixed."""
        doc = self._doc(doc_id)
        if self.has_activity(doc_id):
            raise BookError(f"{doc_id} has payments, credits or refunds; it cannot be edited")
        if not isinstance(total, Decimal) or not total.is_finite() or total <= 0:
            raise BookError("total must be a positive finite Decimal")
        _date.fromisoformat(posted_on)
        self._docs[doc_id] = _Doc(doc.kind, party, posted_on, Invoice(doc_id, party, total),
                                  copy.deepcopy(details) if details else {})

    def void_unposted(self, doc_id, reason, voided_on=""):
        """Remove an approved document that has no activity and keep a void record. Returns the record."""
        doc = self._doc(doc_id)
        if self.has_activity(doc_id):
            raise BookError(f"{doc_id} has payments, credits or refunds; record a credit note or refund instead")
        if not str(reason or "").strip():
            raise BookError("a reason is required to void a document")
        self._docs.pop(doc_id)
        record = {"id": doc_id, "kind": doc.kind, "party": doc.party, "posted_on": doc.posted_on,
                  "total": str(doc.invoice.total), "payments": [], "credits": [], "refunds": [],
                  "details": copy.deepcopy(doc.details), "reason": str(reason).strip(),
                  "voided_on": str(voided_on or "")}
        self._voided.append(record)
        return copy.deepcopy(record)

    def save_draft(self, draft_id, draft):
        """Create or replace one itemized draft. Drafts are not in balances, aging or reports."""
        if not draft_id:
            raise BookError("a draft id is required")
        self._drafts[draft_id] = copy.deepcopy(dict(draft, draft_id=draft_id))

    def drop_draft(self, draft_id):
        if draft_id not in self._drafts:
            raise BookError(f"unknown draft {draft_id!r}")
        self._drafts.pop(draft_id)

    def drafts(self):
        return [copy.deepcopy(self._drafts[k]) for k in sorted(self._drafts)]

    def voided_rows(self):
        return copy.deepcopy(self._voided)

    def _apply(self, doc_id, operation):
        doc = self._doc(doc_id)
        try:
            doc.invoice = operation(doc.invoice)
        except SettlementError as error:
            raise BookError(str(error)) from None

    def pay(self, doc_id, payment_id, amount, on=""):
        self._apply(doc_id, lambda inv: apply_payment(inv, payment_id, amount))
        if on:
            _date.fromisoformat(on)
            self._pay_dates[(doc_id, payment_id)] = on

    def credit(self, doc_id, credit_id, amount):
        self._apply(doc_id, lambda inv: apply_credit(inv, credit_id, amount))

    def refund(self, doc_id, payment_id, refund_id, amount):
        self._apply(doc_id, lambda inv: refund_payment(inv, payment_id, refund_id, amount))

    def balance(self, doc_id):
        return self._doc(doc_id).invoice.balance

    def status(self, doc_id):
        return self._doc(doc_id).invoice.status

    def deposit(self, party, gross, merchant_fee, deposit_id, on=""):
        open_items = [{"id": d_id, "party": d.party, "balance": d.invoice.balance, "date": d.posted_on}
                      for d_id, d in self._docs.items() if d.kind == "AR"]
        result = allocate_deposit(gross, open_items, party, merchant_fee)
        for allocation in result.allocations:
            self._apply(allocation.item_id,
                        lambda inv, a=allocation: apply_payment(inv, f"{deposit_id}", a.amount))
            if on:
                self._pay_dates[(allocation.item_id, deposit_id)] = on
        self._fees.append({"deposit_id": deposit_id, "party": party, "fee": result.fee, "on": on,
                           "gross": gross, "unapplied": result.unapplied, "basis": GROSS_BASIS})
        return {"fee": result.fee, "allocations": [(a.item_id, a.amount) for a in result.allocations],
                "unapplied": result.unapplied}

    def legacy_net_deposits(self):
        """Deposit ids saved before invoices were cleared by gross. Their applications and history are
        left exactly as saved; they must be reviewed before anything posts for them."""
        return [f["deposit_id"] for f in self._fees
                if "gross" in f and f.get("basis") != GROSS_BASIS and f["fee"] > 0]

    def date_adjustments(self, links):
        """Credit notes and refunds carry their date on their ledger entry. links: "document/entry id" -> Link.
        Give them here so balance_as_of can leave out the later ones."""
        self._adjusted_on = {key: link.posted_on for key, link in links.items()}

    def balance_as_of(self, doc_id, as_of):
        """Balance leaving out payments, credit notes and refunds dated after as_of.

        Anything without a known date (undated payments; adjustments not in the books) is counted."""
        inv = self._doc(doc_id).invoice
        later = {p.payment_id for p in inv.payments
                 if self._pay_dates.get((doc_id, p.payment_id), "") > as_of}
        dates = getattr(self, "_adjusted_on", {})
        after = lambda entry: dates.get(f"{doc_id}/{entry}", "") > as_of
        return (inv.balance + sum((p.amount for p in inv.payments if p.payment_id in later), Decimal("0"))
                + sum((c.amount for c in inv.credits if after(c.credit_id)), Decimal("0"))
                - sum((r.amount for r in inv.refunds if r.payment_id in later or after(r.refund_id)), Decimal("0")))

    def summary(self, kind, as_of, buckets=(30, 60, 90)):
        items = [{"id": d_id, "party": d.party, "balance": self.balance_as_of(d_id, as_of), "date": d.posted_on}
                 for d_id, d in self._docs.items() if d.kind == kind]
        items = [i for i in items if i["balance"] != 0]
        parties = sorted({i["party"] for i in items})
        out = {}
        for party in parties:
            center = party_center(party, items, as_of, buckets)
            out[party] = {"total": center.total, "buckets": dict(center.buckets)}
        return out

    def to_dict(self):
        docs = []
        for d_id in sorted(self._docs):
            d = self._docs[d_id]
            inv = d.invoice
            row = {
                "id": d_id, "kind": d.kind, "party": d.party, "posted_on": d.posted_on,
                "total": str(inv.total),
                "payments": [[p.payment_id, str(p.amount), self._pay_dates.get((d_id, p.payment_id), "")]
                             for p in inv.payments],
                "credits": [[c.credit_id, str(c.amount)] for c in inv.credits],
                "refunds": [[r.refund_id, r.payment_id, str(r.amount)] for r in inv.refunds]}
            if d.details:
                row["details"] = copy.deepcopy(d.details)
            docs.append(row)
        data = {"documents": docs,
                "fees": [{"deposit_id": f["deposit_id"], "party": f["party"], "fee": str(f["fee"]),
                          "on": f.get("on", ""),
                          **({"gross": str(f["gross"]), "unapplied": str(f["unapplied"])}
                             if "gross" in f else {}),
                          **({"basis": f["basis"]} if "basis" in f else {})}
                         for f in self._fees]}
        if self._drafts:
            data["drafts"] = [copy.deepcopy(self._drafts[k]) for k in sorted(self._drafts)]
        if self._voided:
            data["voided"] = copy.deepcopy(self._voided)
        return data

    @classmethod
    def from_dict(cls, data):
        book = cls()
        for item in data["documents"]:
            inv = Invoice(item["id"], item["party"], Decimal(item["total"]),
                          tuple(PaymentApplication(p[0], Decimal(p[1])) for p in item["payments"]),
                          tuple(CreditApplication(c, Decimal(a)) for c, a in item["credits"]),
                          tuple(RefundApplication(r, p, Decimal(a)) for r, p, a in item["refunds"]))
            book._docs[item["id"]] = _Doc(item["kind"], item["party"], item["posted_on"], inv,
                                         copy.deepcopy(item.get("details") or {}))
            for p in item["payments"]:
                if len(p) > 2 and p[2]:
                    book._pay_dates[(item["id"], p[0])] = p[2]
        book._fees = [{"deposit_id": f["deposit_id"], "party": f["party"], "fee": Decimal(f["fee"]),
                       "on": f.get("on", ""),
                       **({"gross": Decimal(f["gross"]), "unapplied": Decimal(f["unapplied"])}
                          if "gross" in f else {}),
                      **({"basis": f["basis"]} if "basis" in f else {})}
                      for f in data["fees"]]
        for draft in data.get("drafts", []):
            if not isinstance(draft, dict) or not draft.get("draft_id"):
                raise BookError("saved itemized draft is damaged")
            book._drafts[draft["draft_id"]] = copy.deepcopy(draft)
        book._voided = copy.deepcopy(list(data.get("voided", [])))
        return book

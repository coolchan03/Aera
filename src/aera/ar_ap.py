"""Receivables and payables book: invoice/bill lifecycle over the settlement rules in receivables.py.

Works on exact Decimal amounts and never posts to a ledger. Deposits apply oldest-first, the
merchant fee is recorded separately, and any excess is held as unapplied.

A credit on account (a vendor's credit memo, a customer's credit, or the unapplied part of a deposit) belongs to
the party, not to one document. Each use of one is kept in _uses: on a document it lowers that balance, and paid
out in cash it does not. Uses on documents never post, because the credit itself already did.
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
APPLIED = "APPLIED-"  # starts the id of a document credit that came from a credit on account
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
        self._party_credits = []  # {id, kind, party, on, amount, account, memo, cancelled_on}
        self._uses = []  # {id, credit, doc_id ("" when paid out in cash), on, amount}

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

    def add_party_credit(self, kind, party, on, amount, account, memo=""):
        if kind not in _KINDS:
            raise BookError("kind must be AR or AP")
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise BookError("the credit must be more than zero")
        _date.fromisoformat(on)
        prefix = "VC" if kind == "AP" else "CC"
        number = 1 + sum(1 for c in self._party_credits if c["kind"] == kind)
        identity = f"{prefix}-{number:04d}"
        self._party_credits.append({"id": identity, "kind": kind, "party": party, "on": on, "amount": f"{amount:.2f}",
                                    "account": account, "memo": memo, "cancelled_on": ""})
        return identity

    def credit_sources(self, kind=None):
        """Every credit on account: the recorded ones, and the unapplied part of customer deposits."""
        rows = [dict(c, amount=Decimal(c["amount"]), deposit=False) for c in self._party_credits]
        rows += [{"id": f["deposit_id"], "kind": "AR", "party": f["party"], "on": f.get("on", ""),
                  "amount": f["unapplied"], "account": "", "memo": "Deposit not applied to an invoice",
                  "cancelled_on": "", "deposit": True}
                 for f in self._fees if f.get("basis") == GROSS_BASIS and f["unapplied"] > 0]
        return [r for r in rows if kind is None or r["kind"] == kind]

    def credit_uses(self, credit_id=None):
        return [dict(u, amount=Decimal(u["amount"])) for u in self._uses
                if credit_id is None or u["credit"] == credit_id]

    def _source(self, credit_id):
        found = next((c for c in self.credit_sources() if c["id"] == credit_id), None)
        if found is None:
            raise BookError(f"there is no credit numbered {credit_id!r}")
        return found

    def credit_open(self, credit_id, as_of=None):
        source = self._source(credit_id)
        if as_of is not None and source["on"] > as_of:
            return Decimal("0")
        if source["cancelled_on"] and (as_of is None or source["cancelled_on"] <= as_of):
            return Decimal("0")
        return source["amount"] - sum((u["amount"] for u in self.credit_uses(credit_id)
                                       if as_of is None or u["on"] <= as_of), Decimal("0"))

    def use_party_credit(self, credit_id, doc_id, amount, on):
        """Use part of a credit on one document, or pay it out when doc_id is "". Returns the id of the use."""
        source = self._source(credit_id)
        _date.fromisoformat(on)
        open_amount = self.credit_open(credit_id)
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise BookError("the amount must be more than zero")
        if amount > open_amount:
            raise BookError(f"{credit_id} has {open_amount:.2f} left")
        if on < source["on"]:
            raise BookError(f"{on} is before the credit was given ({source['on']})")
        taken = [int(u["id"].rsplit("/", 1)[1]) for u in self._uses if u["credit"] == credit_id]
        # A deposit's id starts the use's id, so the invoice shows it as that deposit and it is never posted again.
        use_id = f"{'' if source['deposit'] or not doc_id else APPLIED}{credit_id}/{max(taken, default=0) + 1}"
        if doc_id:
            doc = self._doc(doc_id)
            if (doc.kind, doc.party) != (source["kind"], source["party"]):
                raise BookError(f"{doc_id} belongs to another customer or vendor than {credit_id}")
            if on < doc.posted_on:
                raise BookError(f"{on} is before the date of {doc_id} ({doc.posted_on})")
            if source["deposit"]:
                self.pay(doc_id, use_id, amount, on=on)
            else:
                self.credit(doc_id, use_id, amount)
        self._uses.append({"id": use_id, "credit": credit_id, "doc_id": doc_id, "on": on, "amount": f"{amount:.2f}"})
        return use_id

    def take_back_credit(self, credit_id):
        """Take a credit off every document it was used on. Money already paid out stays. Returns the count."""
        self._source(credit_id)
        undone = [u for u in self._uses if u["credit"] == credit_id and u["doc_id"]]
        for use in undone:
            doc = self._doc(use["doc_id"])
            inv = doc.invoice
            if any(r.payment_id == use["id"] for r in inv.refunds):
                raise BookError(f"part of {credit_id} on {use['doc_id']} was refunded, so it stays")
            doc.invoice = replace(inv, payments=tuple(p for p in inv.payments if p.payment_id != use["id"]),
                                  credits=tuple(c for c in inv.credits if c.credit_id != use["id"]))
            self._pay_dates.pop((use["doc_id"], use["id"]), None)
        self._uses = [u for u in self._uses if u not in undone]
        return len(undone)

    def cancel_party_credit(self, credit_id, on):
        source = self._source(credit_id)
        _date.fromisoformat(on)
        if source["deposit"]:
            raise BookError(f"{credit_id} is money received; pay it back instead of cancelling it")
        if source["cancelled_on"]:
            raise BookError(f"{credit_id} is already cancelled")
        if self.credit_uses(credit_id):
            raise BookError(f"{credit_id} has been used; take it off the invoices or bills first")
        if on < source["on"]:
            raise BookError(f"{on} is before the credit was given ({source['on']})")
        next(c for c in self._party_credits if c["id"] == credit_id)["cancelled_on"] = on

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
        dates = dict(getattr(self, "_adjusted_on", {}))
        dates.update({f"{u['doc_id']}/{u['id']}": u["on"] for u in self._uses if u["doc_id"]})
        after = lambda entry: dates.get(f"{doc_id}/{entry}", "") > as_of
        return (inv.balance + sum((p.amount for p in inv.payments if p.payment_id in later), Decimal("0"))
                + sum((c.amount for c in inv.credits if after(c.credit_id)), Decimal("0"))
                - sum((r.amount for r in inv.refunds if r.payment_id in later or after(r.refund_id)), Decimal("0")))

    def summary(self, kind, as_of, buckets=(30, 60, 90)):
        items = [{"id": d_id, "party": d.party, "balance": self.balance_as_of(d_id, as_of), "date": d.posted_on}
                 for d_id, d in self._docs.items() if d.kind == kind]
        items += [{"id": c["id"], "party": c["party"], "balance": -self.credit_open(c["id"], as_of),
                   "date": c["on"] or as_of} for c in self.credit_sources(kind)]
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
        if self._party_credits:
            data["party_credits"] = copy.deepcopy(self._party_credits)
        if self._uses:
            data["credit_uses"] = copy.deepcopy(self._uses)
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
        book._party_credits = copy.deepcopy(list(data.get("party_credits", [])))
        book._uses = copy.deepcopy(list(data.get("credit_uses", [])))
        return book

"""Receivables and payables book: invoice/bill lifecycle over the settlement rules in receivables.py.

Works on exact Decimal amounts and never posts to a ledger. Deposits apply oldest-first, the
merchant fee is recorded separately, and any excess is held as unapplied.
"""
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
    number: str = ""
    terms: str = ""
    due_on: str = ""
    lines: tuple = ()  # ((description, Decimal amount), ...)
    # Sales tax on an invoice: total = subtotal + tax_amount. Zero and blank when no tax applies.
    subtotal: object = None  # Decimal or None (None means subtotal equals total)
    tax_rate_id: str = ""
    tax_rate_name: str = ""
    tax_rate_percent: str = ""
    tax_amount: object = None  # Decimal or None
    # Purchase tax on a bill (sales tax charged by the vendor): total = subtotal + purchase_tax_amount.
    purchase_tax_percent: str = ""
    purchase_tax_account_id: str = ""
    purchase_tax_source: str = ""
    purchase_tax_amount: object = None  # Decimal or None


class ReceivablesBook:
    def __init__(self):
        self._docs = {}
        self._fees = []
        self._pay_dates = {}  # (doc_id, payment_id) -> ISO date the payment was recorded
        self._credit_dates = {}  # (doc_id, credit_id) -> ISO date the credit was recorded
        self._refund_dates = {}  # (doc_id, refund_id) -> ISO date the refund was recorded

    def _doc(self, doc_id):
        if doc_id not in self._docs:
            raise BookError(f"unknown document {doc_id!r}")
        return self._docs[doc_id]

    def create(self, kind, doc_id, party, total, posted_on, number=None, terms="", due_on="", lines=(),
               subtotal=None, tax_rate_id="", tax_rate_name="", tax_rate_percent="", tax_amount=None,
               purchase_tax_percent="", purchase_tax_account_id="", purchase_tax_source="",
               purchase_tax_amount=None):
        if kind not in _KINDS:
            raise BookError("kind must be AR or AP")
        if doc_id in self._docs:
            raise BookError(f"document {doc_id!r} already exists")
        if not isinstance(total, Decimal) or not total.is_finite() or total <= 0:
            raise BookError("total must be a positive finite Decimal")
        _date.fromisoformat(posted_on)
        if due_on:
            if _date.fromisoformat(due_on) < _date.fromisoformat(posted_on):
                raise BookError("due date cannot be before the document date")
        clean_tax = None
        clean_purchase = None
        clean_subtotal = None
        purchase_text = str(purchase_tax_percent or "")
        purchase_account = str(purchase_tax_account_id or "")
        purchase_source = str(purchase_tax_source or "")
        if (purchase_tax_amount is not None or purchase_text or purchase_account or purchase_source):
            if kind != "AP":
                raise BookError("purchase tax applies to bills only")
            if (purchase_tax_amount is None or subtotal is None or not purchase_text
                    or not purchase_account or not purchase_source):
                raise BookError("purchase tax needs a subtotal, percent, account and source")
            if tax_amount is not None or tax_rate_id:
                raise BookError("a document cannot carry both sales tax and purchase tax")
            if not isinstance(subtotal, Decimal) or not isinstance(purchase_tax_amount, Decimal):
                raise BookError("subtotal and purchase tax amount must be Decimals")
            if (not subtotal.is_finite() or not purchase_tax_amount.is_finite() or subtotal <= 0
                    or purchase_tax_amount <= 0):
                raise BookError("subtotal and purchase tax must be positive")
            if subtotal + purchase_tax_amount != total:
                raise BookError("subtotal plus purchase tax does not add up to the total")
            clean_purchase = purchase_tax_amount
            clean_subtotal = subtotal
        elif tax_amount is not None or tax_rate_id:
            if tax_amount is None or subtotal is None or not tax_rate_id:
                raise BookError("a tax rate needs a subtotal and a tax amount")
            if not isinstance(subtotal, Decimal) or not isinstance(tax_amount, Decimal):
                raise BookError("subtotal and tax amount must be Decimals")
            if not subtotal.is_finite() or not tax_amount.is_finite() or subtotal <= 0 or tax_amount < 0:
                raise BookError("subtotal must be positive and tax must not be negative")
            if subtotal + tax_amount != total:
                raise BookError("subtotal plus tax does not add up to the total")
            clean_tax = tax_amount
            clean_subtotal = subtotal
        clean_lines = tuple((str(description), Decimal(amount)) for description, amount in lines)
        self._docs[doc_id] = _Doc(kind, party, posted_on, Invoice(doc_id, party, total),
                                  number=str(number or doc_id), terms=str(terms or ""), due_on=str(due_on or ""),
                                  lines=clean_lines, subtotal=clean_subtotal,
                                  tax_rate_id=str(tax_rate_id or ""), tax_rate_name=str(tax_rate_name or ""),
                                  tax_rate_percent=str(tax_rate_percent or ""), tax_amount=clean_tax,
                                  purchase_tax_percent=purchase_text if clean_purchase is not None else "",
                                  purchase_tax_account_id=purchase_account if clean_purchase is not None else "",
                                  purchase_tax_source=purchase_source if clean_purchase is not None else "",
                                  purchase_tax_amount=clean_purchase)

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

    def credit(self, doc_id, credit_id, amount, on=""):
        self._apply(doc_id, lambda inv: apply_credit(inv, credit_id, amount))
        if on:
            _date.fromisoformat(on)
            self._credit_dates[(doc_id, credit_id)] = on

    def refund(self, doc_id, payment_id, refund_id, amount, on=""):
        self._apply(doc_id, lambda inv: refund_payment(inv, payment_id, refund_id, amount))
        if on:
            _date.fromisoformat(on)
            self._refund_dates[(doc_id, refund_id)] = on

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

    def summary(self, kind, as_of, buckets=(30, 60, 90)):
        items = [{"id": d_id, "party": d.party, "balance": d.invoice.balance, "date": d.posted_on}
                 for d_id, d in self._docs.items() if d.kind == kind and d.invoice.balance != 0]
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
            docs.append({
                "id": d_id, "kind": d.kind, "party": d.party, "posted_on": d.posted_on,
                "total": str(inv.total),
                "payments": [[p.payment_id, str(p.amount), self._pay_dates.get((d_id, p.payment_id), "")]
                             for p in inv.payments],
                "credits": [[c.credit_id, str(c.amount), self._credit_dates.get((d_id, c.credit_id), "")]
                            if self._credit_dates.get((d_id, c.credit_id)) else [c.credit_id, str(c.amount)]
                            for c in inv.credits],
                "refunds": [[r.refund_id, r.payment_id, str(r.amount),
                             self._refund_dates.get((d_id, r.refund_id), "")]
                            if self._refund_dates.get((d_id, r.refund_id))
                            else [r.refund_id, r.payment_id, str(r.amount)]
                            for r in inv.refunds],
                **({"number": d.number} if d.number and d.number != d_id else {}),
                **({"terms": d.terms} if d.terms else {}),
                **({"due_on": d.due_on} if d.due_on else {}),
                **({"lines": [[description, str(amount)] for description, amount in d.lines]}
                   if d.lines else {}),
                **({"subtotal": str(d.subtotal), "tax_rate_id": d.tax_rate_id,
                    "tax_rate_name": d.tax_rate_name, "tax_rate_percent": d.tax_rate_percent,
                    "tax_amount": str(d.tax_amount)}
                   if d.tax_amount and d.tax_amount != 0 else {}),
                **({"subtotal": str(d.subtotal), "purchase_tax_percent": d.purchase_tax_percent,
                    "purchase_tax_account_id": d.purchase_tax_account_id,
                    "purchase_tax_source": d.purchase_tax_source,
                    "purchase_tax_amount": str(d.purchase_tax_amount)}
                   if d.purchase_tax_amount and d.purchase_tax_amount != 0 else {})})
        return {"documents": docs,
                "fees": [{"deposit_id": f["deposit_id"], "party": f["party"], "fee": str(f["fee"]),
                          "on": f.get("on", ""),
                          **({"gross": str(f["gross"]), "unapplied": str(f["unapplied"])}
                             if "gross" in f else {}),
                          **({"basis": f["basis"]} if "basis" in f else {})}
                         for f in self._fees]}

    @classmethod
    def from_dict(cls, data):
        book = cls()
        for item in data["documents"]:
            credits = [(c[0], c[1]) for c in item["credits"]]
            refunds = [(r[0], r[1], r[2]) for r in item["refunds"]]
            inv = Invoice(item["id"], item["party"], Decimal(item["total"]),
                          tuple(PaymentApplication(p[0], Decimal(p[1])) for p in item["payments"]),
                          tuple(CreditApplication(c, Decimal(a)) for c, a in credits),
                          tuple(RefundApplication(r, p, Decimal(a)) for r, p, a in refunds))
            lines = tuple((str(line[0]), Decimal(line[1])) for line in item.get("lines", []))
            subtotal = tax_amount = purchase_amount = None
            p_percent = p_account = p_source = ""
            sales_present = any(k in item for k in ("tax_rate_id", "tax_rate_name", "tax_rate_percent", "tax_amount"))
            purchase_present = any(k in item for k in ("purchase_tax_percent", "purchase_tax_account_id",
                                                       "purchase_tax_source", "purchase_tax_amount"))
            if sales_present and purchase_present:
                raise BookError("a saved document carries both sales tax and purchase tax")
            if sales_present:
                if not all(k in item for k in ("subtotal", "tax_rate_id", "tax_amount")):
                    raise BookError("a saved invoice has incomplete sales tax fields")
                try:
                    subtotal = Decimal(item["subtotal"])
                    tax_amount = Decimal(item["tax_amount"])
                except Exception:
                    raise BookError("a saved invoice has an invalid sales tax amount") from None
                if (not subtotal.is_finite() or not tax_amount.is_finite() or subtotal <= 0
                        or tax_amount < 0 or subtotal + tax_amount != inv.total):
                    raise BookError("a saved invoice's subtotal and tax do not add up to its total")
                if not str(item["tax_rate_id"] or "").strip():
                    raise BookError("a saved invoice has sales tax but no tax rate id")
            elif purchase_present:
                if item["kind"] != "AP":
                    raise BookError("a saved invoice cannot carry purchase tax")
                required = ("subtotal", "purchase_tax_percent", "purchase_tax_account_id",
                            "purchase_tax_source", "purchase_tax_amount")
                if not all(k in item for k in required):
                    raise BookError("a saved bill has incomplete purchase tax fields")
                try:
                    subtotal = Decimal(item["subtotal"])
                    purchase_amount = Decimal(item["purchase_tax_amount"])
                except Exception:
                    raise BookError("a saved bill has an invalid purchase tax amount") from None
                if (not subtotal.is_finite() or not purchase_amount.is_finite() or subtotal <= 0
                        or purchase_amount <= 0 or subtotal + purchase_amount != inv.total):
                    raise BookError("a saved bill's subtotal and purchase tax do not add up to its total")
                p_percent = str(item["purchase_tax_percent"] or "").strip()
                p_account = str(item["purchase_tax_account_id"] or "").strip()
                p_source = str(item["purchase_tax_source"] or "").strip()
                if not p_percent or not p_account or not p_source:
                    raise BookError("a saved bill has purchase tax but misses its percent, account or source")
            elif "subtotal" in item:
                raise BookError("a saved document has a subtotal but no tax fields")
            book._docs[item["id"]] = _Doc(item["kind"], item["party"], item["posted_on"], inv,
                                          number=item.get("number") or item["id"], terms=item.get("terms", ""),
                                          due_on=item.get("due_on", ""), lines=lines, subtotal=subtotal,
                                          tax_rate_id=str(item.get("tax_rate_id", "") or ""),
                                          tax_rate_name=str(item.get("tax_rate_name", "") or ""),
                                          tax_rate_percent=str(item.get("tax_rate_percent", "") or ""),
                                          tax_amount=tax_amount, purchase_tax_percent=p_percent,
                                          purchase_tax_account_id=p_account, purchase_tax_source=p_source,
                                          purchase_tax_amount=purchase_amount)
            for p in item["payments"]:
                if len(p) > 2 and p[2]:
                    book._pay_dates[(item["id"], p[0])] = p[2]
            for c in item["credits"]:
                if len(c) > 2 and c[2]:
                    _date.fromisoformat(c[2])
                    book._credit_dates[(item["id"], c[0])] = c[2]
            for r in item["refunds"]:
                if len(r) > 3 and r[3]:
                    _date.fromisoformat(r[3])
                    book._refund_dates[(item["id"], r[0])] = r[3]
        book._fees = [{"deposit_id": f["deposit_id"], "party": f["party"], "fee": Decimal(f["fee"]),
                       "on": f.get("on", ""),
                       **({"gross": Decimal(f["gross"]), "unapplied": Decimal(f["unapplied"])}
                          if "gross" in f else {}),
                      **({"basis": f["basis"]} if "basis" in f else {})}
                      for f in data["fees"]]
        return book

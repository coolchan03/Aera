"""Operational AR/AP documents and settlement lineage, without ledger posting."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class DocumentError(ValueError):
    pass


def _amount(value, label):
    if not isinstance(value, str):
        raise DocumentError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise DocumentError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount <= 0:
        raise DocumentError(f"{label} must be positive and finite.")
    return amount


def _fee(value):
    if not isinstance(value, str):
        raise DocumentError("Settlement fee must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise DocumentError("Settlement fee is invalid.") from error
    if not amount.is_finite() or amount < 0:
        raise DocumentError("Settlement fee must be nonnegative and finite.")
    return amount


def _format(value):
    return format(value, "f")


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass
class Document:
    kind: str
    document_id: str
    counterparty_id: str
    original_amount: str
    balance: str
    status: str
    posting_required: bool
    due_date: date | None = None
    source_id: str | None = None


class ArApBook:
    _KINDS = {"invoice", "bill", "credit", "refund", "estimate", "purchase_order"}

    def __init__(self):
        self._documents = {}
        self._payments = []
        self._fees = {}
        self._settlement_types = {}
        self._review_notes = {}
        self._reversals = {}
        self._source_ids = set()

    @property
    def settlements(self):
        return tuple(MappingProxyType({"document_id": document_id, "source_id": source_id,
                                       "amount": amount, "fee": _format(self._fees.get(source_id, Decimal("0"))),
                                       "type": self._settlement_types.get(source_id, "payment")})
                     for document_id, source_id, amount in self._payments)

    @property
    def settlement_history(self):
        """Return settlement and reversal lineage for review/export consumers."""
        events = [{"action": "settled", "document_id": document_id,
                   "source_id": source_id, "amount": amount,
                   "fee": _format(self._fees.get(source_id, Decimal("0"))),
                   "type": self._settlement_types.get(source_id, "payment")}
                  for document_id, source_id, amount in self._payments]
        events.extend({"action": "reversed", **dict(self._reversals[key])}
                      for key in self._reversals)
        return tuple(MappingProxyType(dict(event)) for event in events)

    @property
    def reversals(self):
        return tuple(MappingProxyType(dict(self._reversals[key])) for key in sorted(self._reversals))

    def documents(self, *, counterparty_id=None, kind=None):
        if counterparty_id is not None and (not isinstance(counterparty_id, str) or not counterparty_id.strip()):
            raise DocumentError("Counterparty filter is invalid.")
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind is not None and kind_key not in self._KINDS:
            raise DocumentError("Document kind filter is unsupported.")
        counterparty = counterparty_id.strip() if isinstance(counterparty_id, str) else None
        records = (document for document in self._documents.values()
                   if (counterparty is None or document.counterparty_id == counterparty)
                   and (kind is None or document.kind == kind_key))
        return tuple(Document(document.kind, document.document_id, document.counterparty_id,
                              document.original_amount, document.balance, document.status,
                              document.posting_required, document.due_date, document.source_id)
                     for document in sorted(records, key=lambda item: item.document_id))

    def document_snapshot(self, document_id):
        key = document_id.strip() if isinstance(document_id, str) else document_id
        document = self._documents.get(key)
        if document is None:
            raise DocumentError("Document was not found.")
        return Document(document.kind, document.document_id, document.counterparty_id,
                        document.original_amount, document.balance, document.status,
                        document.posting_required, document.due_date, document.source_id)

    def add_document(self, kind, document_id, counterparty_id, amount, *, due_date=None, source_id=None):
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind_key not in self._KINDS:
            raise DocumentError("Unsupported AR/AP document kind.")
        if not isinstance(document_id, str) or not document_id.strip():
            raise DocumentError("Document ID is required.")
        if not isinstance(counterparty_id, str) or not counterparty_id.strip():
            raise DocumentError("Counterparty ID is required.")
        document_key = document_id.strip()
        counterparty_key = counterparty_id.strip()
        if document_key in self._documents:
            raise DocumentError("Document ID already exists.")
        value = _amount(amount, "Document amount")
        if due_date is not None and not isinstance(due_date, date):
            raise DocumentError("Due date must be a date.")
        source_key = None
        if source_id is not None:
            if not isinstance(source_id, str) or not source_id.strip():
                raise DocumentError("Document source ID must be a nonempty string.")
            source_key = source_id.strip()
            if source_key in self._source_ids:
                raise DocumentError("Document source ID was already applied.")
        posting_required = kind_key not in {"estimate", "purchase_order"}
        document = Document(kind_key, document_key, counterparty_key, _format(value),
                            _format(value), "open", posting_required, due_date, source_key)
        self._documents[document_key] = document
        if source_key is not None:
            self._source_ids.add(source_key)
        return document

    def add_documents(self, documents):
        if not isinstance(documents, (tuple, list)) or not documents:
            raise DocumentError("A nonempty document batch is required.")
        original = dict(self._documents)
        original_sources = set(self._source_ids)
        created = []
        try:
            for values in documents:
                if not isinstance(values, dict):
                    raise DocumentError("Batch documents must be objects.")
                allowed = {"kind", "document_id", "counterparty_id", "amount", "due_date", "source_id"}
                if set(values) - allowed:
                    raise DocumentError("Batch document fields are invalid.")
                created.append(self.add_document(values["kind"], values["document_id"],
                                                 values["counterparty_id"], values["amount"],
                                                 due_date=values.get("due_date"),
                                                 source_id=values.get("source_id")))
        except Exception:
            self._documents = original
            self._source_ids = original_sources
            raise
        return tuple(created)

    def aging(self, as_of):
        """Return open AR/AP balances in standard due-date aging buckets."""
        if not isinstance(as_of, date):
            raise DocumentError("Aging date must be a date.")
        buckets = {name: {"total": "0.00", "documents": []}
                   for name in ("current", "1_30", "31_60", "61_90", "over_90")}
        for document in self._documents.values():
            if not document.posting_required or document.due_date is None or Decimal(document.balance) <= 0:
                continue
            days_overdue = max(0, (as_of - document.due_date).days)
            bucket = ("current" if days_overdue == 0 else
                      "1_30" if days_overdue <= 30 else
                      "31_60" if days_overdue <= 60 else
                      "61_90" if days_overdue <= 90 else "over_90")
            entry = buckets[bucket]
            entry["total"] = _format(Decimal(entry["total"]) + Decimal(document.balance))
            entry["documents"].append({"document_id": document.document_id,
                                       "counterparty_id": document.counterparty_id,
                                       "kind": document.kind,
                                       "balance": document.balance,
                                       "due_date": document.due_date.isoformat(),
                                       "source_id": document.source_id})
        return _freeze(buckets)

    def forecast(self, start_date, horizon_days):
        if not isinstance(start_date, date) or type(horizon_days) is not int or horizon_days < 0:
            raise DocumentError("Forecast start date and horizon are invalid.")
        end_date = start_date.fromordinal(start_date.toordinal() + horizon_days)
        totals = {}
        for document in self._documents.values():
            if (not document.posting_required or document.due_date is None or
                    Decimal(document.balance) <= 0 or not start_date <= document.due_date <= end_date):
                continue
            counterparty = document.counterparty_id
            totals[counterparty] = _format(Decimal(totals.get(counterparty, "0")) + Decimal(document.balance))
        return _freeze(totals)

    def counterparty_summary(self):
        summary = {}
        for document in self._documents.values():
            if not document.posting_required:
                continue
            row = summary.setdefault(document.counterparty_id, {"original": Decimal("0"),
                                                                 "open": Decimal("0"),
                                                                 "settled": Decimal("0"),
                                                                 "source_ids": []})
            sign = Decimal("-1") if document.kind in {"credit", "refund"} else Decimal("1")
            original = Decimal(document.original_amount) * sign
            open_balance = Decimal(document.balance) * sign
            row["original"] += original
            row["open"] += open_balance
            row["settled"] += original - open_balance
            if document.source_id is not None:
                row["source_ids"].append(document.source_id)
            row["source_ids"].extend(source_id for document_id, source_id, amount in self._payments
                                     if document_id == document.document_id)
            row["source_ids"].extend(reversal["reversal_source_id"] for reversal in self._reversals.values()
                                     if reversal["document_id"] == document.document_id)
        return _freeze({counterparty: {key: (_format(value) if key != "source_ids" else
                                            tuple(sorted(set(value))))
                                      for key, value in values.items()}
                        for counterparty, values in sorted(summary.items())})

    def apply_payment(self, document_id, amount, source_id, *, fee="0.00"):
        if not isinstance(document_id, str) or not document_id.strip():
            raise DocumentError("Document ID is required.")
        document_key = document_id.strip()
        document = self._documents.get(document_key)
        if document is None:
            raise DocumentError("Document was not found.")
        if not document.posting_required:
            raise DocumentError("Nonposting documents cannot receive payments.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Payment source ID is required.")
        source_key = source_id.strip()
        if source_key in self._source_ids:
            raise DocumentError("Payment source was already applied.")
        payment = _amount(amount, "Payment amount")
        settlement_fee = _fee(fee)
        balance = Decimal(document.balance)
        if payment > balance:
            raise DocumentError("Payment exceeds the open balance.")
        document.balance = _format(balance - payment)
        document.status = "paid" if balance == payment else "partially_paid"
        self._payments.append((document_key, source_key, _format(payment)))
        self._fees[source_key] = settlement_fee
        self._settlement_types[source_key] = "payment"
        self._source_ids.add(source_key)
        return document

    def apply_refund(self, document_id, amount, source_id, *, fee="0.00"):
        document = self.apply_payment(document_id, amount, source_id, fee=fee)
        self._settlement_types[source_id.strip()] = "refund"
        return document

    def apply_deposit(self, document_id, amount, source_id, *, fee="0.00"):
        document = self.apply_payment(document_id, amount, source_id, fee=fee)
        self._settlement_types[source_id.strip()] = "deposit"
        return document

    def apply_settlements(self, settlements):
        """Apply payment-like settlements atomically as one import batch."""
        if not isinstance(settlements, (tuple, list)) or not settlements:
            raise DocumentError("A nonempty settlement batch is required.")
        allowed = {"document_id", "amount", "source_id", "fee", "type"}
        original_documents = {
            key: Document(document.kind, document.document_id, document.counterparty_id,
                          document.original_amount, document.balance, document.status,
                          document.posting_required, document.due_date, document.source_id)
            for key, document in self._documents.items()
        }
        original_payments = list(self._payments)
        original_fees = dict(self._fees)
        original_types = dict(self._settlement_types)
        original_sources = set(self._source_ids)
        try:
            results = []
            for values in settlements:
                if not isinstance(values, dict) or set(values) - allowed:
                    raise DocumentError("Batch settlement fields are invalid.")
                settlement_type = values.get("type", "payment")
                if settlement_type not in {"payment", "deposit", "refund"}:
                    raise DocumentError("Batch settlement type is unsupported.")
                document = self.apply_payment(values.get("document_id"), values.get("amount"),
                                              values.get("source_id"), fee=values.get("fee", "0.00"))
                source_key = values["source_id"].strip()
                self._settlement_types[source_key] = settlement_type
                results.append(document)
        except Exception:
            self._documents = original_documents
            self._payments = original_payments
            self._fees = original_fees
            self._settlement_types = original_types
            self._source_ids = original_sources
            raise
        return tuple(results)

    def reverse_settlement(self, source_id, reversal_source_id):
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Settlement source ID is required.")
        if not isinstance(reversal_source_id, str) or not reversal_source_id.strip():
            raise DocumentError("Settlement reversal source ID is required.")
        source_key, reversal_key = source_id.strip(), reversal_source_id.strip()
        if source_key in self._reversals:
            raise DocumentError("Settlement was already reversed.")
        if reversal_key in self._source_ids:
            raise DocumentError("Settlement reversal source ID was already applied.")
        payment = next((item for item in self._payments if item[1] == source_key), None)
        if payment is None:
            raise DocumentError("Settlement was not found.")
        document_id, _, amount = payment
        document = self._documents[document_id]
        restored = Decimal(document.balance) + Decimal(amount)
        if restored > Decimal(document.original_amount):
            raise DocumentError("Settlement reversal exceeds the original document amount.")
        document.balance = _format(restored)
        document.status = "open" if restored == Decimal(document.original_amount) else "partially_paid"
        reversal = {"document_id": document_id, "source_id": source_key,
                    "reversal_source_id": reversal_key, "amount": amount,
                    "fee": _format(self._fees.get(source_key, Decimal("0"))),
                    "type": self._settlement_types.get(source_key, "payment")}
        self._reversals[source_key] = reversal
        self._source_ids.add(reversal_key)
        return MappingProxyType(dict(reversal))

    def add_review_note(self, document_id, text, actor, source_id=None):
        document_key = document_id.strip() if isinstance(document_id, str) else document_id
        if document_key not in self._documents:
            raise DocumentError("Document was not found.")
        if not isinstance(text, str) or not text.strip() or not isinstance(actor, str) or not actor.strip():
            raise DocumentError("Review note text and actor are required.")
        source_key = None
        if source_id is not None:
            if not isinstance(source_id, str) or not source_id.strip():
                raise DocumentError("Review note source ID must be a nonempty string.")
            source_key = source_id.strip()
            if source_key in self._source_ids:
                raise DocumentError("Review note source ID was already applied.")
        note = {"document_id": document_key, "text": text.strip(), "actor": actor.strip(),
                "sequence": len(self._review_notes.get(document_key, ())) + 1}
        if source_key is not None:
            note["source_id"] = source_key
            self._source_ids.add(source_key)
        self._review_notes.setdefault(document_key, []).append(note)
        return dict(note)

    def review_notes(self, document_id):
        document_key = document_id.strip() if isinstance(document_id, str) else document_id
        if document_key not in self._documents:
            raise DocumentError("Document was not found.")
        return tuple(MappingProxyType(dict(note))
                     for note in self._review_notes.get(document_key, ()))

    def apply_credit(self, credit_id, target_id, amount, source_id):
        credit_key = credit_id.strip() if isinstance(credit_id, str) else credit_id
        target_key = target_id.strip() if isinstance(target_id, str) else target_id
        credit = self._documents.get(credit_key)
        target = self._documents.get(target_key)
        if credit is None or target is None or credit.kind != "credit":
            raise DocumentError("A valid credit and target document are required.")
        if target.kind not in {"invoice", "bill"} or credit.counterparty_id != target.counterparty_id:
            raise DocumentError("Credit and target counterparty/document are incompatible.")
        if not isinstance(source_id, str) or not source_id.strip() or source_id.strip() in self._source_ids:
            raise DocumentError("Credit source ID was already applied or is missing.")
        value = _amount(amount, "Credit amount")
        credit_balance, target_balance = Decimal(credit.balance), Decimal(target.balance)
        if value > credit_balance or value > target_balance:
            raise DocumentError("Credit exceeds an open balance.")
        credit.balance = _format(credit_balance - value)
        target.balance = _format(target_balance - value)
        credit.status = "paid" if credit_balance == value else "partially_paid"
        target.status = "paid" if target_balance == value else "partially_paid"
        source_key = source_id.strip()
        self._payments.append((target_key, source_key, _format(value)))
        self._fees[source_key] = Decimal("0")
        self._settlement_types[source_key] = "credit"
        self._source_ids.add(source_key)
        return target

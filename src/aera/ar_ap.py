"""Operational AR/AP documents and settlement lineage, without ledger posting."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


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


def _format(value):
    return format(value, "f")


@dataclass
class Document:
    kind: str
    document_id: str
    counterparty_id: str
    original_amount: str
    balance: str
    status: str
    posting_required: bool


class ArApBook:
    _KINDS = {"invoice", "bill", "credit", "refund", "estimate", "purchase_order"}

    def __init__(self):
        self._documents = {}
        self._payments = []

    def add_document(self, kind, document_id, counterparty_id, amount):
        if kind not in self._KINDS:
            raise DocumentError("Unsupported AR/AP document kind.")
        if not isinstance(document_id, str) or not document_id.strip():
            raise DocumentError("Document ID is required.")
        if not isinstance(counterparty_id, str) or not counterparty_id.strip():
            raise DocumentError("Counterparty ID is required.")
        if document_id in self._documents:
            raise DocumentError("Document ID already exists.")
        value = _amount(amount, "Document amount")
        posting_required = kind not in {"estimate", "purchase_order"}
        document = Document(kind, document_id, counterparty_id, _format(value),
                            _format(value), "open", posting_required)
        self._documents[document_id] = document
        return document

    def apply_payment(self, document_id, amount, source_id):
        document = self._documents.get(document_id)
        if document is None:
            raise DocumentError("Document was not found.")
        if not document.posting_required:
            raise DocumentError("Nonposting documents cannot receive payments.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Payment source ID is required.")
        if any(source == source_id.strip() for _, source, _ in self._payments):
            raise DocumentError("Payment source was already applied.")
        payment = _amount(amount, "Payment amount")
        balance = Decimal(document.balance)
        if payment > balance:
            raise DocumentError("Payment exceeds the open balance.")
        document.balance = _format(balance - payment)
        document.status = "paid" if balance == payment else "partially_paid"
        self._payments.append((document_id, source_id.strip(), _format(payment)))
        return document

    def apply_credit(self, credit_id, target_id, amount, source_id):
        credit = self._documents.get(credit_id)
        target = self._documents.get(target_id)
        if credit is None or target is None or credit.kind != "credit":
            raise DocumentError("A valid credit and target document are required.")
        if target.kind not in {"invoice", "bill"} or credit.counterparty_id != target.counterparty_id:
            raise DocumentError("Credit and target counterparty/document are incompatible.")
        if not isinstance(source_id, str) or not source_id.strip() or any(source == source_id.strip() for _, source, _ in self._payments):
            raise DocumentError("Credit source ID was already applied or is missing.")
        value = _amount(amount, "Credit amount")
        credit_balance, target_balance = Decimal(credit.balance), Decimal(target.balance)
        if value > credit_balance or value > target_balance:
            raise DocumentError("Credit exceeds an open balance.")
        credit.balance = _format(credit_balance - value)
        target.balance = _format(target_balance - value)
        credit.status = "paid" if credit_balance == value else "partially_paid"
        target.status = "paid" if target_balance == value else "partially_paid"
        self._payments.append((target_id, source_id.strip(), _format(value)))
        return target

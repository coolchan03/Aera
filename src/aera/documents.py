"""Nonposting sales documents (estimates; purchase orders follow the same rule)."""
from dataclasses import dataclass, replace
from decimal import Decimal

from aera.receivables import Invoice


class DocumentError(ValueError):
    pass


@dataclass(frozen=True)
class Estimate:
    document_id: str
    party_id: str
    total: Decimal
    status: str = "draft"

    posts_to_ledger = False  # estimates never create ledger entries

    def __post_init__(self):
        if not isinstance(self.total, Decimal) or not self.total.is_finite() or self.total <= 0:
            raise DocumentError("total must be a positive finite Decimal")


@dataclass(frozen=True)
class Conversion:
    estimate: Estimate
    invoice: Invoice
    source_document_id: str


def convert_to_invoice(estimate, invoice_id, approved):
    """Create an invoice from an estimate once, and only with explicit approval."""
    if not approved:
        raise DocumentError("conversion requires explicit approval")
    if estimate.status == "converted":
        raise DocumentError(f"estimate {estimate.document_id!r} already converted")
    invoice = Invoice(invoice_id, estimate.party_id, estimate.total)
    return Conversion(replace(estimate, status="converted"), invoice, estimate.document_id)


@dataclass(frozen=True)
class PurchaseOrder:
    """Nonposting purchase order. Converts to a bill once, only with explicit approval."""
    document_id: str
    party_id: str
    total: Decimal
    status: str = "draft"

    posts_to_ledger = False

    def __post_init__(self):
        if not isinstance(self.total, Decimal) or not self.total.is_finite() or self.total <= 0:
            raise DocumentError("total must be a positive finite Decimal")


@dataclass(frozen=True)
class Bill:
    bill_id: str
    party_id: str
    total: Decimal


@dataclass(frozen=True)
class PurchaseOrderConversion:
    purchase_order: PurchaseOrder
    bill: Bill
    source_document_id: str


def convert_po_to_bill(purchase_order, bill_id, approved):
    if not approved:
        raise DocumentError("conversion requires explicit approval")
    if purchase_order.status == "converted":
        raise DocumentError(f"purchase order {purchase_order.document_id!r} already converted")
    bill = Bill(bill_id, purchase_order.party_id, purchase_order.total)
    return PurchaseOrderConversion(replace(purchase_order, status="converted"), bill,
                                   purchase_order.document_id)

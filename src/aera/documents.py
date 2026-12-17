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

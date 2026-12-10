"""Customer and vendor filter clauses for ledger reports (Section 17), rough draft.

Default choice: customer filters the line's customer_id; vendor filters the
header's vendor_id via the line's transaction. Location and department have no models, so they are not
filterable here. Not yet wired into the P&L or Balance Sheet queries.
"""

from sqlalchemy import select

from app.models.transactions import Transaction, TransactionLine


def line_filters(customer_id=None, vendor_id=None) -> list:
    clauses = []
    if customer_id is not None:
        clauses.append(TransactionLine.customer_id == int(customer_id))
    if vendor_id is not None:
        # vendor_id lives on the transaction header, not the line
        clauses.append(TransactionLine.transaction_id.in_(
            select(Transaction.id).where(Transaction.vendor_id == int(vendor_id))
        ))
    return clauses

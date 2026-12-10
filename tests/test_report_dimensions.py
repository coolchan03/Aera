"""Customer and vendor line filters (rough draft)."""

from sqlalchemy import select

from app.models.transactions import TransactionLine
from app.services.report_dimensions import line_filters


def _sql(clauses):
    stmt = select(TransactionLine.id).where(*clauses)
    return str(stmt.compile(compile_kwargs={"literal_binds": True}))


def test_no_filter_gives_no_clauses():
    assert line_filters() == []


def test_customer_and_vendor_read_their_line_columns():
    sql = _sql(line_filters(customer_id="5", vendor_id=7))
    assert "transaction_lines.customer_id = 5" in sql
    assert "transactions.vendor_id = 7" in sql
    assert "transaction_lines.transaction_id IN" in sql

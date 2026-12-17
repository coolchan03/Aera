"""Feed transactions as import rows, plus cross-source duplicate detection."""
from decimal import Decimal, InvalidOperation

from aera.imports import ImportRow


def feed_to_rows(transactions):
    """Convert feed transactions to ImportRow. The content hash is the feed fingerprint, so a re-sync
    classifies as duplicate; source_row is the 1-based position in the feed response."""
    return [ImportRow(index,
                      {"date": t.date, "payee": t.description, "amount": format(t.amount, "f"),
                       "provider_id": t.provider_id},
                      t.fingerprint)
            for index, t in enumerate(transactions, start=1)]


def _key(row):
    try:
        return row.fields["date"], Decimal(row.fields["amount"].strip().lstrip("+"))
    except (KeyError, InvalidOperation):
        return None


def find_cross_source_duplicates(rows_a, rows_b):
    """Pairs (a, b) from different sources with the same date and numerically equal amount.
    These are possible duplicates for a human to resolve; nothing is merged or dropped automatically."""
    pairs = []
    for a in rows_a:
        key_a = _key(a)
        if key_a is None:
            continue
        for b in rows_b:
            if _key(b) == key_a:
                pairs.append((a, b))
    return pairs

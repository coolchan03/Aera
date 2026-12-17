"""Bridge from reviewed import rows to PostingCommand objects. Output still goes through the common
validate_posting / CompanyService.post boundary; this module never mutates a ledger."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid5

from aera.models import PostingCommand, SplitInput


class ImportPostingError(ValueError):
    pass


@dataclass(frozen=True)
class ReviewedRow:
    row: object                 # ImportRow already mapped to date/payee/amount fields
    status: str                 # "new", "duplicate" or "conflict"
    category_account_id: object  # the reviewer's chosen offset account, or None


def build_commands(rows, company_id, currency, bank_account_id, batch_id):
    """One command per new row. Deterministic IDs make a re-run of the same batch idempotent."""
    namespace = UUID(batch_id)
    commands = []
    for item in rows:
        if item.status == "duplicate":
            continue
        row = item.row
        if item.status == "conflict":
            raise ImportPostingError(f"row {row.source_row} is an unresolved in-file conflict")
        if not item.category_account_id:
            raise ImportPostingError(f"row {row.source_row} has no reviewed category; no suspense account is invented")
        try:
            amount = Decimal(row.fields["amount"])
        except (InvalidOperation, KeyError):
            raise ImportPostingError(f"row {row.source_row} has no valid amount") from None
        if not amount.is_finite() or amount == 0:
            raise ImportPostingError(f"row {row.source_row} amount must be non-zero and finite")
        text = row.fields["amount"].strip()
        offset = text[1:] if text.startswith("-") else "-" + text.lstrip("+")
        description = f"{row.fields.get('payee', '')} (import row {row.source_row})"
        commands.append(PostingCommand(
            str(uuid5(namespace, row.content_hash)), company_id, row.fields["date"], currency, description,
            (SplitInput(bank_account_id, text), SplitInput(item.category_account_id, offset))))
    return commands

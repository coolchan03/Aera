# DRAFT (M21.03): deterministic validation of AI output before it is shown or stored.
# Rejects unknown accounts, non-decimal amounts, impossible dates. Same input, same result.

from __future__ import annotations

import re
from datetime import date

_DECIMAL = re.compile(r"^-?[0-9]+(?:\.[0-9]{1,2})?$")


def validate_output(output: dict, known_account_ids: set[str]) -> list[str]:
    """Return a sorted list of rejection reasons; empty means accepted."""
    reasons: list[str] = []
    amount = output.get("amount")
    if not isinstance(amount, str) or not _DECIMAL.match(amount):
        reasons.append("amount is not an exact decimal string")
    try:
        date.fromisoformat(str(output.get("date", "")))
    except ValueError:
        reasons.append("date is not a real calendar date")
    if output.get("account_id") not in known_account_ids:
        reasons.append("account is not in the chart of accounts")
    return sorted(reasons)

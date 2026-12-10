"""Save Template payloads for the financial reporting workspace (Section 17).

Rough draft. Builds the body for POST /api/saved-reports from a checked
customisation, so a template keeps only what the report applies today.
Planned options are dropped, not stored, so a template never claims a filter
that is not in effect.
"""

import json

from app.services.report_notes import MAX_STATEMENT_NOTE_CHARS
from app.services.report_options import normalize

MAX_NAME_CHARS = 120
MAX_PARAMS_BYTES = 64 * 1024  # same cap as the saved-reports route
REPORT_TYPES = {"profit-loss": "profit_loss", "balance-sheet": "balance_sheet"}


def build_template(name, report: str, options: dict, notes: str = "") -> dict:
    """Return {"name", "report_type", "parameters"}; raises ValueError."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("template name is required")
    name = name.strip()
    if len(name) > MAX_NAME_CHARS:
        raise ValueError(f"template name may be at most {MAX_NAME_CHARS} characters")
    if report not in REPORT_TYPES:
        raise ValueError("report must be profit-loss or balance-sheet")
    if not isinstance(notes, str):
        raise ValueError("notes must be text")
    if len(notes) > MAX_STATEMENT_NOTE_CHARS:
        raise ValueError(f"notes may contain at most {MAX_STATEMENT_NOTE_CHARS} characters")

    checked = normalize(options)
    parameters = dict(checked["applied"])
    if notes:
        parameters["notes"] = notes
    if len(json.dumps(parameters).encode("utf-8")) > MAX_PARAMS_BYTES:
        raise ValueError("template is too large to save")
    return {"name": name, "report_type": REPORT_TYPES[report], "parameters": parameters}

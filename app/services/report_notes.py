"""Plain-text disclosures in the existing SavedReport parameter store."""

from fastapi import HTTPException

MAX_STATEMENT_NOTE_CHARS = 8000


def financial_statement_notes(parameters: dict) -> str:
    """Validate without interpreting markup or changing financial amounts."""
    notes = parameters.get("notes", "")
    if not isinstance(notes, str):
        raise HTTPException(status_code=400, detail="Statement notes must be text")
    if len(notes) > MAX_STATEMENT_NOTE_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"Statement notes may contain at most {MAX_STATEMENT_NOTE_CHARS} characters",
        )
    return notes

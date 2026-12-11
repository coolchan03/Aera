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


MAX_COVER_TITLE_CHARS = 200


def financial_statement_cover(parameters: dict) -> dict:
    """The optional cover page of a statements pack (M12.03): a title and
    a text block from the saved template. Empty when neither is set."""
    title = parameters.get("cover_title", "")
    text = parameters.get("cover_text", "")
    if not isinstance(title, str) or not isinstance(text, str):
        raise HTTPException(status_code=400, detail="Cover title and text must be text")
    if len(title) > MAX_COVER_TITLE_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"Cover title may contain at most {MAX_COVER_TITLE_CHARS} characters",
        )
    if len(text) > MAX_STATEMENT_NOTE_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"Cover text may contain at most {MAX_STATEMENT_NOTE_CHARS} characters",
        )
    return {"title": title.strip(), "text": text}


def apply_statement_template(sections: list, parameters: dict, pl: dict) -> list:
    """The saved template's cover page first and its notes last, on any
    statements pack (the route's PDF and the accountants' package), so both
    print the same pages from the same template."""
    cover = financial_statement_cover(parameters)
    notes = financial_statement_notes(parameters)
    period = f"{pl['start_date']} – {pl['end_date']} ({pl['basis']} basis)"
    out = list(sections)
    if cover["title"]:
        out.insert(
            0,
            {"title": cover["title"], "period": period, "columns": [], "rows": [], "disclosure": cover["text"]},
        )
    if notes.strip():
        out.append(
            {
                "title": "Notes to the Financial Statements",
                "period": period,
                "columns": [],
                "rows": [],
                "disclosure": notes,
            }
        )
    return out

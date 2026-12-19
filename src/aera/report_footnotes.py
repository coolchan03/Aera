"""Company-wide report footnotes, saved in the records group "report_footnotes".

Footnotes are free text the owner types (for example "These reports have not been audited.").
They are separate from sales tax and from report figures: they never change a number. When the
company has no saved footnote setting, the default note is used. Saved notes can be edited or
removed; an empty saved list means "no footnotes".

The helpers in this module also add footnotes to exported report text. Nothing here computes a
figure or writes to the ledger.
"""
import csv
import io

from aera.company_records import load_state, update_group

GROUP = "report_footnotes"
DEFAULT_NOTES = ("These reports have not been audited.",)
MAX_NOTES = 10
MAX_LENGTH = 300


class ReportFootnotesError(ValueError):
    """Refused with a reason. Nothing was saved when this is raised."""


def _empty_group():
    # notes is None until the owner saves a choice; then it is an explicit list (possibly empty).
    return {"notes": None}


def _clean_lines(lines):
    if isinstance(lines, (str, bytes)) or not isinstance(lines, (list, tuple)):
        raise ReportFootnotesError("Footnotes must be a list of text lines.")
    if len(lines) > MAX_NOTES:
        raise ReportFootnotesError(f"Use at most {MAX_NOTES} footnote lines.")
    cleaned = []
    for line in lines:
        if not isinstance(line, str):
            raise ReportFootnotesError("Each footnote line must be text.")
        text = line.strip()
        if not text:
            raise ReportFootnotesError("A footnote line is empty. Remove the empty line or type text.")
        if len(text) > MAX_LENGTH:
            raise ReportFootnotesError(f"Each footnote line must be at most {MAX_LENGTH} characters.")
        if "\n" in text or "\r" in text:
            raise ReportFootnotesError("Each footnote line must be on one line.")
        cleaned.append(text)
    return cleaned


def _validated(raw):
    if not isinstance(raw, dict) or "notes" not in raw or set(raw) != {"notes"}:
        raise ReportFootnotesError("Saved report footnotes have an unexpected shape.")
    notes = raw["notes"]
    if notes is None:
        return {"notes": None}
    try:
        cleaned = _clean_lines(notes)
    except ReportFootnotesError as error:
        raise ReportFootnotesError(f"Saved report footnotes could not be read: {error}") from None
    return {"notes": cleaned}


def load_notes(store):
    """Footnote lines for the company: the saved list, or the default note when nothing is saved.

    Returns an empty list when the owner saved no footnotes. Raises ReportFootnotesError when the
    saved data is damaged.
    """
    try:
        raw = load_state(store).get(GROUP, _empty_group())
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ReportFootnotesError(f"Saved report footnotes could not be read: {error}") from None
    notes = _validated(raw)["notes"]
    if notes is None:
        return list(DEFAULT_NOTES)
    return list(notes)


def save_notes(store, lines):
    """Save the owner's footnote lines (a list of text lines; an empty list means no footnotes).

    Returns the saved list. Raises ReportFootnotesError on bad input and saves nothing.
    """
    cleaned = _clean_lines(lines)

    def mutate(group):
        current = _validated(group)
        current["notes"] = cleaned
        return current, list(cleaned)

    return update_group(store, GROUP, _empty_group, mutate)


def reset_notes(store):
    """Remove the owner's choice so the default note applies again. Returns the default lines."""
    def mutate(_group):
        return _empty_group(), list(DEFAULT_NOTES)

    update_group(store, GROUP, _empty_group, mutate)
    return list(DEFAULT_NOTES)


def notes_for_store(store):
    """Saved notes (or the default note), or () when the saved data is damaged."""
    try:
        return load_notes(store)
    except ReportFootnotesError:
        return ()


def footnote_rows(notes):
    """Rows for text/table exports: one single-cell row per footnote."""
    return [["Footnote: " + str(note)] for note in (notes or ())]


def append_csv_footnotes(text, notes):
    """Return CSV text with a blank row and one footnote row per note added at the end."""
    notes = [str(note) for note in (notes or ()) if str(note).strip()]
    if not notes:
        return text
    base = text if (not text or text.endswith("\n")) else text + "\n"
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(footnote_rows(notes))
    return base + "\n" + buffer.getvalue()

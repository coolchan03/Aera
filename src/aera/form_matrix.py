"""Verified form and revision matrix for Aera payroll and tax forms.

Only rows backed by the form revisions already read and tested in this repository have a
source URL and checked date. Every other form is listed as not built with no guessed revision,
box map, threshold or rate. The matrix is data only; it does not fill or file a form.
"""
import csv
import io
from dataclasses import asdict, dataclass

from aera import irs_forms

CHECKED = "2026-12-20"
COLUMNS = ("form", "revision", "jurisdiction", "status", "official_fill", "draft_worksheet",
           "source_url", "checked_on", "copy_a", "efile", "limitations")


@dataclass(frozen=True)
class FormMatrixRow:
    form: str
    revision: str
    jurisdiction: str
    status: str
    official_fill: bool
    draft_worksheet: bool
    source_url: str
    checked_on: str
    copy_a: str
    efile: str
    limitations: str


_SOURCE_941 = irs_forms.form_url("941")
_SOURCE_940 = irs_forms.form_url("940")
_SOURCE_W2 = "https://www.irs.gov/pub/irs-prior/fw2--2026.pdf; https://www.irs.gov/pub/irs-pdf/fw2.pdf"
_SOURCE_W3 = "https://www.irs.gov/pub/irs-prior/fw3--2026.pdf; https://www.irs.gov/pub/irs-pdf/fw3.pdf"
_SOURCE_NEC = irs_forms.form_url("1099nec")
_SOURCE_MISC = irs_forms.form_url("1099msc")
_SOURCE_W9 = irs_forms.form_url("w9")
_SOURCE_W4 = irs_forms.form_url("w4")
_SOURCE_1096 = irs_forms.form_url("1096")
_SOURCE_944 = irs_forms.form_url("944")
_SOURCE_W2C = irs_forms.form_url("w2c")

_ROWS = (
    FormMatrixRow(
        "W-2", "2026, 2027", "Federal and state boxes on the form", "supported_partial", True,
        True, _SOURCE_W2, CHECKED, "left blank", "not built",
        "Boxes 1-6 and 15-17 only; boxes 7, 8, 10-14 and 18-20 are not tracked and stay blank. "
        "Signatures and dates stay blank. Only the top copy of each page is filled."),
    FormMatrixRow(
        "W-3", "2026, 2027", "Federal transmittal", "supported_partial", True, True,
        _SOURCE_W3, CHECKED, "left blank", "not built",
        "Totals only for the W-2 boxes Aera tracks; other W-3 boxes stay blank."),
    FormMatrixRow(
        "W-4", "2027", "Federal employee certificate", "supported_partial", True, False,
        _SOURCE_W4, CHECKED, "not applicable", "not built",
        "Typed Step 1, Step 2 checkbox, Step 3 credits, Step 4a-4c and exempt flag only; values "
        "are not saved, no state W-4 and no employer-only boxes or signatures; typed values stay "
        "outside the company file."),
    FormMatrixRow(
        "W-9", "Rev. March 2024", "Federal payer request", "supported_partial", True, False,
        _SOURCE_W9, CHECKED, "not applicable", "not built",
        "Typed fields only; signature and date stay blank; values are not saved."),
    FormMatrixRow(
        "1099-NEC", "Rev. December 2026", "Federal and state boxes on the form",
        "supported_partial", True, True, _SOURCE_NEC, CHECKED, "left blank", "not built",
        "Box 1a from saved eligible-vendor payments; boxes 1b-4 stay blank; corrected and void "
        "checkboxes are supported only as typed flags; signatures and dates stay blank."),
    FormMatrixRow(
        "1099-MISC", "Rev. December 2026", "Federal and state boxes on the form",
        "supported_partial", True, True, _SOURCE_MISC, CHECKED, "left blank", "not built",
        "Only user-typed box amounts; no payment classification into boxes; corrected and void "
        "checkboxes are supported only as typed flags; signatures and dates stay blank."),
    FormMatrixRow(
        "1096", "2026", "Federal transmittal", "supported_partial", True, False,
        _SOURCE_1096, CHECKED, "not applicable", "not built",
        "Typed filer details, boxes 1-5, one box 6 form type and title only; totals are not "
        "calculated from saved 1099 forms; signatures and dates stay blank."),
    FormMatrixRow(
        "940", "2026", "Federal employer unemployment", "supported_partial", True, False,
        _SOURCE_940, CHECKED, "not applicable", "not built",
        "Year 2026 only; state contributions and credit reduction amounts are typed inputs; "
        "untracked lines stay blank; signatures and dates stay blank."),
    FormMatrixRow(
        "941", "2026 (Rev. March 2026)", "Federal employer quarterly", "supported_partial",
        True, False, _SOURCE_941, CHECKED, "not applicable", "not built",
        "One quarter of 2026 only; untracked lines stay blank; signatures and dates stay blank; "
        "Form 941-V is not filled."),
    FormMatrixRow(
        "944", "2026", "Federal employer annual", "supported_partial", True, False,
        _SOURCE_944, CHECKED, "not applicable", "not built",
        "2026 saved pay runs for lines 1-2 and 4a-4e; monthly liability from pay dates; typed "
        "deposits and bank details; adjustments, credits, designee sections, signatures and dates "
        "stay blank; payment voucher is not filled."),
    FormMatrixRow(
        "W-2c", "Rev. 1-2026", "Federal correction", "supported_partial", True, False,
        _SOURCE_W2C, CHECKED, "left blank", "not built",
        "Typed header and boxes 1-8, 10-11 previous/correct values on copies 1, B, C, 2 and D; "
        "Copy A is not filled, boxes 9 and 12-20 stay blank, typed values are not saved and "
        "signatures and dates stay blank."),
    FormMatrixRow(
        "1099 correction", "not verified", "Federal correction", "not_built", False, False, "",
        "", "not applicable", "not built",
        "No separate correction form. Only the corrected or void checkbox on the supported "
        "1099-NEC/MISC revision can be checked from a typed flag."),
)


def matrix():
    """All matrix rows as immutable FormMatrixRow values in a stable order."""
    return _ROWS


def get(form):
    """One row by form name (case-insensitive), or None."""
    key = form.strip().lower() if isinstance(form, str) else ""
    for row in _ROWS:
        if row.form.lower() == key:
            return row
    return None


def supported_rows():
    return tuple(row for row in _ROWS if row.official_fill or row.draft_worksheet)


def unsupported_rows():
    return tuple(row for row in _ROWS if row.status == "not_built")


def summary():
    return {"total": len(_ROWS), "supported_partial": len(supported_rows()),
            "not_built": len(unsupported_rows())}


def matrix_rows():
    """JSON-safe dictionaries for reports or tests."""
    return [asdict(row) for row in _ROWS]


def matrix_csv():
    """Deterministic CSV with one header row and one row per form."""
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(COLUMNS), lineterminator="\n")
    writer.writeheader()
    for row in matrix_rows():
        writer.writerow({key: row[key] for key in COLUMNS})
    return output.getvalue()

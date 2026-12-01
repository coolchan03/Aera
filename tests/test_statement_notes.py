"""Reusable plain-text statement disclosures stay outside the ledger and URLs."""

from copy import deepcopy
from html.parser import HTMLParser
from io import BytesIO

from pypdf import PdfReader
import pytest
from sqlalchemy import select

from app.models.transactions import Transaction, TransactionLine

from tests.test_cash_basis_reports import (  # noqa: F401
    pdf_sections_fixture,
    scene_fixture,
)

PACK = "/api/reports/financial-statements"
DATES = {"start_date": "2026-03-01", "end_date": "2026-04-30"}
NOTES = "1. Accounting policy\nPrepared on the cash basis.\n\n2. Debt\nLender's terms & obligations."


def _save(client, notes=NOTES, **extra):
    response = client.post(
        "/api/saved-reports",
        json={
            "name": "Annual disclosures",
            "report_type": "financial_statements",
            "parameters": {**DATES, "basis": "cash", "notes": notes, **extra},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_notes_save_and_update_through_existing_templates(client):
    saved = _save(client)
    path = f"/api/saved-reports/{saved['id']}"
    assert client.get(path).json()["parameters"]["notes"] == NOTES
    params = {**saved["parameters"], "notes": "Revised policy", "basis": "accrual"}
    response = client.put(path, json={"parameters": params})
    assert response.status_code == 200, response.text
    assert client.get(path).json()["parameters"] == params
    listed = client.get("/api/saved-reports?report_type=financial_statements").json()
    assert [row["id"] for row in listed] == [saved["id"]]


def test_saving_rendering_and_deleting_notes_never_changes_ledger(
    client, db_session, scene
):
    def ledger():
        return {
            model.__tablename__: db_session.execute(
                select(model.__table__).order_by(model.id)
            ).all()
            for model in (Transaction, TransactionLine)
        }

    before = ledger()
    assert before["transactions"] and before["transaction_lines"]
    saved = _save(client)
    path = f"/api/saved-reports/{saved['id']}"
    assert (
        client.put(path, json={"parameters": {"notes": "Revised"}}).status_code == 200
    )
    result = client.get(PACK + "/print", params={**DATES, "template_id": saved["id"]})
    assert result.status_code == 200, result.text
    assert "Revised" in result.text
    assert client.delete(path).status_code == 200
    assert ledger() == before


@pytest.mark.parametrize("basis", ["cash", "accrual"])
@pytest.mark.parametrize("company_type", ["business", "nonprofit"])
def test_notes_preserve_original_statement_sections(
    client, scene, pdf_sections, basis, company_type
):
    assert (
        client.put("/api/settings", json={"company_type": company_type}).status_code
        == 200
    )
    saved = _save(client)
    response = client.get(PACK + "/pdf", params={**DATES, "basis": basis})
    assert response.status_code == 200, response.text
    original = deepcopy(pdf_sections)
    pdf_sections.clear()
    response = client.get(
        PACK + "/pdf", params={**DATES, "basis": basis, "template_id": saved["id"]}
    )
    assert response.status_code == 200, response.text
    assert pdf_sections[:-1] == original
    note = pdf_sections[-1]
    assert note["title"] == "Notes to the Financial Statements"
    assert note["disclosure"] == NOTES
    assert (
        "cash basis" in note["period"]
        if basis == "cash"
        else "accrual basis" in note["period"]
    )


def test_print_escapes_notes_and_preserves_paragraphs(client, seed_accounts):
    hostile = "1. Policy\n<script>alert('x')</script>\n<img src='https://invalid.test/leak'> & debt"
    saved = _save(client, hostile)
    response = client.get(PACK + "/print", params={**DATES, "template_id": saved["id"]})
    assert response.status_code == 200, response.text
    assert "Notes to the Financial Statements" in response.text
    assert "&lt;script&gt;" in response.text
    assert "&lt;img " in response.text
    assert "<script>alert" not in response.text
    assert "<img src='https://invalid.test" not in response.text
    assert "white-space:pre-wrap" in response.text

    # The existing PDF renderer wraps long words in spans. Compare the
    # decoded text, and forbid executable/image tags in the disclosure.
    class DisclosureText(HTMLParser):
        def __init__(self):
            super().__init__()
            self.depth, self.text, self.tags = 0, [], []

        def handle_starttag(self, tag, attrs):
            if self.depth or (
                tag == "div" and ("class", "statement-disclosure") in attrs
            ):
                self.depth += 1
                self.tags.append(tag)

        def handle_endtag(self, tag):
            if self.depth:
                self.depth -= 1

        def handle_data(self, data):
            if self.depth:
                self.text.append(data)

    parsed = DisclosureText()
    parsed.feed(response.text)
    assert "".join(parsed.text) == hostile
    assert set(parsed.tags) <= {"div", "span"}


def test_actual_pdf_contains_separate_notes_page(client, seed_accounts):
    saved = _save(client)
    response = client.get(PACK + "/pdf", params={**DATES, "template_id": saved["id"]})
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"%PDF-")
    pages = PdfReader(BytesIO(response.content)).pages
    assert len(pages) == 4
    text = pages[-1].extract_text()
    assert "Notes to the Financial Statements" in text
    assert "Accounting policy" in text and "Lender's terms" in text
    assert "Trial Balance" in pages[-2].extract_text()


@pytest.mark.parametrize("notes", ["", " \n \t"])
def test_blank_notes_do_not_add_an_empty_page(client, notes, pdf_sections):
    saved = _save(client, notes)
    response = client.get(PACK + "/pdf", params={**DATES, "template_id": saved["id"]})
    assert response.status_code == 200
    assert len(pdf_sections) == 3


@pytest.mark.parametrize(
    "invalid", [None, 42, ["A note"], {"html": "unsafe"}, "x" * 8001]
)
def test_invalid_notes_refused_before_template_update(client, invalid):
    saved = _save(client)
    path = f"/api/saved-reports/{saved['id']}"
    response = client.put(path, json={"parameters": {"notes": invalid}})
    assert response.status_code == 400, response.text
    assert "notes" in response.json()["detail"]
    assert client.get(path).json()["parameters"] == saved["parameters"]
    response = client.post(
        "/api/saved-reports",
        json={
            "name": "Invalid",
            "report_type": "financial_statements",
            "parameters": {"notes": invalid},
        },
    )
    assert response.status_code == 400
    assert "notes" in response.json()["detail"]


def test_note_boundary_accepts_unicode_within_existing_parameter_limit(client):
    saved = _save(client, "界" * 8000)
    assert len(saved["parameters"]["notes"]) == 8000


@pytest.mark.parametrize("output", ["pdf", "print"])
def test_missing_or_wrong_report_template_is_refused(client, output):
    response = client.get(PACK + "/" + output, params={**DATES, "template_id": 999999})
    assert response.status_code == 404
    saved = client.post(
        "/api/saved-reports",
        json={"name": "A P&L", "report_type": "profit_loss", "parameters": {}},
    ).json()
    response = client.get(
        PACK + "/" + output, params={**DATES, "template_id": saved["id"]}
    )
    assert response.status_code == 400
    assert "financial statements" in response.json()["detail"].lower()

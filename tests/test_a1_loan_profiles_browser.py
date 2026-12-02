"""Chromium drives the native loan page, CSS and API transport against real routes.

The small document shell avoids loading unrelated application pages. With the
normal SlowBooks client fixture these requests use the authenticated app; the
standalone recovery harness uses the same routes on disposable migrated books.
"""
import csv
import io
import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError, sync_playwright  # noqa: E402
import app  # noqa: E402
from tests.test_a1_loan_plan_profiles import (  # noqa: E402,F401
    loan_accounts, linked, create, post, path, PROFILES,
)

ROOT = Path(app.__file__).resolve().parent.parent
ORIGIN = "http://127.0.0.1:8765"
SHELL = """<!doctype html><html><head><meta charset="UTF-8">
<link rel="stylesheet" href="/static/css/style.css"></head><body><main id="page-content" style="padding:16px"></main>
<script src="/static/js/utils.js"></script><script src="/static/js/api.js"></script>
<script>const App={_navSeq:1,locked:false,isLocked(){return this.locked},_overtaken(n){return n!==this._navSeq},
 hideWriteControls(root){if(this.locked)root.querySelectorAll('button[data-write]').forEach(b=>b.hidden=true)},
 lockForms(root){if(this.locked)root.querySelectorAll('form input,form select,form textarea').forEach(f=>f.disabled=true)}};</script>
<script src="/static/js/loan_planning.js"></script><script>
window.loadLoanPage=async function(){const html=await LoanPlanningPage.open();document.getElementById('page-content').innerHTML=html;App.hideWriteControls(document.getElementById('page-content'));App.lockForms(document.getElementById('page-content'))};
loadLoanPage().catch(e=>console.error(e));</script></body></html>"""


@pytest.fixture(scope="module")
def loan_browser():
    with sync_playwright() as playwright:
        executable = os.environ.get("AERA_CHROMIUM") or shutil.which("chromium") or shutil.which("google-chrome")
        options = {"executable_path": executable} if executable else {}
        try:
            browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"], **options)
        except Exception as exc:
            pytest.skip(f"Chromium is unavailable: {exc}")
        yield browser
        browser.close()


@pytest.fixture
def loan_page(loan_browser, client):
    context = loan_browser.new_context(viewport={"width": 1360, "height": 900}, accept_downloads=True)
    page = context.new_page()
    requests, errors = [], []
    page.on("pageerror", lambda err: errors.append(str(err)))

    def route(r):
        u = urlsplit(r.request.url)
        if u.path == "/":
            r.fulfill(status=200, content_type="text/html", body=SHELL)
        elif u.path in ("/static/css/style.css", "/static/js/utils.js", "/static/js/api.js", "/static/js/loan_planning.js"):
            content_type = "text/css" if u.path.endswith("css") else "application/javascript"
            r.fulfill(status=200, content_type=content_type, body=(ROOT / "app" / u.path.lstrip("/")).read_bytes())
        elif u.path.startswith("/api/loan-planning"):
            target = u.path + ("?" + u.query if u.query else "")
            requests.append((r.request.method, target))
            response = client.request(r.request.method, target, content=r.request.post_data, headers={"Content-Type": "application/json"})
            r.fulfill(status=response.status_code, content_type="application/json", body=response.content)
        else:
            r.fulfill(status=404, body="Not in this synthetic page harness")

    page.route("**/*", route)
    try:
        page.goto(ORIGIN + "/")
    except PlaywrightError as exc:
        context.close()
        if "ERR_BLOCKED_BY_ADMINISTRATOR" in str(exc):
            pytest.skip("Browser navigation blocked by the runner administrator policy")
        raise
    page.wait_for_selector("#loan-plan-form")
    yield page, requests
    assert errors == [], errors
    context.close()


def fill_draft(page, account_id):
    page.fill("#lp-profile_name", "=Equipment <Loan>")
    page.fill("#lp-lender", "Example & lender")
    page.fill("#lp-original_principal", "2000.00")
    page.fill("#lp-commencement_date", "2023-01-01")
    page.select_option("#lp-principal-account", str(account_id))
    page.locator('[name="dedicated_account_confirmed"]').check()
    page.fill("#lp-balance_date", "2024-01-31")
    page.fill("#lp-beginning_balance", "1200.00")
    page.fill("#lp-apr_percent", "12")
    page.fill("#lp-installments", "3")
    page.fill("#lp-regular_payment", "400.00")
    page.locator('[name="payoff_at_maturity"]').check()


def wait_status(page, substring):
    page.wait_for_function("s => document.getElementById('lp-profile-status').textContent.includes(s)", arg=substring)


def load_profile(page, profile_id):
    page.select_option("#lp-profile-select", str(profile_id))
    page.get_by_role("button", name="Load selected loan").click()
    wait_status(page, "saved revision")


def test_browser_save_revise_replay_export_and_archive(loan_page, loan_accounts, client):
    page, requests = loan_page
    # Accounts created by the fixture after the page was first drawn appear
    # on its explicit refresh, using the real account selector endpoint.
    page.get_by_role("button", name="Refresh loans and accounts").click()
    page.wait_for_function("id => [...document.querySelector('#lp-principal-account').options].some(o=>o.value===id)", arg=str(loan_accounts[1]))
    fill_draft(page, loan_accounts[1])
    page.get_by_role("button", name="Preview schedule").click()
    page.wait_for_selector("#lp-results table")
    assert "1224.32" in page.locator("#lp-results").inner_text()
    page.get_by_role("button", name="Save new loan", exact=True).click()
    wait_status(page, "Saved =Equipment <Loan>, revision 1")
    p = client.get(PROFILES).json()["items"][0]
    assert p["revision"] == 1 and p["name"] == "=Equipment <Loan>"
    assert page.locator("#lp-history loan").count() == 0  # text was not HTML
    page.fill("#lp-regular_payment", "500.00")
    page.fill("#lp-revision-reason", "Revised monthly payment")
    assert page.locator("#lp-save-check").is_disabled()
    page.get_by_role("button", name="Save new revision").click()
    wait_status(page, "revision 2")
    page.locator("#lp-history tbody tr").filter(has_text="Initial saved forecast").get_by_role("button", name="View revision").click()
    page.wait_for_selector("#lp-results table")
    assert "revision 1" in page.locator("#lp-results h3").inner_text()
    assert "1224.32" in page.locator("#lp-results").inner_text()
    with page.expect_download() as downloaded:
        page.get_by_role("button", name="Export CSV").click()
    rows = list(csv.reader(io.StringIO(downloaded.value.path().read_text(encoding="utf-8-sig"))))
    assert ["Loan profile", "'=Equipment <Loan>"] in rows
    assert ["Revision", "1"] in rows
    assert ["Matches saved forecast fingerprint", "Yes"] in rows
    assert any("24.32" in row for row in rows)
    page.reload()
    page.wait_for_selector("#loan-plan-form")
    load_profile(page, p["id"])
    assert page.input_value("#lp-regular_payment") == "500.00"
    page.fill("#lp-revision-reason", "Loan completed")
    page.get_by_role("button", name="Archive saved loan").click()
    wait_status(page, "Archived =Equipment <Loan>")
    assert page.get_by_role("button", name="Reactivate as new revision").is_visible()
    assert client.get(PROFILES).json()["items"] == []
    archived = client.get(path(p)).json()
    assert archived["revision"] == 3 and not archived["active"]
    page.fill("#lp-revision-reason", "Continue planning")
    page.get_by_role("button", name="Reactivate as new revision").click()
    wait_status(page, "revision 4")
    assert client.get(path(p)).json()["active"]
    assert sum(method == "POST" and url == PROFILES for method, url in requests) == 1


def test_browser_statement_evidence_and_live_drift(loan_page, loan_accounts, client, db_session):
    page, _ = loan_page
    p = linked(client, loan_accounts)
    post(db_session, *loan_accounts, "2024-01-01", "1200")
    page.get_by_role("button", name="Refresh loans and accounts").click()
    page.wait_for_function("id => [...document.querySelector('#lp-profile-select').options].some(o=>o.value===id)", arg=str(p["id"]))
    load_profile(page, p["id"])
    page.fill("#lp-statement_date", "2024-01-31")
    page.fill("#lp-lender_principal", "1200.00")
    page.fill("#lp-statement_reference", "January statement <reviewed>")
    page.get_by_role("button", name="Compare and save check").click()
    page.wait_for_function("() => document.getElementById('lp-check-result').textContent.includes('Balances match')")
    assert "Historical observation retained" in page.locator("#lp-check-result").inner_text()
    post(db_session, *loan_accounts, "2024-01-25", "20", increase=False)
    page.locator("#lp-check-history tbody").get_by_role("button", name="Review").click()
    page.wait_for_function("() => document.getElementById('lp-check-result').textContent.includes('changed since this check')")
    text = page.locator("#lp-check-result").inner_text()
    assert "Original observation" in text and "Current GL reading" in text and "1180.00" in text and "-20.00" in text
    assert "January statement <reviewed>" in text
    page.select_option("#lp-principal-account", "")
    assert not page.locator('[name="dedicated_account_confirmed"]').is_checked()
    assert page.locator("#lp-save-check").is_disabled()


def test_browser_read_only_can_regenerate_but_cannot_save(loan_page, client):
    page, requests = loan_page
    p = create(client)
    page.evaluate("async () => {App.locked=true; App._navSeq++; await loadLoanPage()}")
    load_profile(page, p["id"])
    assert page.locator("#lp-save-profile").is_disabled() or not page.locator("#lp-save-profile").is_visible()
    page.get_by_role("button", name="Regenerate saved schedule").click()
    page.wait_for_selector("#lp-results table")
    assert "revision 1" in page.locator("#lp-results h3").inner_text()
    before = len(requests)
    page.evaluate("async () => {await LoanPlanningPage.saveProfile();await LoanPlanningPage.archiveProfile();}")
    assert len(requests) == before
    assert all(method == "GET" for method, _ in requests)

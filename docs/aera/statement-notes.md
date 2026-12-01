# Financial statement notes and reusable templates

Based on SlowBooks v2.32.0, commit `9b7ae33a87ba53f60f84426cc2724f3b99b56637`.

The existing Financial Statements Pack now includes an optional plain-text Notes to the Financial Statements section after the financial statements. It keeps the existing business/nonprofit statements, selected cash/accrual basis, PDF renderer, print routes, and desktop download handler.

Open the pack, choose dates and accounting basis, enter notes, and use **Save as template**. An existing template also offers **Save changes**. Reopen it from Saved Reports. Print and Save PDF operate on the saved notes and current ledger data. Editing notes or waiting for a save disables those export actions until the current notes are saved. Changing dates or basis keeps the current notes draft in memory. Opening the editor no longer creates a PDF before the user has reviewed it. Choosing Company default removes a previously saved basis override; an addressed custom range takes precedence over the template's saved preset. Responses that arrive after navigation, dialog closure or a newer template request do not reopen an obsolete editor.

Successful saves refresh the Report Center's saved-template list in place, including a save that finishes just after the dialog closes. Updated dates appear there immediately. A delayed list request cannot override a newer navigation or list refresh. The statement pack also guards its asynchronous All dates lookup and render. The existing role-control mechanism makes the notes editor noneditable for read-only users while leaving Print and Save PDF available for saved notes.

## Integration

- `SavedReport.report_type = financial_statements`; existing JSON parameters contain `notes`, `basis`, `period`, `start_date`, and `end_date`.
- Existing `POST /api/saved-reports` and `PUT /api/saved-reports/{id}` save templates. No migration or new database table.
- Existing `GET /api/reports/financial-statements/pdf` and `/print` accept an optional positive `template_id`. The ID resolves inside the selected company's existing database/session. A missing template returns404; another report type returns400.
- Financial figures use the existing report functions. Template notes do not post or alter financial data. Export date/basis parameters select the figures; the ID selects the disclosure text.
- Notes are plain text, limited to8,000 characters by the API and the existing64KB parameter-store bound. Jinja autoescaping prevents markup execution or remote image requests. The existing PDF long-word wrapping is retained, and line breaks remain visible.
- URLs and inline handlers contain only IDs, dates and basis. Note text is sent in the authenticated JSON template-save request and loaded from the company file for rendering.

## Verification and boundaries

The focused regression suite exercises template create/update/reopen, invalid text and size, missing/wrong-type IDs, unchanged business/nonprofit statement sections on both bases, escaped hostile text, paragraph preservation, a real four-page PDF, and the actual frontend module's save/export handlers in Node. Review regressions cover delayed requests, export during save, default-basis restoration, custom address ranges, allowed prefill fields, leading newlines and Unicode character limits. Ten further scenarios use the existing DOM test harness with the real report center, period modal, basis setter, close handler and role controls; they cover immediate list visibility, concurrent saves/navigation, delayed All dates, updated date labels and read-only exports. Independent company files with overlapping template IDs must keep disclosures separate. Saving, rendering and deleting notes must leave every transaction and line unchanged. Existing report, print, saved-template and basis regression tests are included. See the retained `notes-*` evidence for exact invocations and results; Node probes do not substitute for a real browser.

Notes may contain user-written policies and references, but the application does not verify their statements or calculate their figures. This patch does not implement rich text, tables, automatically linked balances, custom covers/layouts, a disclosure taxonomy, company-wide draft autosave, or immutable issued-package archives. Draft edits persist only while the pack remains open; save them explicitly before leaving. Saved templates use the existing shared-report permissions and update semantics; concurrent template editing needs the broader version/conflict feature. A template regenerates current figures and is not an archived issued financial statement.

Browser visual inspection and Windows print/save behavior remain separate acceptance gates. No full Aera desktop rebrand or release is claimed by this patch.

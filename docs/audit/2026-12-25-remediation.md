# Aera audit remediation pass — 2026-12-25

Source audit: `Aera_Comprehensive_Audit_2026-12-24.md` (inspected head `b3e41837`). Version after this pass:
`1.0.0-pre6` (desktop/web/browser) and Android `0.3.0` (`versionCode` 3).

This pass changes the Windows desktop UI, the web/browser editions and the Android shell. It does not claim
that the project is a complete professional accounting release. The items below are the changes made and the
items still open.

## Fixed or improved in this pass

| Audit item | Status | What changed |
|---|---|---|
| AERA-001, AERA-011 (P0) browser file deletion | Fixed | `src/aera/browser.py`: `_target()` never deletes or overwrites existing `.aera` files; a collision gets a numbered name. `upload()` validates a temporary `.incoming-*` file first, then moves it into place; a refused upload leaves the open company, its bytes, its session and its unsaved state unchanged. Tests cover open-file retention, invalid-upload rollback, filename collisions, dirty tracking and temp cleanup. |
| AERA-012 (P0) browser manual-download risk | Fixed (mitigated) | `browser/boot.js`: custom Download / Discard / Cancel dialog before switching or closing with unsaved changes; `beforeunload` warning; autosave recovery copy in IndexedDB with a Resume button; File System Access API (`showSaveFilePicker`) save plus explicit download copy; visible saved/unsaved state chip. `browser/worker.js` converts the `snapshot` bytes for autosave; `Browser.snapshot()` leaves the unsaved flag alone. `docs/BROWSER.md` states that browser storage is a recovery aid, not a backup. |
| AERA-002 (P0) browser XML writer subset | Improved | `src/aera/xml_engine.py`: explicit supported subset and fail-closed checks. Refuses business subledgers, account/split lots, split slots, unknown book/transaction/split features, non-USD commodity declarations, and non-USD prices instead of silently ignoring them. Tests inject unsupported XML and assert refusal. `docs/BROWSER.md` documents the subset. |
| AERA-009 (P2) asset/loan text summaries | Fixed | `src/aera/ui/assets_page.py`: sortable `QTableWidget` grids with numeric sorting, search boxes, selection-linked actions, summary/empty-state text, and rarely used tools grouped in a "More tools" menu. Tests cover tables, search filtering and selected-row delete. |
| AERA-010 (P2) narrow settings screen | Improved | `src/aera/ui/settings_page.py`: settings grouped into Appearance, Files and folders, Company/security/access, and About/diagnostics, with a filter field, clear machine-local vs company-file labels, a live encryption-state label, and the Aera version. Existing settings behaviour and model stay unchanged. |
| AERA-013 (P0) security-state indicator | Improved | Desktop Company page, web header/Company page, and browser header/login now show whether the open file is encrypted or plaintext on disk. Web `/api/company` and `/api/login` return `encrypted`; browser `_opened()` returns it too. Web `/api/company` also reports the Aera version. Full encryption coverage, staging/backup review and outside security review remain open. |
| AERA-003 / AERA-005 (P1) misleading inventory figures | Improved (UI only) | Inventory is still nonposting. The desktop page now has a conspicuous danger-styled "Nonposting estimate" banner and results notice; the web screen hint and result message say the figures are not in the ledger. A posting inventory service is still not built. |
| AERA-018 (P1) Android accessibility and lifecycle | Improved | Android `FullAppActivity.kt`: WebView text zoom follows the device font scale (50–300%); WebView state and server URL survive activity recreation; `onPause`/`onResume`/`onDestroy` handled; renderer crash returns to the address screen with a message; file/content access and mixed content disabled; offline queue guidance added to the address screen. |
| AERA-019 (P1) platform test evidence | Partial | `.github/workflows/pages.yml` now runs the browser safety, XML engine, web design, page script, web security and offline page tests before building the Pages site. Windows installer and Android APK build workflows were not changed and were not run in this session. |

## Status after the second pass (2026-12-25, version 1.0.0-pre7 / Android 0.4.0)

This list replaces the first-pass "Still open from the audit" list. See the second-pass section below for detail.

- **AERA-003:** desktop inventory posting added (receipts, issues, adjustments, item costing, ledger reconciliation).
  Not in web/Android; no invoice/COGS link; no void/reversal flow.
- **AERA-004:** desktop itemized invoice and bill editors added with line grid, tax, discount, terms, drafts,
  approval, void and preview/print. An item reference is printed only; it does not post inventory or COGS.
  Web/Android editors are not built.
- **AERA-006:** work from the first pass is kept. **Update 2026-12-29:** cash-basis/tax-basis fixture coverage
  and report-to-split drill-down acceptance were added (`tests/test_report_to_splits.py`,
  `tests/test_cash_basis.py`, `tests/test_cash_basis_expense.py`, `tests/test_tax_basis_presentation.py`);
  entry and tag drill detail now show source split IDs. Cash-basis and tax-basis helpers are still separate
  derivation modules, not a Reports screen selector.
- **AERA-007:** SimpleFIN claim flow, redirects, retries, error redaction, per-company credential store, desktop
  and web link/status/revoke/sync hooks, and role checks added; local fixture and role tests pass. **Live
  provider acceptance was not run (no token).** The credential file is plaintext with `0600` permissions.
- **AERA-008:** Windows packaging wiring, licence files, statement-page viewer and Bank review button added.
  Tests are static/local only; **the Windows build was not run and Tesseract is not installed here.**
  Per-line editing of a bank date or amount in the viewer is not built.
- **AERA-013/014:** role matrix expanded and checked in web routes and services. The independent AI review found
  one High issue (payroll GET routes readable by a viewer) and Medium issues; the High and the Medium permission,
  credential-scope and approver-binding findings are fixed or mitigated. **Residual risks remain:** browser
  edition has no user accounts; some pure domain helpers rely on service/route permission checks; staging/backup
  encryption coverage is unchanged; no outside human or firm review has happened. See
  [../security/2026-12-25-independent-review.md](../security/2026-12-25-independent-review.md).
- **AERA-015/016/017:** desktop loan review UI, lease/tax/property screens, and Texas C-3 and Mississippi UI
  quarterly worksheets added. HSA edge cases, direct-deposit bank acceptance, and state e-file remain open.
  The Mississippi instructions PDF was offline during the work; some line labels rely on indexed instruction text
  (recorded in `src/aera/state_returns.py` and its tests).
- **AERA-019/020:** unchanged. No signed Windows/Android artifacts from this revision, no Windows/Android build
  or real-device walkthrough here, no SBOM/release manifest, and no machine-readable feature registry.
  `versionCode` is 4, `versionName` 0.4.0.

## Verification run in this session

- `PYTHONPATH=src python -m pytest -q` over: `tests/test_browser.py`, `tests/test_xml_engine.py`, `tests/test_web.py`,
  `tests/test_web_design.py`, `tests/test_web_page_script.py`, `tests/test_web_security.py`,
  `tests/test_web_offline_page.py`, `tests/test_web_screens.py`, `tests/test_web_conflicts.py`,
  `tests/ui/test_assets_page.py`, `tests/ui/test_settings_page.py`, `tests/ui/test_ported_screens.py`,
  `tests/ui/test_shell.py`, `tests/ui/test_asset_tools.py`, `tests/test_ui_theme.py`
  (Qt offscreen; Linux VM with PySide6 6.12.1): **145 passed, 2 skipped, 50 subtests passed**.
  The two skips are the native GnuCash XML-round-trip tests (`AERA_RUN_NATIVE` not set). They are not claimed as passing.
- `python scripts/build_pages.py .runtime/site-check`: completed; produced `index.html`, `boot.js`, `worker.js`,
  `app.zip` and `.nojekyll`.
- `node --check browser/boot.js` and `node --check browser/worker.js`: passed.
- Real Chromium run of the built site through the cloud browser (Pyodide 0.28.3): the start panel reached Ready;
  the example company opened; the header showed `Plaintext file` and the file buttons; the IndexedDB recovery copy
  was written (122,880 bytes, unsaved true); `Open another file` showed the custom Unsaved changes dialog; Cancel kept
  the company open; Discard then Back returned to the open company; in a fresh tab the Resume button restored the
  company from the recovery copy; `Download a copy` cleared the unsaved state and updated the header status. Three
  boot defects found by this run were fixed: the start panel must be appended before wiring its buttons; the worker
  must convert `snapshot` bytes; and `openStart` must re-append the panel before reading its fields.
- Not run in this session: native GnuCash tests, Windows PyInstaller/installer build, Android Gradle/APK build and
  emulator smoke, real Windows/Android device visual checks.

## Second pass (2026-12-25, version 1.0.0-pre7 / Android 0.4.0)

Review record: [../security/2026-12-25-independent-review.md](../security/2026-12-25-independent-review.md).
The reviewer was the `freebuff-auditor` AI agent in the same workspace, not an outside human or firm.

### Added or changed

| Area | Main files | What changed | Limits |
|---|---|---|---|
| Inventory posting | `src/aera/inventory_posting.py`, `src/aera/ui/inventory_page.py`, `src/aera/ui/services.py` | Receipts, issues and adjustments posted through the ledger, item costing, and a ledger reconciliation view on the Inventory page. | Desktop only; not in web/Android; no void/reversal; no invoice or COGS link. |
| Itemized documents | `src/aera/itemized_documents.py`, `src/aera/ui/document_editor.py`, `src/aera/ar_ap.py`, `src/aera/arap_posting.py`, `src/aera/ui/receivables_pages.py` | Line grid, tax, discount, terms, drafts, approval, edit, void, and print preview; posted through the single ledger. `Item ref. (no inventory post)` is a printed label. | Desktop only; item reference does not post inventory or COGS; no web/Android editor. |
| SimpleFIN | `src/aera/simplefin.py`, `src/aera/bank_review.py`, `src/aera/feeds.py`, `src/aera/simplefin_store.py`, `src/aera/web.py`, `src/aera/ui/banking.py`, `src/aera/ui/services.py`, `docs/SIMPLEFIN.md` | Setup-token claim, redirects, retries, error redaction, per-company `0600` credential store, desktop Link SimpleFIN and saved-credential sync, web status/connect/revoke/sync, `reconcile` vs `records` rules. | Live provider acceptance **not run** (no token); credential file is plaintext with `0600` and no Windows ACL check; no desktop remove-credential button. |
| OCR | `src/aera/ocr.py`, `src/aera/ui/attachments_page.py`, `src/aera/ui/statement_viewer.py`, `src/aera/ui/banking.py`, `src/aera/package_bundle.py`, `packaging/aera-windows.spec`, `packaging/requirements-ocr.txt`, `packaging/stage-tesseract.ps1`, `scripts/build-windows.ps1`, `.github/workflows/windows-*.yml`, `scripts/collect_licenses.py`, `packaging/licenses/*`, `docs/OCR.md` | Windows packaging wiring for Tesseract + pypdfium2, licence files and notices, Bank review Statement page button and review-only viewer. | Windows build not run; Tesseract not installed here; per-line date/amount edit not built. |
| Loan auto-split | `src/aera/loan_review.py`, `src/aera/ui/banking.py` | Review dialog with approve, idempotent post and undo; approver bound to the signed-in user; permission checks at the service boundary. | Desktop only; no dual-control second approver. |
| Assets, leases, tax, property | `src/aera/ui/asset_tools.py`, `src/aera/ui/assets_page.py`, `src/aera/leases.py`, `src/aera/lease_accounting.py`, `src/aera/assets.py`, `src/aera/tax_depreciation.py` | Lease wizard, lease accounting, book-vs-tax, property preview, repair review and market values. | Desktop only; not in web/Android. |
| TX/MS payroll returns | `src/aera/state_returns.py`, `src/aera/ui/taxes_page.py`, `tests/test_state_returns.py` | Texas Form C-3 and Mississippi UI quarterly worksheets. | Desktop only; worksheets only, no e-file, no SSN storage. Mississippi line labels partly rely on indexed instruction text because the MDES PDF was offline. |
| Roles and review fixes | `src/aera/security.py`, `src/aera/company.py`, `src/aera/ui/services.py`, `src/aera/web.py`, `src/aera/mcp_server.py`, `src/aera/audit_log.py`, `src/aera/loan_review.py`, `src/aera/ui/ai_page.py`, `tests/test_role_enforcement.py` | Role matrix; payroll GET route/service checks; SimpleFIN permission split; loan approver binding; desktop AI settings now use the admin-checked service. | Browser edition has no user accounts; some pure domain helpers still rely on screen/route permission checks. |
| Version | `src/aera/__init__.py`, `android/app/build.gradle.kts`, `tests/ui/test_settings_page.py` | `1.0.0-pre7`; Android `versionCode` 4, `versionName` 0.4.0. | No release artifact built here. |
| Docs | `README.md`, `PROGRESS.md`, `docs/WHAT_IS_LEFT.md`, this file, `docs/SIMPLEFIN.md`, `docs/OCR.md`, `docs/security/2026-12-25-independent-review.md` | Status, limits, review findings and fixes recorded. | — |

### Verification on the final tree

Linux VM, Python 3.12.3, PySide6 6.12.1, Qt offscreen, synthetic fixtures only.

- Full non-UI suite (`pytest -q tests --ignore=tests/ui`): **1767 passed, 87 skipped, 773 subtests passed**
  in 634.68 s. Skips include native GnuCash XML tests and the live SimpleFIN acceptance test
  (`AERA_SIMPLEFIN_ACCESS_URL` and `AERA_SIMPLEFIN_SETUP_TOKEN` not set).
- Full Qt UI suite (all 53 files under `tests/ui`, run as three parallel shards to stay inside the command limit):
  **359 passed, 3 skipped**. Shards: 135 passed in 511.55 s; 126 passed in 396.73 s; 98 passed, 3 skipped
  in 226.91 s. The 3 skips are the native GnuCash UI tests in `tests/ui/test_banking_page_native.py`
  (`AERA_RUN_NATIVE` not set).
- Focused post-review batch (`test_role_enforcement`, `test_web_simplefin`, `test_simplefin_acceptance`,
  `test_simplefin_link_ui`, `test_loan_review`, `test_loan_payment_dialog`, `test_banking_sync_button`,
  `test_document_editor`, `test_itemized_documents`): **155 passed, 1 skipped, 184 subtests passed** in 97.25 s.
  The skip is the live SimpleFIN acceptance test.

These runs use test doubles, synthetic fixtures and offscreen Qt. They are not a Windows build, Android build,
GnuCash native posting round trip, live bank feed, or real-device test.

### Not verified or not done in this pass

- Live SimpleFIN acceptance with a real token.
- Windows build with Tesseract + pypdfium2, and OCR on Windows.
- Android Gradle/APK build, emulator smoke, real Windows/Android device checks.
- Native GnuCash posting round trip for the new posting code (`AERA_RUN_NATIVE` unset).
- Web/Android screens for inventory posting, itemized editors, loan review, the new lease/tax/property dialogs,
  and the TX/MS worksheets.
- Itemized-to-inventory/COGS posting; inventory void/reversal; per-line edit of an OCR/PDF-imported bank date or amount.
- Permission checks inside every pure domain helper; browser edition accounts/roles; dual-control loan approval.
- Outside human or firm security review (the review was by an AI agent in the same workspace).
- Signed release artifacts, SBOM/release manifest, machine-readable feature registry.

## Third-pass follow-up (2026-12-25, same version 1.0.0-pre7 / Android 0.4.0)

This section answers the remaining audit list item by item. Machine-readable status is in
`docs/feature-registry.json`; the second same-workspace AI review record is in
`docs/security/2026-12-25-independent-review.md` (not an outside review).

| Audit item | Status | What was done / evidence | Still open or blocked |
|---|---|---|---|
| Live SimpleFIN acceptance | **Blocked: no token** | Claim, redirects, retries, redaction, per-company store, desktop and web link/status/revoke/sync and tests exist. `tests/test_simplefin_acceptance.py` has a read-only live test that skips unless `AERA_SIMPLEFIN_ACCESS_URL` or `AERA_SIMPLEFIN_SETUP_TOKEN` is set; neither was set here. | Run the live test with an owner token saved as a project secret (not pasted in chat); real bank connection, auth revocation, full sync/reconcile and credential-storage review are not done. Typed-URL sync now needs `reconcile` inside `bank_review.sync_simplefin` too. Credential file is plaintext JSON with `0600`, no Windows ACL check. |
| Windows build with Tesseract + pypdfium2, OCR on Windows | **Blocked: no Windows runner** | Packaging spec, OCR staging script, licence files, requirements, Windows engine/OCR tests and workflow wiring exist (`.github/workflows/windows-bundled-build.yml`, `.github/workflows/release.yml`). | No Windows build or installer was run; Tesseract 5.5.6 and the pinned GnuCash 5.17 Windows engine artifact were not available in this Linux VM. The release workflow has not run. No signed installer. |
| Android APK build, emulator, real device checks | **Partly verified (final-tree rerun passed)** | Debug APK (0.4.0, versionCode 4) rebuilt from the final tree; 8,103,445 bytes, SHA-256 `1c4c2428070c501faed9276909d1e8fcc2cfa6cb43c7e51983418c6cfe4b02e1`; emulator smoke passed on a fresh API 34 boot (address, sign-in, home, menu, journal, Back). The new home screenshot shows no server absolute path. Evidence: `evidence/android-0.4.0-2026-12-25.md`; screenshots/logs under `.runtime/android-smoke/`. | Debug-signed only (not a release identity). Toolchain deleted after the run. Emulator path only; no real Android device and no release-signed APK. |
| Native GnuCash posting round trip | **Blocked: engine not installed** | All new posting paths are tested with `ControlledLedgerEngine` / `WorkflowOnlyEngine` doubles, including balanced itemized+COGS invoice posting and inventory void reversal. | Native tests still skip unless `AERA_RUN_NATIVE=1` with pinned GnuCash 5.17; not run. No native round trip is claimed. |
| Web/Android screens for new desktop flows | **Implemented and route-tested** | `web_screens.py` adds Inventory (post/void/reconcile), ItemizedDocs (drafts, approve, preview, void, post), LoanTools (statement, split rule, review, post, history), Leases (new, pay, modify, terminate, classify, book tax, post journal, tie out), TaxDepreciation (save, delete, report, book vs tax), AssetTools (property preview/split, repair, market) and StateReturns (worksheet/PDF); `/api/banking/edit` adds per-line bank edit. Android opens the same web screens. Tests: `test_web_inventory.py`, `test_web_itemized.py`, `test_web_banking_edit.py`, `test_web_screens.py`, `test_web_flows.py`, `test_role_enforcement.py`. | Route tests cover all listed actions, including loan review/post success, lease commencement/payment/cost/postjournal/tieout, tax delete and market values with a controlled engine. Posting routes need the configured ledger engine; browser-edition posting and native round trip are not verified. Not clicked through on a physical Android device. |
| Itemized-to-inventory/COGS posting | **Implemented and tested; no credit-note reversal** | An invoice line with a saved inventory item creates a stock-out movement and balanced COGS/inventory splits; a bill line creates stock-in at the line cost; income stays at sale price; blank item references stay free text. Needs an exact unit cost for bills and enough earlier movements; credit notes with item-linked lines are refused. Tests: `tests/test_itemized_inventory.py`, `tests/test_web_itemized.py`, `tests/ui/test_document_editor.py`. | No stock-return flow and no automatic reversal of a posted item-linked document; the refusal and void messages now say to reverse with a manual journal entry and adjust stock separately. No native round trip. |
| Inventory void/reversal | **Implemented and tested** | Void the latest posted manual movement for an item with a reversing entry dated `void_on`; refuses document movements, earlier movements, unposted movements, repeated voids and blank reasons. Desktop and web Inventory pages. Tests in `tests/test_itemized_inventory.py`, `tests/test_web_inventory.py`, `tests/test_domain_permissions.py`. | Document movements are not separately voidable; only the latest manual movement per item; no partial void. |
| Per-line edit of imported bank date/amount | **Implemented and tested** | `BankLineBook.edit_line` / `bank_review.edit_line` change date, amount or description of an unmatched or categorised imported line; desktop `EditLineDialog` + `Edit line...`, web Banking panel `Edit a bank line`, `POST /api/banking/edit`. Refuses matched or posted lines. Tests: `tests/test_bank_review.py`, `tests/test_web_banking_edit.py`, `tests/ui/test_banking_page.py`. | The ledger and balances do not change; no separate edit history is kept. |
| Permission checks inside every pure domain helper | **Mostly done; named gaps remain** | `security.request_scope` wraps authenticated web dispatch; guards added in `loans`, `assets`, `tax_depreciation`, `party_book`, `attachment_store`, payroll modules, `benchmark_store`, `bank_file_import`, `backup_schedule`, `deposit_correction`, `chart_records`, `list_status`, `postings`, `user_flows`, `bank_review` write helpers and `inventory_posting.publish_document_links`. `bank_review.sync_simplefin` enforces `reconcile`/`records`. `tests/test_domain_permissions.py` covers these; `test_role_enforcement.py` updated. | Owner-mode local scripts without a session or request scope are the local owner by design. Local SimpleFIN credential helpers in `simplefin_store` still rely on their callers for role checks. Audit wording is no longer "every helper"; gaps are listed in the registry. |
| Browser edition accounts/roles | **Implemented; Python-tested** | Local token stops working once users exist; first non-admin via `/api/users` refused; sign-in company list fixed; password cleared; workspace path made absolute. `tests/test_browser.py`, `tests/test_web_security.py`, `tests/test_web_offline_page.py` pass; `node --check` and `scripts/build_pages.py` pass. `docs/BROWSER.md` documents limits. | The `boot.js` sign-in screen changes were not clicked through in a real Chromium/Pyodide session. Browser roles are not a boundary against a person who controls the device and page data; XML engine subset limits remain. |
| Real outside human/firm security review | **Blocked: no outside reviewer** | `docs/security/external-review-package.md` prepares scope, files, commands and questions; a second same-workspace `freebuff-auditor` AI pass reviewed the follow-up and its confirmed defects were fixed. | No outside human or security firm was engaged. Both reviews are AI reviews in the same workspace; this is not a third-party assessment. |
| Signed artifacts | **Blocked: no certificate or release keystore** | `.github/workflows/release.yml` has optional Windows Authenticode and Android release signing steps that fail clearly when `require_signed=true` and secrets are missing; `docs/release/SIGNING.md` lists secret names and commands; `docs/release/RELEASE_CHECKLIST.md` lists blockers. | No code-signing certificate, release keystore or password is available; no signed installer or release-signed APK exists; the workflow has not been run. Only the debug-signed APK exists. |
| SBOM and feature registry | **Implemented and checked** | `scripts/make_sbom.py` generates a deterministic 31-component CycloneDX 1.6 SBOM (`docs/release/sbom.cdx.json`, `docs/release/SBOM.md`); `scripts/feature_registry.py` validates `docs/feature-registry.json` (22 features); `scripts/release_manifest.py` and `scripts/verify_release.py` handle SHA-256 manifests; `tests/test_release_metadata.py` covers them. `--check` passes for both generators. | SBOM covers Python packages, declared OCR/engine components and direct Android Gradle declarations, not OS libraries, Windows DLLs or the resolved transitive Maven graph. No real release manifest exists because no signed release artifact exists. |

### Second same-workspace AI review (not outside review)

The follow-up `freebuff-auditor` pass confirmed and led to fixes for: the desktop typed-URL SimpleFIN
permission bypass (`bank_review.sync_simplefin` now checks `reconcile` for explicit URLs and `records`
otherwise); loan approver/actor binding under a web request scope (`loan_review._signed_in_user`); the web
lease-modification meaning and term limit (completed months, starts at month + 1, payments past the term
refused); misleading credit-note and void messages; the unguarded `publish_document_links`; overstated
bank-edit history and route-coverage claims in the registry; missing follow-up tests in the release
workflow; and Android evidence that did not disclose the smoke predated the path-redaction fix. After the
review, `tests/test_web_flows.py` added route tests for loan review/post success, lease
commencement/payment/cost/postjournal/tieout, tax delete and market values, and the Android debug APK was
rebuilt and smoke-run again on the final tree (home screen checked with no server path). Details:
`docs/security/2026-12-25-independent-review.md`.

### Verification on the final tree (third pass)

Linux VM, Python 3.12.3, PySide6 6.12.1, Qt offscreen, synthetic fixtures and controlled engine doubles.

- Full non-UI suite (`pytest -q tests --ignore=tests/ui`): **1848 passed, 87 skipped, 835 subtests passed**
  in 440.98 s after adding `tests/test_web_flows.py` (4 route tests for loan review/post success, lease
  commencement/payment/cost/postjournal/tieout, tax delete and market values). Skips include native GnuCash
  XML tests and the live SimpleFIN acceptance test (`AERA_SIMPLEFIN_ACCESS_URL` and
  `AERA_SIMPLEFIN_SETUP_TOKEN` not set).
- Full Qt UI suite (all 53 files under `tests/ui`, three parallel shards): **364 passed, 3 skipped**
  (135 passed in 574.23 s; 131 passed in 439.21 s; 98 passed, 3 skipped in 292.77 s). The 3 skips are the
  native GnuCash UI tests in `tests/ui/test_banking_page_native.py` (`AERA_RUN_NATIVE` not set).
- Focused batch after the review fixes (`test_web_screens`, `test_lease_accounting`, `test_loan_review`,
  `test_domain_permissions`, `test_itemized_inventory`, `test_bank_review`, `test_role_enforcement`,
  `test_web_simplefin`, `test_simplefin_acceptance`): **189 passed, 1 skipped, 220 subtests passed** in
  108.41 s. The skip is the live SimpleFIN test.
- `scripts/feature_registry.py --check` and `scripts/make_sbom.py --check` pass; `.github/workflows/release.yml`
  is valid YAML; `node --check` passes for `browser/boot.js` and `browser/worker.js`;
  `scripts/build_pages.py .runtime/site-check` builds; `test_release_metadata.py` is in the full run.
- Android debug APK build and emulator smoke on the final tree are recorded separately in
  `evidence/android-0.4.0-2026-12-25.md` (they are not part of the pytest counts above). The rerun home screen
  showed no server absolute path.

These runs use test doubles, synthetic fixtures and offscreen Qt. They are not a Windows build, native
GnuCash round trip, live bank feed, release-signed artifact, real-device test, or outside security review.

# Independent review of the 2026-12-25 remediation pass

Status: review completed 2026-12-25 by the independent reviewer agent (`freebuff-auditor`) available in
the Freebuff workspace, followed by fixes for the high and medium findings. **This is not a third-party
human security assessment or penetration test.** An outside security firm or independent human
reviewer has not reviewed Aera. The encryption / credential storage statements below describe
engineering limits, not a certification.

Version reviewed: 1.0.0-pre7 (desktop/web/browser), Android 0.4.0. Base audit:
`Aera_Comprehensive_Audit_2026-12-24.md`.

## Scope

- Authorization in `src/aera/web.py`, `security.py`, `company.py`, `ui/services.py`, `mcp_server.py`
  and `check_access.py`; actor spoofing, override flags, self-approval, audit trail.
- SimpleFIN claim, credential store, redirects, retries, error redaction, and the new web/desktop hooks.
- New accounting code: `inventory_posting.py`, `itemized_documents.py`, `arap_posting.py`,
  `loan_review.py`, `state_returns.py`, lease/tax/property changes and the service wrappers.
- Tests and documents against the audit's acceptance criteria and the evidence actually produced.
- The reviewer ran targeted tests and confirmed the payroll authorization finding by calling the API as
  a synthetic `user` role.

## Verdict at review time: PASS WITH FINDINGS

The reviewer confirmed one High authorization leak and several Medium gaps. The reviewer did not
accept the pass as complete: live SimpleFIN, a Windows OCR build, native GnuCash posting tests, web
and Android parity for new screens, and a real outside human review were still missing.

## Findings and resolution

| Severity | Finding | Resolution in this pass |
|---|---|---|
| High | `GET /api/payroll/runs` and `GET /api/payroll/roles` returned 200 to a `user` role without `payroll` permission; `services.pay_runs_payload` and `payroll_role_rows` had no permission check. | Fixed. Both web routes now call `_require(session, "payroll")`; both service functions call `_permit(workspace, "payroll")`. `tests/test_role_enforcement.py` now expects 403 on both routes for a viewer. |
| Medium | SimpleFIN link/revoke used the `records` permission and one machine-wide credential file, so a viewer in one company could replace or revoke another company's credential. An explicit access URL made the server call any HTTPS host. | Fixed (reduced). Credentials are now stored per company file (`simplefin_store.for_company`, path hash suffix) unless `AERA_SIMPLEFIN_STORE` overrides it. Desktop and web require `reconcile` (manager/admin) to link, revoke and sync with an explicit access URL; saved-credential or server-environment sync uses `records`. A typed access URL still lets a manager make the server call an arbitrary HTTPS host; that is inherent to SimpleFIN's bring-your-own-server protocol. |
| Medium | `loan_review.approve_rule` / `post_payment` accepted a free-text approver with no permission check and could record a default actor. | Fixed. Boundary checks now require `records` (rule) and `post` + `records` (payment). When a desktop user is signed in, the approver and actor are bound to that username; a typed name cannot spoof them. No dual-control (second-person) rule was added for loan split approval; the signed-in approver is the approving human. |
| Medium | Itemized document lines stored `item_id` as free text and looked like an inventory link, but posting does not reduce inventory or post COGS. | Mitigated. The column and printed text now say `Item ref. (no inventory post)` / `Item ref. (not inventory)` with a visible note. No inventory/COGS posting from invoices exists yet; that integration remains open. |
| Medium | Acceptance not fully verified: live SimpleFIN skipped, Windows OCR bundle not built or run, new posting logic tested only with test doubles, full suites not finished at review time, no web/Android screens for the new desktop dialogs. | Partly resolved by the final verification runs recorded in `docs/audit/2026-12-25-remediation.md`. Live SimpleFIN, Windows build/run, native GnuCash tests, and web/Android parity for the new dialogs remain open and are not claimed. |
| Medium | Documentation still described version pre6 and listed implemented items as open. | Fixed. `PROGRESS.md`, `docs/WHAT_IS_LEFT.md`, `docs/audit/2026-12-25-remediation.md`, `docs/SIMPLEFIN.md` and `docs/OCR.md` were updated. |
| Low | Several domain helpers write without their own permission check when called directly (for example itemized `save_draft`, inventory `save_accounts`); UI wrappers check first. | Partly fixed (loan review, AI settings page). Itemized document helpers and similar pure/store-level helpers still rely on their screen or route checking `records` / `delete`; this is recorded as a residual risk. |
| Low | Desktop `AIPage` wrote `ai_settings` with `update_group` directly, bypassing the admin-only `save_ai_settings` service. | Fixed. `AIPage` now calls `services.save_ai_settings`; `tests/ui/test_ai_actions.py` and `tests/test_web_ai_settings.py` pass. |
| Low | SimpleFIN credential file is plaintext JSON protected by POSIX `0600`; Windows does not verify an ACL. | Accepted and documented in `docs/SIMPLEFIN.md`. It is not encrypted at rest. |
| Low | The reviewer is an AI agent in the same environment, not an independent third party. | Recorded here and in the final report. A real outside review is still needed. |

## Residual risks and open security work

- **Encryption is still optional (owner decision).** Company files and temporary engine files can be
  plaintext. The UI now shows whether the open file is encrypted or plaintext, but this is not
  protection.
- **No outside human/firm review.** This review is an internal AI reviewer. A real third-party security
  assessment has not happened.
- **Browser edition has no user accounts or roles.** Any person with access to the browser session can
  use the open company. The browser edition is a local, single-user tool.
- **Web/Android parity is incomplete.** New desktop flows (inventory posting, itemized editors, loan
  review dialog, updated lease/tax/property dialogs, TX/MS worksheet) are not in the web or Android
  screens. Web role enforcement covers existing routes; new web endpoints for SimpleFIN were added
  and tested.
- **Not all domain helpers are authoritative.** Some record-level modules rely on route/UI permission
  checks; callers that bypass the UI could write records. Shared ledger posting goes through
  `CompanyService`/`services` and is checked.
- **No live SimpleFIN run.** The live provider test was skipped because no token was available.
- **Native GnuCash posting not run here.** New posting tests use `ControlledLedgerEngine` or test
  doubles; the native GnuCash round trip was skipped (`AERA_RUN_NATIVE` unset).
- **Windows OCR bundle unverified.** The build wiring, hashes and licenses were written and
  statically tested, but the Windows build was not run here.
- **Tax returns are worksheets, not e-file.** TX C-3 / MS UI worksheets use verified source items
  where available; MS line labels have a documented source limitation; nothing was filed.

## Evidence for the fixes

- `tests/test_role_enforcement.py`: unauthenticated 401 and viewer 403 on payroll GET routes,
  SimpleFIN connect/revoke and explicit-URL sync, plus the existing role matrix.
- `tests/test_web_simplefin.py`: session/company isolation, link/status/revoke, secret not in API
  responses or the company file, saved-credential sync resolution, sanitized last-sync failure.
- `tests/ui/test_simplefin_link_ui.py`: setup-token claim, credential outside the company file,
  saved-credential sync without a prompt, auth failure sets re-link.
- `tests/test_loan_review.py`, `tests/ui/test_loan_payment_dialog.py`: existing review and idempotent
  posting tests; role/binding checks exercised by `tests/test_role_enforcement.py` service tests.
- `tests/ui/test_document_editor.py`, `tests/test_itemized_documents.py`: itemized totals, lifecycle,
  posting; label change covered.
- `tests/test_web_simplefin.py`, `tests/test_role_enforcement.py`, `tests/ui/test_ai_actions.py`,
  `tests/test_web_ai_settings.py` pass after the fixes.

## Follow-up AI review pass (2026-12-25, third pass) — not an outside review

A second `freebuff-auditor` AI pass in the same workspace reviewed the follow-up changes: itemized
inventory/COGS posting, inventory void, per-line bank edit, domain permission guards, request-scope
web dispatch, browser accounts, new web screens, Android evidence, SBOM/registry/release tooling.
**This is also not a third-party human or firm assessment.** The reviewer inspected code, ran
probes and ran the test suites on the then-current tree. Verdict at review time: PASS WITH FINDINGS.

### Confirmed findings and fixes

| Finding | Fix in the follow-up |
|---|---|
| Desktop typed-URL SimpleFIN sync could run for a `user` role because the rule lived only in the service wrapper (`services.bank_sync_simplefin`); `bank_review.sync_simplefin` had no check. | `bank_review.sync_simplefin` now calls `security.permit`: an explicit access URL needs `reconcile`; the environment or saved-credential path needs `records`. Guard added to `tests/test_domain_permissions.py`. |
| `loan_review.approve_rule` / `post_payment` bound the approver only to a desktop session; a web request scope could record a typed `approved_by`/`actor`. | Added `_signed_in_user`, which uses the desktop session or the web request scope user; test added in `tests/test_loan_review.py` under `request_scope`. |
| Web lease modification label said the change starts at the entered month, but the domain treats the value as completed months (change starts at month + 1) and allowed payments past the original term. | Web label, help text and message now say completed months / starts at month + 1; `LeaseAccounting.modify` refuses payments past `term_months`; domain and web tests updated. |
| Credit-note refusal for item-linked documents told the user to record an Inventory `adjustment_in` first, but that could not change the refusal; posted item-linked documents have no automatic reversal. | Messages in `arap_posting.post_adjustment` and `itemized_documents.void_document` now say plainly that credit notes / automatic reversal are not built yet and that the ledger entries must be reversed with a manual journal entry and stock adjusted separately. No stock-return flow was invented. |
| `inventory_posting.publish_document_links` was a public write helper with no permission check. | It now calls `security.permit(path, "post")` before writing links. |
| Feature registry and docs overstated what was tested: claimed bank line edit history (none is kept), claimed route coverage for loan review/post and several lease/tax/asset actions that route tests do not exercise, and said checks existed in every domain helper. | Registry gaps and docs corrected; route tests added for lease extension refusal and loan request-scope binding, and later `tests/test_web_flows.py` added route tests for loan review/post success, lease commencement/payment/cost/postjournal/tieout, tax delete and market values. The unguarded local SimpleFIN credential helpers are listed as a gap. |
| Android evidence did not say the emulator smoke ran before a later server path-redaction fix; the stored home screenshot still showed the old absolute server path. | Disclosed at review time, then fixed: the Android debug APK was rebuilt from the final tree and the emulator smoke was rerun. The new home screenshot shows no server path. `evidence/android-0.4.0-2026-12-25.md` records the rerun, new SHA-256 and limits. |
| Release workflow's fast test job did not run the new follow-up tests. | `.github/workflows/release.yml` now includes the domain permission, itemized/inventory, browser/web edit and web screen tests it can run without the Windows engine. The workflow is still unrun. |

### Residual risks after this pass

- A posted item-linked invoice or bill has no automatic reversal or stock-return flow; a credit note on
  item-linked lines is refused. This is now stated clearly but not solved.
- The local SimpleFIN credential helpers in `simplefin_store` do not check roles themselves; callers
  (web route, service wrapper, desktop UI through `bank_review.sync_simplefin`) do.
- The earlier untested web route actions (lease commencement/payment/cost/postjournal/tieout, tax delete,
  market values, loan review/post success) now have route tests in `tests/test_web_flows.py` using a controlled
  engine. Browser-edition posting and the native GnuCash round trip remain unverified.
- No outside human or firm review; no live SimpleFIN run; no Windows build/OCR run; no native GnuCash
  posting round trip; no signed release artifacts or real-device checks. See
  `docs/audit/2026-12-25-remediation.md` for the current list and `PROGRESS.md` for verification counts.

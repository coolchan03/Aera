# External security review engagement package

**Status: preparation only. No outside human or security firm has been engaged, and no external
security review has happened.** The 2026-12-25 review in
[`2026-12-25-independent-review.md`](2026-12-25-independent-review.md) was performed by an AI
reviewer agent (`freebuff-auditor`) in the same workspace. It is useful internal evidence, but it is
not a substitute for an independent third-party assessment. This document is intended to be sent to
a human reviewer or firm together with a source snapshot.

## 1. Engagement summary

- **Product:** Aera — accounting desktop app (Windows first, Linux verification environment), web
  server, browser edition (GitHub Pages/Pyodide), Android WebView client.
- **Version for review:** 1.0.0-pre8; Android 0.5.0 (`versionCode` 5).
- **Source:** `https://github.com/coolchan03/Aera` (requested revision/branch; no client data).
- **Suggested review type:** design and code review plus targeted penetration testing of the web
  server and browser edition; desktop local-file threat model; optional review of the build/release
  chain.
- **Test data:** synthetic fixtures only. Reviewers must not be given real client files, real
  SimpleFIN tokens, signing keys or production credentials. The repository includes synthetic tests
  and a sample-company generator.
- **Expected output:** written report with findings by severity, reproduction steps, affected
  paths, and retest notes. High/critical findings must be closed and retested before any claim that
  Aera is security-reviewed.

## 2. Architecture and trust boundaries

Aera keeps one accounting model. GnuCash 5.17 is the ledger engine, run as a separate worker process
from the desktop app (`src/aera/engine.py`, `src/aera/_gnucash_worker.py`), with a `.aera` SQLite
envelope for opaque native book bytes, drafts, records, audit events and command receipts
(`src/aera/storage.py`). The browser edition substitutes a limited XML engine
(`src/aera/xml_engine.py`) and calls the web request handler in-page through Pyodide
(`src/aera/browser.py`).

Components and boundaries:

| Component | Entry points | Trust boundary / data |
|---|---|---|
| Desktop app (PySide6) | `src/aera/ui/*` | Local user; opens `.aera` files; optional sign-in roles in the file; optional encryption; AI model server (optional, admin-configured). |
| Web server | `src/aera/web.py`, `src/aera/web_screens.py` | HTTP(S) clients on a LAN/loopback; sessions; path confinement to a base folder; role checks; optional TLS; Android client uses this. |
| Browser edition | `browser/boot.js`, `browser/worker.js`, `src/aera/browser.py` | No server; company bytes stay in the page; IndexedDB holds a recovery copy; downloads/saves via browser APIs. |
| Android client | `android/` | Kotlin WebView/Compose shell; connects to the owner's web server; no saved password/token by design. |
| SimpleFIN integration | `src/aera/simplefin.py`, `simplefin_store.py`, `bank_review.py` | Owner-supplied setup token/access URL; outbound HTTPS to the access URL host; per-company credential file (`0600` on POSIX); bank transaction data enters the company file. |
| OCR and attachments | `src/aera/ocr.py`, `attachments.py`, `attachment_store.py`, `ui/statement_viewer.py` | Untrusted receipt/PDF/statement files; optional Tesseract and pypdfium2/Pillow; attachments stored in the company file. |
| MCP / AI | `src/aera/mcp_server.py`, `ai_service.py`, `ollama_client.py` | Permission-scoped local tools; optional local model server; may send user-chosen text to the configured server. |
| Backup | `src/aera/backup.py`, `backup_schedule.py` | Writes copies to an owner-chosen folder; restore creates a new file. |
| Payroll/tax data | `payroll*.py`, `state_returns.py`, `tax_forms.py` | Employee PII, SSNs (not stored for state worksheets), wage/tax data; no e-file. |
| Release chain | `.github/workflows/*.yml`, `packaging/*`, `scripts/*` | Build/test on GitHub runners; release manifest/SBOM; optional signing secrets. |

Data flows to trace:

1. Company file open (plaintext or encryption password) → envelope read → worker/XML engine →
   UI/API responses. Path confinement matters for web/browser.
2. Web request → session token / login lockout → role permission → service → domain helper →
   SQLite envelope/native post → audit/receipt.
3. Browser file open/upload → in-page workspace → IndexedDB recovery copy → download/save.
4. SimpleFIN claim/sync → outbound HTTPS → saved bank lines → review → posting.
5. Attachment upload / PDF statement → OCR/PDF parser → text/lines → bank review or attachment view.
6. Optional AI request → local configured Ollama server (or deterministic logic when off).
7. Release workflow → test/build → SBOM/manifest/signing secrets → GitHub artifacts.

## 3. Suggested scope and priority

**High priority**

- Web server authentication and authorization: session handling, login lockout, `_require` matrix in
  `web.py`, service and domain-helper checks (including the 2026-12-25 hardening), local-request
  only routes, host checks, path confinement, SimpleFIN endpoints, MCP tools.
- Browser edition: same-origin/Pyodide boundary, how company bytes, sessions and roles behave when a
  file has users, upload/restore paths, IndexedDB recovery, service-worker cache handling.
- SimpleFIN credential storage and outbound request handling (SSRF surface from an owner-supplied
  access URL, redirects, error redaction, per-company isolation).
- Input parsing: PDF/OFX/QIF/CSV imports, OCR statement processing, attachments, XML engine failure
  modes (fail-closed claims), company-file envelope parsing and encryption format.
- Accounting integrity: permission checks inside pure domain helpers; posting/void/reversal
  idempotency; inventory/COGS links; audit trail and actor binding.

**Medium priority**

- Desktop sign-in and role enforcement (including owner-mode behavior), AI settings and data sent to
  the model server, backup/restore paths, encryption key handling and plaintext temp files.
- Android WebView settings, TLS validation, exported activities/intents, local storage.
- Build/release: workflow secret handling, signing steps, SBOM accuracy, dependency pinning, Windows
  engine download, browser Pages deployment.

**Explicitly out of scope or known limits (do not report as new unless the code changed)**

- Optional encryption is an owner decision; files can be plaintext and temporary engine files are
  not covered.
- SimpleFIN credentials are plaintext JSON with `0600` permissions; Windows ACLs are not checked.
- Browser edition is a local single-user tool; browser storage is a recovery copy, not a backup.
- The browser XML engine supports a limited USD subset and fails closed elsewhere.
- No e-filing, no bank acceptance of direct-deposit files, no Plaid support.
- Native GnuCash tests skip unless `AERA_RUN_NATIVE=1` with the pinned 5.17 engine; Windows and
  Android release artifacts and an outside review were not produced as of 2026-12-25.

## 4. STRIDE-style threat list for reviewers

| Threat | Examples to test | Relevant code |
|---|---|---|
| Spoofing | Session token guessing/replay; login lockout bypass; desktop session/actor spoofing; approver name typed instead of signed-in user; Android WebView URL spoofing. | `web.py`, `security.py`, `loan_review.py`, `android/` |
| Tampering | Path traversal in `/api/...?path=`; writing another company's credential file; editing posted lines/documents; changing cost method after posting; manifest/hash mismatch; client-side role bypass. | `web.py`, `simplefin_store.py`, `inventory_posting.py`, `itemized_documents.py`, `bank_lines.py`, `browser.py`, `scripts/verify_release.py` |
| Repudiation | Audit events missing actor/role; service calls with spoofed `actor`; shared owner-mode CLI; no audit for role changes or credential link/revoke. | `audit_log.py`, `security.py`, `services.py` |
| Information disclosure | SimpleFIN access URL or bank data in logs/errors/responses; company file or key leakage; IndexedDB recovery copy on shared device; AI prompt sending sensitive data; attachment path traversal; PDF parser output XSS in browser/web. | `simplefin.py`, `bank_review.py`, `ai_service.py`, `browser/boot.js`, `attachments.py`, `web.py` |
| Denial of service | Large upload/PDF/OCR/import resource use; lockout abused against a known user; repeated sync attempts; runaway report/payroll inputs; browser recovery copy size. | `web.py`, `ocr.py`, `bank_file_import.py`, `security.py`, `browser/boot.js` |
| Elevation of privilege | `user` role reaching payroll, users, backups, reconcile, SimpleFIN link/revoke, accounts, record deletion; browser local-session bypass when users exist; MCP scope bypass; domain helper called from web without route check. | `web.py`, `web_screens.py`, `ui/services.py`, `security.py`, `domain modules`, `mcp_server.py`, `browser.py` |

## 5. Evidence and how to run

Linux verification environment used for 1.0.0-pre8 (2026-12-25): Python 3.12.3, PySide6 6.12.1,
Qt offscreen, synthetic data. Commands used by the project:

```bash
LIB=$PWD/.runtime/sysroot/usr/lib/x86_64-linux-gnu
PYTHONPATH=src:tests:tests/ui LD_LIBRARY_PATH=$LIB QT_QPA_PLATFORM=offscreen \
  .runtime/venv/bin/python -m pytest -q tests --ignore=tests/ui
# full Qt UI suite: tests/ui (53 files, run in shards)
.runtime/venv/bin/python scripts/feature_registry.py --check
.runtime/venv/bin/python scripts/make_sbom.py --check
```

Evidence documents to read before testing:

- `docs/security/2026-12-25-independent-review.md` (internal AI review and fixes; not an outside
  review)
- `docs/audit/2026-12-25-remediation.md` (what changed, verification counts, limits)
- `docs/WHAT_IS_LEFT.md` and `docs/feature-registry.json` (open items and statuses)
- `docs/archive/SIMPLEFIN.md`, `docs/OCR.md`, `docs/BROWSER.md`, `docs/android/README.md`
- `docs/release/SIGNING.md`, `docs/release/SBOM.md`, `docs/release/RELEASE_CHECKLIST.md`

Key tests: `tests/test_role_enforcement.py`, `tests/test_web_security.py`, `tests/test_web.py`,
`tests/test_web_simplefin.py`, `tests/test_browser.py`, `tests/test_xml_engine.py`,
`tests/test_encryption_security.py`, `tests/test_simplefin_acceptance.py`,
`tests/test_role_enforcement.py`, `tests/test_inventory_posting.py`,
`tests/test_itemized_documents.py`, `tests/test_bank_review.py`, `tests/test_release_metadata.py`.

## 6. Reviewer checklist

- [ ] Confirm the exact commit/revision under review and record it.
- [ ] Map every web route and screen action to a permission and a service/domain check.
- [ ] Attempt viewer/user escalation across all routes, screen actions, MCP tools and browser
      sessions; confirm failure responses do not leak data.
- [ ] Test path confinement and symlink/path tricks for company files, SimpleFIN store, backups,
      attachments and statement pages.
- [ ] Review SimpleFIN URL handling, redirects, error redaction, credential file permissions and
      cross-company isolation; do not use a real production token.
- [ ] Review browser edition sessions/roles, IndexedDB recovery, upload rollback, download/save
      behavior and service-worker caching.
- [ ] Review XML engine fail-closed coverage and envelope/encryption error handling.
- [ ] Review posting/void/reversal idempotency and inventory/COGS integrity with synthetic books.
- [ ] Review release workflow secret handling and signing/SBOM/manifest steps; confirm no secrets are
      stored in the repository and the unsigned failure mode is clear.
- [ ] Check whether the claimed limits match the code and docs; report any overclaim.
- [ ] Report findings with severity, affected files, reproduction, and retest guidance.

## 7. Open items that need owner action before or during review

- Engage a qualified human reviewer or firm and provide a source snapshot plus safe test access
  (no client data, no real credentials).
- Provide a Windows test machine and Android device if runtime testing is in scope; the current
  verification environment is a Linux VM without Windows/Android devices, native GnuCash runtime or
  Tesseract.
- Provide the SimpleFIN test token through a secure channel if the live feed is in scope.
- Provide signing certificates/keystores only to the owner's own CI secrets, never to the reviewer
  unless needed for a specific signing audit; use test keys for review.
- Decide whether optional encryption should be required for release.

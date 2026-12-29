# Aera

Aera Desktop is a Windows-first accounting application under development, intended as a QuickBooks alternative. Aera Online (web) and Aera Mobile (Android, which opens the web version from your own server) use the same accounting service and company files. GnuCash is the ledger foundation; the application does not maintain a substitute ledger.

## Current pass: 2026-12-28 feature-completion pass (release version 1.0.0-pre8; Android 0.5.0)

This pass completes the remaining feature gaps on synthetic fixtures: itemized credit returns and posted document reversal; checks, check designer and positive-pay profiles; persisted vehicles with evidence, reports, claims and ledger tie-out; 2026 payroll withholding for all 50 states and DC plus direct-deposit validation; final TX/MS worksheets without e-file; stronger OCR statement parsing, review corrections and viewer; browser edition hardened and click-through tested in real Chromium/Pyodide; web/Android parity screens including checks, vehicles, statement corrections, Taxora return import and expanded AI proposals; OpenAI-compatible/Atlas model support with redacted owner-only credentials and expanded MCP tools; hardened backup/upgrade power-loss checkpoints; Taxora export/return schema round trip; and a pinned headless GnuCash 5.17 Linux build with 87/87 upstream tests, a reproducible rebuild and 116 passing native tests. SimpleFIN is archived indefinitely by owner decision ([docs/archive/SIMPLEFIN.md](docs/archive/SIMPLEFIN.md)). Details and exact verification counts are in [PROGRESS.md](PROGRESS.md) and [docs/feature-registry.json](docs/feature-registry.json).

Still unverified or blocked: Windows desktop build with bundled OCR and the Windows GnuCash engine; signed Windows installer and release-signed Android APK (no certificates/keystore); real Android device, real printer/check stock and bank positive-pay acceptance; real Taxora application; live AI model server; real hardware power loss; and an outside human or firm security review.

The first pass (pre6 / 0.3.0) fixed the December 24 audit's top browser data-loss risks and several UI/accessibility
gaps: no work-file deletion, validated uploads, Download / Discard / Cancel guard, IndexedDB recovery copy with
Resume, File System Access save where supported, a fail-closed XML subset, encryption/version indicators, sortable
asset and loan tables, grouped settings and Android font scaling and state restore. It also added the first set of
regression tests.

Release version `1.0.0-pre8` (Android `0.5.0`, `versionCode` 5) is the version bump for this pass; it changes the version labels and build metadata from the verified `1.0.0-pre7` / Android `0.4.0` tree recorded below.

The second pass added desktop inventory posting; itemized invoice and bill editors with preview and
print; SimpleFIN setup-token claim, per-company credential storage and desktop/web hooks; Windows OCR packaging
wiring (Tesseract and pypdfium2), licence files and a Bank review Statement page viewer; loan auto-split review;
lease/tax/property screens; Texas Form C-3 and Mississippi UI quarterly payroll worksheets; and server and service
role checks. An internal AI review found one High and several Medium issues, which were fixed.

This follow-up pass adds: itemized invoice/bill lines linked to a saved inventory item post stock and COGS (invoice)
or stock at cost (bill) in the same posting; the Inventory page voids the latest posted manual movement with a
reversing entry on desktop and web; per-line edit of an imported bank line date, amount or description on desktop
and web before matching; web screens for itemized documents, inventory, loan review, leases, tax depreciation,
assets/property and TX/MS state returns (the Android WebView app opens the same web screens); request-scope checks
and guards inside the main record-level domain helpers; browser-edition sign-in and roles for files that have
users; a debug Android APK built and smoke-run on an API 34 emulator; and an SBOM, feature registry, release
manifest tooling, signing checklist, external-review package and manual release workflow. A second same-workspace
AI review pass led to fixes for a desktop SimpleFIN permission bypass, loan approver binding in request scope, the
web lease-modification meaning and term limit, and overstated registry claims.

Not verified or blocked here: live SimpleFIN acceptance (no token), Windows build with Tesseract and pypdfium2 and
OCR on Windows, native GnuCash 5.17 posting round trip, signed release artifacts (no certificate or release
keystore), real Windows/Android device checks, and a real outside human or firm security review. The Android APK is
debug-signed. The emulator smoke was rerun on the final tree and the home screen no longer shows the server
absolute path. See
[docs/audit/2026-12-25-remediation.md](docs/audit/2026-12-25-remediation.md),
[docs/security/2026-12-25-independent-review.md](docs/security/2026-12-25-independent-review.md),
[docs/feature-registry.json](docs/feature-registry.json) and
[evidence/android-0.4.0-2026-12-25.md](evidence/android-0.4.0-2026-12-25.md) for what changed, what is still open
and the evidence. Both security reviews were done by `freebuff-auditor` AI agents in the same workspace, not an
outside firm.

**This repository is a development foundation, not an accepted professional accounting release.** Use synthetic data. The current .aera envelope is plaintext development storage; professional-data encryption, recovery/security acceptance and native accounting integration remain open.

## What is verified

The deterministic journal validator, selected SQLite envelope behavior, company/profile/template boundaries and controlled native-adapter checks have retained test evidence. The current company adapter is restricted to ordinary USD journals with a currency fraction of 100; it checks native account and transaction units and rejects unsupported operations.

The company checkpoint passed six company boundary tests and twelve controlled native API/protocol/environment tests. Its one real GnuCash integration test was explicitly skipped. The SQLite smoke fixture uses synthetic opaque bytes, so its successful disk reopen is not proof of a GnuCash accounting round trip. See [PROGRESS.md](PROGRESS.md), [the company verification record](evidence/company-foundation-verification.json) and [the storage verification record](evidence/storage-verification.json) for exact scope and counts.

## Run the verified CLI and validator checks

From the integrated Aera checkout on P:, use PowerShell with Python available:

~~~powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = Join-Path $PWD.Path 'src'

python -B -m aera templates
python -B -m unittest discover -s tests -p 'test_validation*.py' -v
~~~

The templates command returns JSON for business, HOA, nonprofit and government starter charts. The verified output contains 18, 19, 18 and 18 chart accounts respectively, with no opening balances. The validator suite has 17 passing tests. These two commands do not require GnuCash bindings.

[COMPANY_WORKFLOW.md](COMPANY_WORKFLOW.md) describes the company service, CLI contracts and guarded integration harness. Native company creation/posting require the pinned GnuCash interpreter and bindings; unavailable runtime support fails without producing a fake book. The CLI's explicit approval flag is an application boundary, not a claim of completed authenticated role-based authorization.

## Native-build blocker

Portable MSYS2 extraction on P: was stopped incomplete after measured extreme host I/O latency. The exact owned process tree was verified absent and the source archives and partial extraction were preserved. Native configuration, compilation, upstream tests, installation, Python-binding import and the native accounting round trip were not attempted.

The reproducible next steps and pins are in [docs/GNUCASH_BASELINE.md](docs/GNUCASH_BASELINE.md), with evidence under [evidence/gnucash](evidence/gnucash). A skipped native test must not be reported as a passing integration test.

## Scope and release gates

The foundation stores an opaque native XML snapshot plus application metadata, drafts, audit records and receipts inside a versioned .aera SQLite envelope. A separate native worker stages changes. Candidate native bytes must reopen in a fresh worker and match the supported logical snapshot before atomic publication.

Desktop, web and Android versions exist and cover banking, invoices and bills, reports, payroll, tax forms, assets and inventory, but only the first of 24 milestones is formally accepted. See docs/architecture/milestone-acceptance.md for what each one lacks. Starter charts do not establish industry compliance; implemented Taxora schemas and a synthetic round trip do not establish interoperability with an external Taxora build; no e-filing or filing transmission is claimed.

The governing documents are:

- [MASTER_PLAN.md](MASTER_PLAN.md): product requirements and immediate objective.
- [ARCHITECTURE.md](ARCHITECTURE.md): accounting and publication boundaries.
- [MILESTONES.md](MILESTONES.md): observable acceptance gates.
- [FOUNDATION_PLAN.md](FOUNDATION_PLAN.md): foundation execution sequence.
- [PROGRESS.md](PROGRESS.md): verified evidence and blockers.
- [INTEGRATION_SPEC.md](INTEGRATION_SPEC.md): Aera-Taxora v1 contract and draft-to-v1 changes.
- [AGENTS.md](AGENTS.md): development and evidence rules.
- [design-system/aera/README.md](design-system/aera/README.md): design-system entry point; generated artifacts do not imply a rendered application is complete.

## Licensing and packaging

Aera is distributed under the **GNU General Public License, version 3 or (at your option) any later version** (owner
decision, 2026-12-24; full text in [LICENSE](LICENSE)). This fits the bundled GnuCash engine (GPL, version 2 or 3 at
your option) and PySide6 (LGPL 3). Upstream notices stay with their components. Releases attach the Windows and
Android builds and point to the source.

[docs/UPSTREAM_REVIEW.md](docs/UPSTREAM_REVIEW.md) records pinned supplemental sources, retained notices, isolated-reference/reuse decisions and unresolved questions. Supplemental accounting projects remain isolated references; their acquisition does not authorize arbitrary code combination. Preserve upstream notices and resolve compatibility before distributing an Aera package.

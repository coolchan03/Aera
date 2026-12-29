# Aera roadmap: everything needed for future versions

> Status note (2026-12-29): this file was recorded 2026-12-18 and is kept as the original plan. Many items
> marked below as open or to build are done by 2026-12-28/29: attachments saved in the company file
> (`src/aera/attachment_store.py`), loan/asset/lease screens, saved workspaces (`src/aera/ui/shell.py`), the
> SimpleFIN archive, 2026 withholding for all 50 states and DC, Taxora export/import, and employer HSA state
> rules for CA, NJ and PA. For current status see [WHAT_IS_LEFT.md](WHAT_IS_LEFT.md) and
> [feature-registry.json](feature-registry.json).

Recorded 2026-12-18. The detail for each open item (what is missing, why, and what it needs) is in [architecture/future-work.md](architecture/future-work.md). Current v1 status is in [architecture/v1-missing.md](architecture/v1-missing.md) and scope in [architecture/v1-scope.md](architecture/v1-scope.md). Milestone gates are in [../MILESTONES.md](../MILESTONES.md); no version below is done until its gates have evidence.

Each version lists what it needs, and who or what it is waiting on: **owner** (a decision or test by the owner), **source** (a primary source that must be read and recorded), **Windows** (a Windows machine), or **build** (engineering work that can start now).

## v1.0 (current: pre-release 1, Linux-verified)

What exists: the desktop app, demo company, invoices/bills/payments/deposits posting to GnuCash, banking review and reconciliation, bank file import, reports with export, v1 payroll (federal taxes, no-tax states, checks and stubs), crash recovery, backup and restore. A Windows exe is built by GitHub Actions (`.github/workflows/windows-build.yml`) and opens with the demo company only.

Needed before v1.0 final:
1. **owner** Run Aera.exe on a Windows desktop and report what works.
2. **build + Windows** Bundle or install GnuCash 5.17 for Windows, and set the engine up so the exe can create and open real companies. Today the exe has no engine, so File > New company is refused. This is the largest v1 item.
3. **Windows** Run the native gate on Windows (`scripts/run-native-gate.sh` equivalent).
4. **done (2026-12-21, Phase C)** Decided M01 acceptance for the USD-only scope on Linux and Windows. Wording and evidence: [architecture/phase-c-decisions.md](architecture/phase-c-decisions.md).
5. **owner** Publish the GitHub release. This session cannot create releases; notes are in [release/v1-pre1-notes.md](release/v1-pre1-notes.md), tag `v1.0.0-pre1`.
6. **source** Confirm the 2026 Social Security wage base ($184,500 is TEMPORARY, from IRS Pub 15; SSA page refused).
7. **source** Reconcile the 2026 Pub 15-T percentage tables and FUTA net rate (records conflict).
8. **build** Release notes and status record updated to match the Windows results.

## v1.1 (finish what v1 left partly built)

1. **archived (2026-12-28)** SimpleFIN bank feed: archived indefinitely by owner decision; reference kept at [archive/SIMPLEFIN.md](archive/SIMPLEFIN.md).
2. **done on Linux (2026-12-28)** Native tests for the banking review screen and reconciled-posting changes on the real GnuCash 5.17 engine: 116 native tests passed. **Windows** native run remains open.
3. **build** Save attachments in the company file (memory-only today).
4. **build** Loans and fixed-asset screens, saved in the company file. Port the wanted parts (loan amortization, accruals, check register, fund features) from the unmerged early branches `worktree-agent-a427bc169114cfd1e` and `worktree-agent-a9b1da8ce26f789ef` by hand; do not merge them (they delete about 33,000 lines).
5. **done (2026-12-21, Phase E)** Cash-flow categories for equity, asset and liability movements: non-cash assets are investing, liabilities and equity are financing; the report no longer refuses those movements. `src/aera/ui/report_view.py`.
6. **done (2026-12-21, Phase C)** Old-deposit correction stays a counter-journal with its own `deposit_corrections` record (not added to the hash-chained audit log).
7. **done (2026-12-21, Phase C)** Audit keeps the real save clock; the saved reconciliation time lists later same-day changes, and older reconciliations without a time say so in the review text. No back-dating.
8. **done (2026-12-21, Phase C)** Check printer layout confirmed: one voucher line for net pay, full breakdown on the pay stub.
9. **done (2026-12-21, Phase C)** Confirmed the five parked no-tax states from state primary sources: Alaska, New Hampshire, Tennessee, Washington, Wyoming. See `evidence/no-wage-state-sources-2026.json`. Washington needs a new source review before tax year 2028.
10. **decided (2026-12-21, Phase C)** Sales-tax footnotes (a), (b), (c) are left unapplied; results keep the "base state rate only" notice.

## v1.2 (chart and data)

1. **done (2026-12-21, Phase B)** Chart of accounts: move to another parent, placeholder changes, deletion, chart import, with native tests.
2. **build + owner** Real company file migration: an upgrade path per format version, tested on sample files the owner provides (kept out of Git; synthetic copies only in the repo).
3. **partly built (2026-12-21)** Theme pass: reviewed tokens applied in `src/aera/ui/theme.py` (light/dark/system, accent, styled controls); renders in `evidence/ui-theme/`. **build + owner** Still open: full M05 UI review and its fixes: configurable columns, saved workspaces, keyboard entry checked in real flows, 200 percent scaling and screen-reader checks.

## v2.0 (security, payroll depth, release operations)

1. **M04 Security and backup** (build + owner): encrypted company files including staging, attachments and backups; optional application and company passwords; roles and scoped authorization (this also settles who may override linked-document changes); scheduled external backups with rotation.
2. **done (2026-12-28, Linux fixtures)** Payroll depth: 2026 state income-tax withholding coverage for all 50 states and DC (42 wage-tax jurisdictions, 9 no-wage-tax states), with source rules recorded; direct-deposit NACHA validation. Special local taxes remain out of scope.
3. **M23 Release and operations** (build + owner): signed Windows installer and uninstaller, migration and rollback, dependency and license inventory (GnuCash GPL, PySide6 LGPL, openpyxl, pypdf, reportlab) with a notice file, the distribution license decision, diagnostics.
4. **M00 Repository and native baseline** (build): archival hashes, license notices and a reproducible GnuCash build recorded, on Windows too.

## Later versions (paused by owner)

- **M20 Taxora round trip**: tax-basis exports and returned adjusting entries through the common posting path. **partly built (2026-12-28)**: export, schema, strict return import, idempotent retry, tax-only overlays and synthetic round trip; real Taxora interop unverified.
- **M21 Optional AI and automation**: optional local AI for OCR, categorizing, PDF statement reading and proposals, always with human approval; Aera must stay complete with no AI.
- **M22 Online, mobile and multi-user**: same ledger contract served to web and Android, single writer, conflict handling.
- **Benchmarking**: saved for later by owner.

## Always true

- GnuCash stays the only ledger; no second accounting engine.
- Synthetic data only in Git; demo data labelled `[DEMO]`.
- Temporary or unconfirmed figures are marked TEMPORARY in code and docs until confirmed.
- A gate is accepted only with evidence; Windows results are reported as Windows results.

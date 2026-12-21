# Aera status (single current summary)

Last updated: 2026-12-20, branch `claude/intelligent-euler-hvegly`. This is the one place to read current status. Other status files are either detailed item lists or archives (see "Document map").

## Headline

- **v1.0 final:** about 85% complete (engineering estimate, not a metric). Remaining work is blocked on a Windows machine or on owner decisions. See "Remaining for v1.0 final".
- **Whole plan (MASTER_PLAN, 24 gates M00–M23):** about 20–25% complete (estimate). No gate is formally accepted.

## Verified evidence

| Check | Result | When | Notes |
|---|---|---|---|
| Default suite `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q` | 1334 passed, 69 skipped, 350 subtests, exit 0 | 2026-12-20, Linux container | Skipped count differs from the 62 recorded on 2026-12-18; not investigated. |
| Native gate `scripts/run-native-gate.sh <gnucash-build>` | 1396 passed, 0 skipped, 355 subtests, exit 0 | 2026-12-18, Linux | Not re-run on 2026-12-20: the GnuCash build is not in this container. |
| Windows exe / native gate on Windows | Not run | — | No Windows machine available. |

Evidence classes: pure tests, synthetic SQLite tests, controlled doubles (DemoEngine, in-memory), native GnuCash tests (Linux only). A controlled test is not a native test.

## What is built (summary)

- Desktop app (PySide6): register and journal entry, reports (P&L, balance sheet, trial balance, general ledger, cash flow) with CSV/HTML/XLSX/PDF export, dashboard, chart of accounts create/edit, customers/vendors/invoices/bills/payments/deposits, banking review and reconciliation, bank-file import (OFX/QIF/CSV), crash recovery and autosave, backup and restore.
- Native GnuCash 5.17 is the only ledger. Invoices, bills, payments, deposits (gross basis), payroll journals, reconciliation flags, and chart changes post through the native worker with read-back checks.
- Payroll v1: federal taxes and no-income-tax states (FL, NV, SD, TX), pay runs, checks and stubs; state wage-tax states are refused by design.
- Windows exe is built by GitHub Actions; it opens the demo company only (no engine bundled yet).

Detail: [architecture/v1-missing.md](architecture/v1-missing.md) (item-by-item status), [architecture/v1-scope.md](architecture/v1-scope.md).

## Remaining for v1.0 final

From [ROADMAP.md](ROADMAP.md), in order:
1. Owner: run Aera.exe on Windows and report what works.
2. Build + Windows (largest): bundle or install GnuCash 5.17 for Windows so the exe can create and open real companies.
3. Windows: run the native gate on Windows.
4. Owner: decide M01 acceptance.
5. Owner: publish the GitHub release `v1.0.0-pre1` (notes in docs/release/v1-pre1-notes.md).
6. Source: confirm the 2026 Social Security wage base ($184,500 is TEMPORARY; SSA page returned 403).
7. Source: reconcile the 2026 Pub 15-T percentage tables and FUTA net rate (records conflict).
8. Build: update release notes and status to match Windows results.

Also open in v1 (from v1-missing): chart-of-accounts move/placeholder/delete/import; real company file migration; dependency license audit; owner decisions on the distribution license, the old-deposit correction record, and the parked states (AK, NH, TN, WA, WY).

## Later versions

- v1.1: live SimpleFIN sync (owner to supply a token), native tests for banking screens, attachments saved in the file, loans and fixed-asset screens, cash-flow categories for equity/asset/liability.
- v1.2: chart management, company file migration, UI design review (M05).
- v2.0: M04 encryption, roles and backups; payroll depth (state withholding and unemployment, sourced per state); M23 release operations; M00 reproducible build recorded on Windows.
- Paused by owner: M20 Taxora, M21 AI, M22 online/mobile.

## Known limits

- Nothing is verified on Windows.
- Development company files are plaintext; encryption is not in v1.
- No tax-form coverage (W-2, 940/941, 1099, etc.) and no nationwide payroll or sales-tax claim.
- Sales-tax footnotes (a), (b), (c) are not applied.

## Document map

- **STATUS.md (this file):** current summary.
- **PROGRESS.md:** dated session log. Append one entry per verified session (AGENTS.md rule). Older entries through 2026-12-01 remain there; 2026-12-17/18 are in the archive.
- **MILESTONES.md:** acceptance gates M00–M23.
- **MASTER_PLAN.md:** requirements. **AGENTS.md:** development rules.
- **docs/ROADMAP.md:** version plan with owners and blockers.
- **docs/architecture/v1-missing.md:** v1 item-by-item status (authoritative detail for v1).
- **docs/architecture/future-work.md:** why each open item is open and what it needs.
- **docs/archive/PROGRESS-2026-12-17-18.md:** archived session logs.
- Superseded or historical, kept for provenance: docs/architecture/hard-items-reference.md (its "not built" claims about v1-missing items are out of date), docs/architecture/windows-build.md (Windows build notes), and the 2026-12-01 checkpoint in PROGRESS.md.

## Plan to finish (written 2026-12-21)

Goal order: Windows v1.0 exe with a working GnuCash engine, then v1.0 final, then v1.1, then later versions. Android and web follow the same ledger contract and come after v1.0 Windows.

Principle: build and test on GitHub runners, because that is the only Windows environment available. Commit source and workflows; keep build output as artifacts, never in git.

### Phase A: Windows engine (critical path)
1. Done: pinned GnuCash checkout on a Windows runner (PR #4, run 50690713185).
2. Build GnuCash 5.17 with Python bindings under MSYS2 on `windows-latest`. Upload the engine as an artifact. Iterate on the workflow until it passes; each failure is logged in PROGRESS.md.
3. Bundle the engine into the PyInstaller build. Set the engine location so the exe finds it without environment setup.
4. Run the native gate on Windows and upload the result. This is what moves M01 and the Windows rows from open to evidence.
5. Confirm the exe can create, post to, save and reopen a real synthetic company.

### Phase B: Parallel work that does not need Windows
- Source reads: 2026 Social Security wage base and Pub 15-T tables / FUTA net rate, from primary sources, each with URL and date. Unconfirmed values stay marked TEMPORARY.
- Native tests for the banking review screen (currently controlled-only).
- Chart-of-accounts moves, placeholders, deletion and chart import, with native tests.

### Phase C: Owner input (batch once, when ready)
- M01 acceptance wording.
- Old-deposit correction format.
- Audit back-dating for same-day changes.
- Check printer layout.
- The five parked states (AK, NH, TN, WA, WY).
- Sales-tax footnotes (a), (b), (c).

### Phase D: Release v1.0 Windows
- Update release notes and STATUS.md to match Windows results.
- Owner publishes the GitHub release `v1.0.0-pre1`.

### Phase E: v1.1 and later
- v1.1: live SimpleFIN sync (needs an owner token), native banking tests, attachments in the file, loans and assets screens, cash-flow categories.
- v1.2: chart management, company file migration, UI design review.
- v2.0: encryption and backups (M04), payroll depth, Windows installer, release operations.
- Android (after v1.0 Windows): reuse the same ledger contract; the existing android-build workflow is the starting point.
- Paused by owner: Taxora (M20), AI (M21), online/multi-user (M22).

### Rules that keep this efficient
- One branch per phase item; a draft PR for each; no merging into main without owner ask.
- A feature counts as done only when a test run is recorded in PROGRESS.md with the runner, counts and exit code.
- Do not start Phase E items before Phase A passes, except items that do not depend on the engine.

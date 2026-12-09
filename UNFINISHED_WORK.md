# Unfinished work — Aera

This checkpoint is an active development snapshot, not a finished or production-ready release.

## Highest-priority unfinished work

- No milestone in MILESTONES.md is fully accepted.
- Complete the unchanged native GnuCash build, upstream tests, and real create/post/save/reopen round-trip evidence. A scratch diagnostic build compiled the native engine, XML/SQL backends, and Python bindings after local build-file workarounds, but full Scheme generation still fails when MSYS Guile loads the UCRT-built GnuCash Guile DLL. The Python binding suite ran 87 tests with 85 passing and two environment/platform errors. See `evidence/gnucash/native-build-diagnostic-20261209.json`; no native posting acceptance is established.
- Consolidate and review the surviving feature branches/worktrees without committing migration-caused mass deletions.
- Finish the production desktop UI redesign described in design-system/aera/REDESIGN_SPEC.md; the specification is not an implementation.
- Finish banking/import/reconciliation, AR/AP, payroll, sales tax, reporting, loans, assets, mileage, backups, recovery, permissions, and multiuser controls.
- Finish and jointly verify the versioned Aera–Taxora exchange and adjustment contracts.
- Complete the remaining security review for encrypted company-file key recovery, attachment/temp-file protection, encrypted backups, and authorization; opt-in authenticated company-file encryption is now implemented and tested.
- Resolve distribution licensing and packaging for GnuCash and every bundled dependency.
- Add release-grade accessibility, performance, migration/rollback, installer, signed-build, and restore testing.

## Known limits and cautions

- Current validated slices and synthetic tests do not establish a complete accounting application.
- Bank-feed comparisons now identify previously posted rows and tied statements affected by changed/deleted source activity; approved correction/reversal and durable discrepancy workflows remain open.
- Bank-feed sync batches, review decisions and native posting receipt events now have optional SQLite persistence with content-hash verification and restart-safe duplicate detection; reconciliation statements and discrepancy histories remain in memory. The scheduler can persist schedules and run history without storing consent IDs, but worker supervision, multi-process claiming and end-to-end server recovery remain open.
- Pure validation or SQLite tests do not satisfy the native GnuCash acceptance gate.
- Web and Android parity remain future work.
- Do not use client data, credentials, or proprietary reference workbooks in tests or commits.
- Some copied worktrees appear incomplete after migration and show large tracked-file deletions; those deletions were intentionally not committed.
- P: currently remains the historical source while D: is the verified migration target; update stale path documentation deliberately.

See MASTER_PLAN.md, MILESTONES.md, PROGRESS.md, ARCHITECTURE.md, and INTEGRATION_SPEC.md for detailed requirements and evidence.

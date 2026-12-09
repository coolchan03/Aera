# Unfinished work — Aera

This checkpoint is an active development snapshot, not a finished or production-ready release.

## Highest-priority unfinished work

- No milestone in MILESTONES.md is fully accepted.
- Complete the unchanged native GnuCash build, upstream tests, Python bindings, and real create/post/save/reopen round-trip evidence. The current D: toolchain configured the GnuCash 5.17 build, but compilation stopped at linking because generated linker search paths contain spaces; no native posting acceptance is established.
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
- The bank-feed scheduler can persist schedules and run history in SQLite without storing consent IDs; synced transactions remain in memory, and worker supervision, multi-process claiming and end-to-end restart idempotency remain open.
- Pure validation or SQLite tests do not satisfy the native GnuCash acceptance gate.
- Web and Android parity remain future work.
- Do not use client data, credentials, or proprietary reference workbooks in tests or commits.
- Some copied worktrees appear incomplete after migration and show large tracked-file deletions; those deletions were intentionally not committed.
- P: currently remains the historical source while D: is the verified migration target; update stale path documentation deliberately.

See MASTER_PLAN.md, MILESTONES.md, PROGRESS.md, ARCHITECTURE.md, and INTEGRATION_SPEC.md for detailed requirements and evidence.

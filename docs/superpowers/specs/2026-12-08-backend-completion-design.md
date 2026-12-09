# Aera Backend Completion Design

## Intent

Finish the remaining coding work in grouped, end-to-end backend slices before beginning the desktop UI. Each slice must provide production behavior, focused regression tests, full-suite verification, documentation of native blockers, and a pushed commit.

## Goals

- Complete the highest-value backend requirements from `MILESTONES.md` and `MASTER_PLAN.md`.
- Keep GnuCash as the authoritative ledger; application records remain validation, workflow, provenance, and recovery metadata.
- Make every financial mutation fail closed, idempotent where required, source-backed, and reviewable.
- Separate synthetic verification from real native acceptance evidence.

## Non-goals

- Do not start desktop UI implementation during this coding pass.
- Do not replace the native ledger with a second accounting engine.
- Do not claim native acceptance while the configured Guile runtime remains unavailable.
- Do not include the unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact.

## Constraints

- Windows desktop first; Python service and existing module patterns remain the implementation base.
- Use the existing D: repository and branch `dev/draft-recovery-20261201`.
- Preserve source IDs, hashes, immutable public evidence, approvals, period/revision checks, and atomic publication boundaries.
- Every code slice ends with the full test suite, `git diff --check`, a commit, and a push.

## Approaches considered

1. Continue isolated normalization fixes: low risk but too slow to close major requirements.
2. Implement all remaining modules in one large rewrite: fastest apparent breadth but unsafe, difficult to review, and likely to hide regressions.
3. Recommended: grouped vertical slices ordered by acceptance dependency. Native boundary and company/recovery controls come first; operational modules follow; security and integration are then hardened; UI starts only after the coding matrix is reviewed.

## Execution order

1. Native posting and company/recovery acceptance matrix, including all feasible non-native boundary work and explicit native evidence blocker.
2. Import inbox, bank feeds, matching, and reconciliation completion.
3. AR/AP, payroll, sales tax, reporting, schedules, loans, assets, mileage, funds, HOA, government, and group accounting completion gaps.
4. Security, encryption, attachments, backups, authorization, Taxora round trip, and multiuser boundaries.
5. Release evidence, migration/restore checks, licensing/packaging documentation, and final backend review.

## Success evidence

The backend pass is complete only when each coding requirement has an implemented path, focused tests, full-suite results, and a documented acceptance status. Native requirements additionally need a real fresh-process GnuCash round trip; if the environment still prevents that, the exact blocker and all completed preparatory work remain documented rather than being represented as accepted.

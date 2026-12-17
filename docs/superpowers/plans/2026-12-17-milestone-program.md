# Milestone Build Program Implementation Plan

> **For agentic workers:** This is the index for a multi-plan program. Each sub-plan below is its own implementation plan, executed in the order listed. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build milestones M06, M07, M08, M09, M10, M11, M12, M14, M15, M16, M17, M18 and M19 to the acceptance text in `MILESTONES.md`, with retained evidence per gate.

**Architecture:** GnuCash (native) is the sole ledger. Every posting route uses `validate_posting` and `CompanyService.post`. Pure subsystems (parsers, tax tables, loan math, formula engine, mileage math) are built as isolated modules with synthetic fixtures and feed the ledger only through the posting boundary. Reports read native postings and record their source revision.

**Tech Stack:** Python 3.13, stdlib `sqlite3`, existing `aera` package (`validation`, `models`, `engine`, `company`, `storage`), `unittest` (the project's current runner). Parsers and exports are added per sub-plan and listed there.

**Spec:** `MILESTONES.md`, `MASTER_PLAN.md`, `ARCHITECTURE.md`, `INTEGRATION_SPEC.md`, `FOUNDATION_PLAN.md`, `COMPANY_WORKFLOW.md`.

## Global Constraints

- Synthetic fixtures only; no client data, credentials or copyrighted workbooks in Git (`AGENTS.md`).
- Native GnuCash owns balances. No module may keep an alternative balance or posting table (`ARCHITECTURE.md`).
- Every mutation goes through `validate_posting` and `CompanyService.post`; no route bypasses it (`ARCHITECTURE.md` Posting boundary).
- Never silently fabricate balances, tax inputs or unsupported rules (`AGENTS.md`).
- Unsupported treatments fail explicitly; do not claim jurisdictional or GAAP/GASB compliance (`MILESTONES.md` M02, M17, M19).
- A pure-logic test, a synthetic SQLite test and a native round trip are reported separately. A skipped native test is not a pass (`AGENTS.md`).
- Each sub-plan's gate is accepted only with its test evidence file and a PROGRESS.md entry.

## Review Focus

Ranked by how likely they are to bite a user, each owned by the sub-plan that implements it:

1. **Native dependency.** Every gate that posts (M07, M08, M09, M10, M13, M14, M16, M19) requires the M01 native round trip, which is unverified. Those sub-plans must build and test their pure logic first and mark posting-dependent acceptance as blocked, not passed.
2. **Duplicate imports.** Re-importing the same OFX/CSV file must not create second transactions (M06, M07).
3. **Money precision.** Bank and loan amounts with more than two decimals, or negative zero, must be rejected or rounded per declared policy, never silently truncated (M06, M13).
4. **Period boundaries.** Transactions dated on the last day of a locked period, or across a fiscal year start, must follow the lock and the fiscal settings (M09, M10).
5. **Stale state.** A report or import preview computed before a later posting must show its source revision and be refused if it is stale (M10, M12).

## Ordered sub-plans

Each sub-plan lists its own files, tasks and gate evidence. Write each as a full plan with `superpowers:writing-plans` before executing it.

| # | Sub-plan | Milestones | Depends on | Native-blocked parts |
|---|---|---|---|---|
| 1 | Import inbox parsers and review | M06 | none (parsers are pure) | posting of reviewed batches |
| 2 | Bank feeds and reconciliation | M07 | 1 | reconciliation against native splits |
| 3 | AR/AP and matching | M08 | 1, 2 | invoice/bill/payment postings |
| 4 | Accountant controls and schedules | M09 | 3 | batch and schedule postings |
| 5 | Core reports and basis | M10 | 4 | all report figures |
| 6 | Universal report designer | M11 | 5 | none for formula engine; figures need 5 |
| 7 | Financial packages and planning | M12 | 5, 6 | figures need 5 |
| 8 | Loan manager | M13 | 4 | schedule math pure; postings need native |
| 9 | Assets, depreciation and leases | M14 | 4, 8 | depreciation postings |
| 10 | Vehicles and mileage | M15 | 9 | actual-expense postings |
| 11 | Payroll operations | M16 | 4 | every payroll journal |
| 12 | Statutory forms and taxes | M17 | 11 | none for form validation; filing support needs verified matrix |
| 13 | Checks and source records | M18 | 1, 3 | check posting; attachment hashing is pure |
| 14 | Industry and fund accounting | M19 | 4, 5 | all fund/HOA/government postings |

## Decisions needed before sub-plan 1

1. **M12 is listed twice in the request.** This index treats it as one milestone.
2. **M04 (encryption) and M03 (drafts and recovery) are not in the build list.** Sub-plans 1 and 13 store drafts and attachments, and M04 requires encrypted staging. Confirm whether M03 and M04 are in scope now or stay deferred with plaintext development envelopes flagged.
3. **Native posting acceptance.** Confirm that until M01 passes on the Windows toolchain, posting-dependent sub-plans may be implemented and tested with the controlled native fake but are reported as "pending native", not accepted.
4. **Tax rules (M17, sub-plan 12).** Authoritative rates, forms and filing rules must come from sourced documents I can cite and date. Without them, sub-plan 12 delivers the form-validation framework and the jurisdiction matrix with only verified entries; everything else stays explicitly unsupported.

## Self-review

- Spec coverage: every requested milestone maps to exactly one sub-plan row (M06, M07, M08, M09, M10, M11, M12, M14, M15, M16, M17, M18, M19). Paused milestones (M00, M05, M20–M23) have no row.
- Ordering: dependencies in the table point only to earlier rows.
- Review Focus: each item names the owning sub-plan.
- Proportion: this index deliberately stops at the sub-plan level; detailed tasks live in each sub-plan.

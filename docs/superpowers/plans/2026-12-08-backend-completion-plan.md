# Aera Backend Completion Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Complete and verify the remaining Aera backend coding requirements in dependency-ordered vertical slices before UI implementation.

**Architecture:** Preserve GnuCash as the authoritative ledger and extend the existing Python service modules with reviewable, source-backed workflow records. Each task adds behavior and regression coverage at the same boundary that production callers use; native acceptance is verified separately from synthetic tests.

**Tech Stack:** Python, existing Aera service modules, `unittest`/`pytest`, SQLite envelope storage, native GnuCash worker and existing schema contracts.

**Spec:** `docs/superpowers/specs/2026-12-08-backend-completion-design.md`

## Global Constraints

- No silent repair accounts, balancing splits, plaintext production fallback, or unapproved financial mutation.
- Preserve exact decimal strings, stable IDs, source hashes, immutable evidence, approvals, and idempotency.
- Native GnuCash round-trip evidence is distinct from synthetic tests and remains blocked only by the documented runtime/toolchain condition.
- Preserve the untracked generated evidence artifact and unrelated user changes.

## Review Focus

- stale revisions and changed source hashes must fail before mutation;
- duplicate or whitespace-equivalent source IDs must never double count;
- failed batches must roll back all reservations and leave authoritative state unchanged;
- public evidence must not expose mutable internal records;
- native failures must preserve the prior committed envelope and audit state.

### Task 1: Native/company acceptance matrix

**Files:** `src/aera/company.py`, `src/aera/engine.py`, `src/aera/_gnucash_worker.py`, `tests/test_company.py`, native evidence tests and notes.

- [ ] Inventory current native boundary and list each missing acceptance assertion.
- [ ] Add failing tests for any feasible validation/atomicity gaps.
- [ ] Implement minimal boundary fixes without substituting a synthetic ledger.
- [ ] Run focused and full tests; record the Guile/native blocker precisely.
- [ ] Commit and push.

### Task 2: Import, banking, matching, and reconciliation

**Files:** `src/aera/imports.py`, `src/aera/bank_feeds.py`, `src/aera/matching.py`, `src/aera/reconciliation.py`, related tests.

- [ ] Map remaining M06/M07/M08 requirements to implemented methods and tests.
- [ ] Add failing tests for missing duplicate/conflict/late-record/reversal behavior.
- [ ] Implement source-backed review and reconciliation completion paths.
- [ ] Run focused and full tests; commit and push.

### Task 3: Operational accounting completion

**Files:** AR/AP, payroll, sales tax, reports, schedules, loans, assets/mileage, funds, HOA, government, group accounting modules and tests.

- [ ] Audit each module against its milestone acceptance rows, prioritizing missing production behavior over cosmetic normalization.
- [ ] Implement one coherent feature group at a time with focused tests.
- [ ] Verify cross-module source lineage and immutable summaries.
- [ ] Run full suite after each group; commit and push.

### Task 4: Security, recovery, and interoperability

**Files:** `src/aera/storage.py`, backup/security/attachments/permissions modules, `src/aera/taxora*.py`, related schemas and tests.

- [ ] Complete feasible encryption, staging, attachment, backup, restore, and authorization behavior.
- [ ] Verify Taxora freshness, adjustment approval, idempotency, and source-hash contracts.
- [ ] Add explicit tests for wrong keys, tamper, stale content, and cross-company scope.
- [ ] Run full suite; commit and push.

### Task 5: Backend completion review

- [ ] Re-run all tests and static checks.
- [ ] Review each milestone row and update progress/evidence documents with exact achieved and blocked items.
- [ ] Confirm no accidental files are staged and preserve the generated evidence artifact.
- [ ] Produce a final coding-pass report; only then begin UI planning.

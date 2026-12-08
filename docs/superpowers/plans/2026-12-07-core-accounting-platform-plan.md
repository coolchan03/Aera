# Core Accounting Platform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Implement and verify the non-UI Aera accounting platform in dependency-ordered vertical slices.

**Architecture:** Focused domain modules produce validated proposals and provenance-rich records. The existing CompanyService remains the only publication boundary; GnuCash remains the authoritative ledger and SQLite remains the envelope/control store.

**Tech Stack:** Python standard library, SQLite, JSON Schema fixtures, unittest/pytest-compatible tests, pinned GnuCash Python bindings where available.

**Spec:** `docs/superpowers/specs/2026-12-07-core-accounting-platform-design.md`

## Global Constraints

- GnuCash remains the sole authoritative posted ledger.
- No new module may maintain an independent posted balance ledger.
- Synthetic fixtures only; no client data, credentials, or proprietary workbooks.
- Native runtime unavailability must fail closed and must not create a substitute book.
- Every financial mutation uses validation, period locks, audit, idempotency, and native read-back.
- UI work begins only after non-UI implementation and review.

## Review Focus

- Duplicate imports and changed source rows: preserve source hashes and require explicit review.
- Partial payments, refunds, fees, and cross-period settlements: retain lineage and basis behavior.
- Stale drafts/exports and retried commands: reject collisions or return the original receipt deterministically.
- Encryption/backup interruption and wrong keys: preserve old data and never silently fall back to plaintext.
- Unsupported jurisdictions/rules: fail closed with explicit unavailable status.

### Task 1: Shared records and provenance

**Files:** Create focused domain modules under `src/aera/`; add tests under `tests/`.

- [ ] Write failing tests for immutable source records, content hashes, unavailable/not-applicable states, and stable IDs.
- [ ] Implement the smallest dataclasses and canonical serialization helpers.
- [ ] Run focused tests, then the full suite.
- [ ] Commit the shared contract.

### Task 2: Company security, backup, restore, and permissions

**Files:** Modify `src/aera/storage.py`, `src/aera/company.py`, `src/aera/cli.py`; add security/backup tests.

- [ ] Write failing tests for opt-in encryption, wrong-key/tamper rejection, encrypted staging/backup handling, rotating backups, restore verification, and scoped authorization.
- [ ] Implement authenticated encryption using an available maintained dependency or a clearly isolated dependency adapter; never invent cryptography.
- [ ] Add atomic backup/restore and audit records.
- [ ] Run security-focused and full tests.
- [ ] Commit the controls slice.

### Task 3: Import inbox and matching

- [ ] Add failing synthetic CSV/OFX/QIF/clipboard tests for recognition, source retention, duplicates, conflicts, incomplete statements, mappings, and reversible reviewed batches.
- [ ] Implement parser adapters and review records without posting.
- [ ] Route approved batches through common validated commands.
- [ ] Verify focused and full suites; commit.

### Task 4: AR/AP and accountant controls

- [ ] Add failing tests for invoices, bills, credits, partial/multiple payments, deposits, fees, refunds, nonposting estimates/orders, review notes, batch operations, and locked-period corrections.
- [ ] Implement provenance-rich operational records and posting proposals.
- [ ] Verify native-boundary routing and commit.

### Task 5: Loans, assets, mileage, payroll, and sales tax

- [ ] Add failing synthetic calculation and posting-proposal tests for each module, including effective dates, reversals, unsupported rules, and reconciliation evidence.
- [ ] Implement focused engines with explicit policy/version inputs.
- [ ] Verify no unsupported jurisdiction is advertised; commit.

### Task 6: Reports and exports

- [ ] Add failing tests for native-source reconciliation, cash/accrual/tax basis separation, drill-through provenance, saved snapshots, and CSV/HTML/PDF/XLSX export contracts.
- [ ] Implement report definitions and export adapters.
- [ ] Verify deterministic snapshots and commit.

### Task 7: Taxora round trip

- [ ] Add failing tests for versioned export IDs, source hashes, stale exports, approved AJEs, idempotency, and tax-only overlays.
- [ ] Implement schema-backed transfer and import services through the common posting boundary.
- [ ] Verify shared fixtures and commit.

### Task 8: Whole-branch review

- [ ] Run all focused, full, native, and upstream checks separately.
- [ ] Review changed code for bugs, typos, unsafe fallbacks, and duplicated logic.
- [ ] Update `PROGRESS.md` with exact evidence and blockers.
- [ ] Push the verified branch.

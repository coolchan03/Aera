# Tax Basis Overlays Implementation Plan

> **For agentic workers:** Execute each task using test-first cycles and commit locally at the end.

**Goal:** Apply approved Taxora tax-only journals to durable tax-basis reports without changing Aera's financial journal.

**Architecture:** Add a company-scoped, integrity-checked SQLite overlay book with immutable approval history and optimistic revision checks. Extend native report generation to accept tax basis only with a durable overlay book, verify proposal freshness against the source snapshot, and add approved dated splits as tax-basis rows. Keep cash and accrual outputs unchanged.

**Tech Stack:** Python 3.13, SQLite, exact Decimal accounting, unittest.

**Spec:** `docs/TAX_OVERLAY_DESIGN.md`.

## Files
- `src/aera/tax_overlays.py`: durable overlay data and approvals.
- `src/aera/native_reports.py`: tax-basis report construction.
- `tests/test_tax_overlays.py`: store, review, freshness, isolation, report values.
- `BACKEND_CHECKLIST.md`, `FEATURE_ACCEPTANCE.json`, `PROGRESS.md`: evidence after acceptance.

## Tasks
- [ ] Add failing tests for tax-only approval, idempotency, durable reopen/history, stale/mismatched rejection, and exact $100 book income plus $12 overlay expense tax report, with accrual unchanged.
- [ ] Run the tests and confirm they fail on missing overlay implementation.
- [ ] Implement a durable, company-bound overlay book and approval audit trail with stale source guards.
- [ ] Implement tax basis in `build_native_report`, requiring the overlay book and adding only approved proposal splits.
- [ ] Run focused tests, full test discovery, JSON validation, compile checks, and diff checks.
- [ ] Commit implementation and tests locally, then record the hash and verification in the checklist and progress log.

## Review Focus
Source snapshot freshness, tax-only scope enforcement, exact sign conventions, company isolation, durable history integrity, and no mutation of native company bytes.

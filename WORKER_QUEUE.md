# Aera setup queue

Work the queue in order. When an item is finished (tests passing, independent expected values, committed locally), move to the next. Do not push.

1. [x] M04.01 Verify professional file, staging, attachments and backup encryption
2. [x] M04.02 Exercise application and company authentication, wrong key, tampering, key rotation and recovery
3. [x] M09.01 Batch enter and reclassify with explicit approval and period locks
4. [x] M09.02 Reverse and replace an entry and disclose consequences for reconciliation
5. [x] M09.03 Recover close checklists, workpapers, notes and historical dimension assignments
6. [x] M09.04 Reconcile prepaid and accrual schedules across period boundaries, revisions and duplicate runs

## Blockers (recorded earlier, resolved by building the models: user approval)
- M09.03: no persisted storage exists for close checklists (app/services/closing_status.py is a pure function; reviewer ticks are not saved), workpapers, accountant notes, or dimension-assignment history (class/job on lines are overwritten; only the audit log records changes). Building these needs new models, an alembic migration and routes: a feature decision, not a test gap.
- M09.04: no prepaid or accrual schedule model, amortization engine, revision history or run tracking exists in app/. Same class of blocker.

## Backend checklist items completed after the M09 lane (worker)
- [x] M08.01 open balances tie to the GL (test_m08_01_open_balances.py; commit added with this line)
- [~] M08.02 partial: partial and multiple payments, unapplied credit applied later, settlement lineage (test_m08_02_settlements.py). OPEN: credit memos, refunds, deposits and merchant-fee lineage are not tested yet.
- [x] M08.03 estimates and purchase orders leave journals and balances unchanged (test_m08_03_nonposting.py)
- [x] M08.04 customer collections and credit (existing: test_credit_limit_api.py, test_collections_statements.py, test_collections_reminders.py: 56 passed) and vendor W-9/1099 eligibility (test_m08_04_1099_eligibility.py: 2 passed)
- [~] M10.03 partial: cash vs accrual across a year-end partial settlement (test_m10_03_cross_year_basis.py). OPEN: cross-year credits, prepayments, inventory and fees.
- [!] M08.05 blocked: Stripe/PayPal/Square collection needs provider test credentials, which the worker cannot enter; no test keys are in the repo.
- [x] M12.02 CSV Unicode, quoting and formula guard (test_m12_02_csv_and_html_escaping.py, 2 passed) and HTML escaping (existing test_jinja_autoescape_audit.py and test_inline_handler_escape_xss.py, 4 passed)

## Branch normalization checkpoint (2026-12-15)
- `agent/aera-setup-backend` and `agent/aera-reporting-backend` are merged without rewriting source histories on `codex/aera-normalized-lanes`, based on their shared `merge/aera-setup-reporting` line.
- Targeted tests for the merged draft lanes passed: 161. The full legacy suite reached 98% but was interrupted after a prolonged CPU-bound tail; it had failures/errors and no final summary, so it is not accepted as green.
- Remaining: triage broad-suite failures and reconcile/port the app/API drafts with the native-GnuCash implementation before treating either as product-complete.

## AERA_REMAINING status (worker, latest)
- [x] M16.04 correct a paid run without losing the audit trail: test_draft_payroll_store.py (audit events, original lines kept) and test_draft_payroll_ledger_tie.py (ledger reversal, balances tie). Gate met as worded for the payroll runs in scope.
- [~] M16.03 ledger tie for runs, payments and filing remittance: test_draft_payroll_ledger_tie.py (2 passed). Left draft: direct deposit and tax-payment flows not tied.
- [~] M17.04 filing records persisted (test_draft_filing_store.py). Left draft: historical rule tables are not persisted.
- [ ] M16.01, M16.02, M17.02, M17.03, M17.05(a): still draft.

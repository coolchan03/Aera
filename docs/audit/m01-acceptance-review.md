# M01 acceptance review (strict native journals)

Date: 2026-12-18. Re-review on branch v1-engineering (worktree /home/user/Aera-eng, based on 4c4cac0e).
Prior review: 2026-12-17 on base d4326250. Criteria source: MILESTONES.md row M01, plus the "First end-to-end acceptance fixture" section and FOUNDATION_PLAN.md (which has no separate M01 criteria).

## Verdict

**M01 is NOT accepted.** Criterion 10 (common boundary for all producers) is now met in code. Criteria 6, 7 and 13 changed status as noted below. Real-book evidence is still missing for rows 1, 2, 4, 5, 6, 7, 9, 12 and 13, and Windows (row 14) is unverified.

## What changed in this session

- Payroll journal validation now routes through the common split rule. `aera.validation.validate_split_values` holds the rule (exact format, currency precision, no zero splits, exact zero sum, aggregate bound). `validate_posting` uses the same `_balance_issues` helper. `aera.payroll_records.validate_payroll_journal` delegates to `validate_split_values` with USD fraction 100 and re-raises rejections as `PayrollRecordError`. Valid payroll input is unchanged (payroll already rounds to cents).
- `tests/test_payroll_common_validator.py`: the same synthetic lines are compared on the PostingCommand path (`validate_posting`), the common line rule, and the payroll path. Rejection codes match between the first two, and acceptance matches on all three. Also covers a single-line journal and float/NaN rejection on the payroll path.
- `tests/test_native.py`: two fixture tests in `NativeTransactionUnitBoundaryTests`-style fixtures. `state()` rejects an existing imbalanced transaction (values 1 and -2, message "unbalanced") and an existing transaction with an orphan split (account outside the account tree, message "orphan"). These are native-API-shaped fixtures, not a real book. The earlier review said the existing-transaction imbalance check was missing; the check exists at `_gnucash_worker.py` `state()` and is now tested.

## Evidence used

| Ref | Evidence | Class |
|---|---|---|
| N1 | `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build`, run from /home/user/Aera-eng on this branch: 1100 passed, 301 subtests passed, exit 0 | Native, Linux, GnuCash 5.17 build (existing build in the main checkout, not rebuilt) |
| P1 | `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q` on this branch: 1090 passed, 10 skipped, 301 subtests passed, exit 0 | Pure, synthetic storage, controlled-engine, native-API-shaped fixtures |
| P2 | `tests/test_validation.py`, `tests/test_validation_boundaries.py`, `tests/test_company.py`, `tests/test_payroll_common_validator.py` | Pure validator; controlled engine for company service |
| D1 | PROGRESS.md 2026-12-17 "Native GnuCash gate passing on Linux" | Narrative, Linux only |

## Prior evidence (2026-12-17)

| Ref | Evidence | Class |
|---|---|---|
| N0 | `scripts/run-native-gate.sh` on base d4326250: 881 passed, 290 subtests passed | Native, Linux, GnuCash 5.17 build |
| N2 | `tests/test_native.py` run alone with the native environment: 13 passed, 15 subtests | Native (1 real-book test) plus controlled-engine and fixture tests in the same file |
| P1 | `PYTHONPATH=src python3 -m pytest -q` (default, no native env): 880 passed, 1 skipped | Pure, synthetic storage, controlled-engine |
| P2 | `tests/test_validation.py`, `tests/test_validation_boundaries.py`, `tests/test_company.py` | Pure validator; controlled engine for company service |
| D1 | PROGRESS.md 2026-12-17 "Native GnuCash gate passing on Linux" | Narrative, Linux only |

## Criteria

| # | Criterion (MILESTONES.md M01) | Status | Evidence and gap |
|---|---|---|---|
| 1 | Exact valid posting saves and reopens in a second isolated native process before publication | **Partly** | N1 native test `NativeIntegrationTests.test_create_post_save_reopen_and_invalid_post_preserve_native_book` posts a balanced USD entry, saves, re-reads and inspects saved bytes. Reopen-before-publication ordering is covered only by controlled `NativeProtocolTests` (fake worker). Gap: no native run of the pre-publication reopen. |
| 2 | Matching the supported pre-save logical snapshot (dates, commodity identity, GUIDs, values, amounts, balances, no unexpected accounts) | **Partly** | Native test checks date, currency, split count, values/amounts, balances, account count. Gap: no full pre-save snapshot comparison (GUIDs, per-account commodity identity, full account list) on a real book. |
| 3 | Initial fixtures require CURRENCY/USD, commodity fraction 100, effective SCU 100 including structural ROOT | **Met** | Real book created by the service passes `_gnucash_worker.state()` (N1). Rejection cases are `NativeInspectionBoundaryTests` fixtures (native-API-shaped). |
| 4 | Mismatched transaction units rejected | **Partly** | `NativeTransactionUnitBoundaryTests` covers `state` and `check_new_transaction` with fixtures. Gap: no real native book with a mismatched transaction. |
| 5 | Mismatched account units rejected | **Partly** | Controlled fixtures only (same class as row 3). Gap: no real book with a bad account. |
| 6 | Existing imbalance rejected | **Partly (fixture)** | Changed from "Not verified". `_gnucash_worker.state()` checks each existing transaction's value sum (`require(total == 0)`). New test `NativeTransactionUnitBoundaryTests.test_state_rejects_existing_imbalanced_transaction` (values 1 and -2) passes in N1 and P1. Gap: no real saved book with an imbalanced transaction. |
| 7 | Orphan splits rejected | **Partly (fixture)** | Changed from "Not verified". `state()` requires each split's account to be in the account tree. New test `test_state_rejects_orphan_split_in_existing_transaction` passes. Gap: no real saved book with an orphan split. |
| 8 | Invalid balance, precision, date, account, company or period inputs leave authoritative bytes unchanged | **Partly** | Pure validator tests cover each class. Company service tests use the controlled engine. Native: N1 posts an imbalanced command and asserts the payload hash is unchanged. Gap: other classes not checked on a real book. |
| 9 | No silent repair accounts or splits | **Partly** | `test_company.py` asserts no imbalance account in the starter chart; the validator refuses rather than repairs. Native: N1 asserts the account count is unchanged on success only. Gap: no native check that a rejected post adds no accounts. |
| 10 | All producers share the same boundary | **Met (code, this session)** | Changed from "Not met". Payroll journal validation now calls `aera.validation.validate_split_values`, which shares `_balance_issues` with `validate_posting`. Payroll posts through `CompanyService.post` and so `validate_posting`. `tests/test_payroll_common_validator.py` proves the same lines get the same rejection codes on the PostingCommand and common-rule paths, and that the payroll path rejects the same input. Other producers (`import_posting.py`, `company.py`, `_gnucash_worker.post`) already use `validate_posting`. |
| 11 | Multicurrency and lots need separate explicit fixtures | **Met as rejection** | `test_validation.py::test_multicurrency_rejected_explicitly`; lots rejected in `transaction_data`. Out of scope for M01 per PROGRESS.md. |
| 12 | First end-to-end fixture: create, post balanced receipt, save, end worker, reopen exact bytes in fresh worker, compare logical snapshot | **Partly** | N1 covers create, post, save, reopen in a fresh worker. Gap: explicit "end the worker" step and the full snapshot comparison. |
| 13 | First fixture: failure injection (publication failures, invalid new entries) proves saved native snapshot, audit, receipts and consumed draft revision remain consistent | **Not verified natively** | Only controlled-engine tests (`test_company.py`: `test_exact_draft_revision_is_consumed_with_post`, `test_unrelated_or_stale_draft_is_preserved`). No real-book failure injection run. |
| 14 | Windows toolchain | **Not verified** | Gate passes on Linux only (GnuCash 5.17, Ubuntu 24.04). Windows is the stated target and needs a Windows machine. |

## Counts

- Met: 4 (rows 3, 10, 11 as rejection, and the real-book part of row 3)
- Partly: 9 (rows 1, 2, 4, 5, 6 (fixture), 7 (fixture), 8, 9, 12)
- Not verified natively: 1 (row 13)
- Not verified: 1 (row 14, Windows)
- Not met: 0

Row 10 changed from Not met to Met. Rows 6 and 7 changed from Not verified to Partly (fixture evidence only).

## Native gate results (this session)

- `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build` from /home/user/Aera-eng: 1100 passed, 301 subtests passed, exit 0.
- Default suite, `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q`: 1090 passed, 10 skipped, 301 subtests passed, exit 0.

## What would be needed to accept M01

1. Real-book tests for an existing imbalanced transaction and an orphan split, built in a saved native book (rows 6, 7). Fixture tests now exist but do not count as acceptance.
2. Real-book rejection tests for mismatched transaction and account units (rows 4, 5).
3. A pre-save full logical-snapshot comparison against the reopened bytes, and an explicit pre-publication reopen in a native run (rows 1, 2, 12).
4. Native failure-injection run for publication failure and draft consumption (row 13).
5. Windows gate evidence, or an explicit scope decision that M01 is Linux-only (row 14). This needs a Windows machine or a user decision; it cannot be closed in code here.

Row 10 no longer blocks M01.

## Notes

- Native and controlled-engine results are reported separately above.
- The native gate results come from this worktree with the existing `.runtime/gnucash-build` under the main checkout. No build was rerun.
- Rows 4, 5, 6, 7, 9, 12, 13 and 2 need real native books built with synthetic fixtures, which this session did not do. They are code-plus-native-run work, not a code-only fix.

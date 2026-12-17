# M01 acceptance review (strict native journals)

Date: 2026-12-17. Base commit d4326250, branch round10-data-payroll.
Criteria source: MILESTONES.md row M01, plus the "First end-to-end acceptance fixture" section and FOUNDATION_PLAN.md (which has no separate M01 criteria).

## Verdict

**M01 is NOT accepted.** Not every criterion is met with evidence. Several criteria are only partly exercised on a real native book, and two are not verified at all.

## Evidence used

| Ref | Evidence | Class |
|---|---|---|
| N1 | `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build` (run from this worktree): 881 passed, 290 subtests passed | Native, Linux, GnuCash 5.17 build |
| N2 | `tests/test_native.py` run alone with the native environment: 13 passed, 15 subtests | Native (1 real-book test) plus controlled-engine and fixture tests in the same file |
| P1 | `PYTHONPATH=src python3 -m pytest -q` (default, no native env): 880 passed, 1 skipped | Pure, synthetic storage, controlled-engine |
| P2 | `tests/test_validation.py`, `tests/test_validation_boundaries.py`, `tests/test_company.py` | Pure validator; controlled engine for company service |
| D1 | PROGRESS.md 2026-12-17 "Native GnuCash gate passing on Linux" | Narrative, Linux only |

## Criteria

| # | Criterion (MILESTONES.md M01) | Status | Evidence and gap |
|---|---|---|---|
| 1 | Exact valid posting saves and reopens in a second isolated native process before publication | **Partly** | N2 `NativeIntegrationTests.test_create_post_save_reopen_and_invalid_post_preserve_native_book` posts a balanced USD entry, saves, re-reads the store and inspects the saved bytes through the worker (N1 run: pass). The reopen-before-publication ordering is only covered by the controlled `NativeProtocolTests` (fake worker), not by a native run. |
| 2 | Matching the supported pre-save logical snapshot (dates, commodity identity, GUIDs, values, amounts, balances, no unexpected accounts) | **Partly** | The native test checks posted date, currency, split count, values/amounts, balances and that the account count is unchanged. It does not compare a full pre-save snapshot (GUIDs, commodity identity per account, full account list) on a real book. |
| 3 | Initial fixtures require CURRENCY/USD, commodity fraction 100, effective SCU 100 including structural ROOT | **Met** | Real book created by the service passes `_gnucash_worker.state()` (N2 integration test). Mismatch rejection (currency, namespace, fraction, SCU, root SCU) is tested by `NativeInspectionBoundaryTests` with SimpleNamespace fixtures, which are native-API-shaped, not real bindings. Real-book acceptance is met; the rejection cases are controlled-fixture evidence. |
| 4 | Mismatched transaction units rejected | **Partly** | `NativeTransactionUnitBoundaryTests` (namespace, currency, fraction) uses fixtures at both call sites (`state` and `check_new_transaction`). No real native book with a mismatched transaction was built. Controlled-fixture evidence only. |
| 5 | Mismatched account units rejected | **Partly** | Same fixture class as row 3 (controlled). Not exercised against a real book with a bad account. |
| 6 | Existing imbalance rejected | **Not verified** | `_gnucash_worker.py` line ~216 checks `GetImbalanceValue` only for new transactions in `check_new_transaction`. Reading an existing imbalanced transaction from a saved book is not tested. No test builds such a book. |
| 7 | Orphan splits rejected | **Not verified** | `_gnucash_worker.py` line ~154 `require(split["account_id"] in objects, ...)` exists. No test covers it (grep for "orphan" in tests finds nothing). |
| 8 | Invalid balance, precision, date, account, company or period inputs leave authoritative bytes unchanged | **Partly** | Pure validator: `test_validation.py` covers one-cent imbalance, precision overflow, date validity, account existence and ownership, period lock (inclusive). Company service: `test_company.py` (`test_invalid_journal_does_not_publish`, `test_stale_new_command_and_locked_period_leave_payload_unchanged`) uses the controlled engine. Native: N2 posts an imbalanced command (1 vs -2) and asserts the payload hash is unchanged. Only imbalance is checked on a real book. |
| 9 | No silent repair accounts or splits | **Partly** | `test_company.py` line ~21 asserts no imbalance account is in the starter chart and the validator refuses unbalanced input rather than repairing it. No native test checks that a rejected post adds no accounts on a real book, although N2 asserts the account count is unchanged on the successful path. |
| 10 | All producers share the same boundary | **Not met** | `validate_posting` is used by `company.py`, `_gnucash_worker.py` and `import_posting.py`. Payroll (`payroll_flow.py`, `payroll_v1.py`) uses a separate `validate_payroll_journal` in `payroll_records.py`, which checks only exact zero sum. Payroll is not on the posting boundary. |
| 11 | Multicurrency and lots need separate explicit fixtures | **Met as rejection** | `test_validation.py::test_multicurrency_rejected_explicitly`. Multicurrency and lots are out of scope for M01 per PROGRESS.md; they are rejected, not supported. |
| 12 | First end-to-end fixture: create, post balanced receipt, save, end worker, reopen exact bytes in fresh worker, compare logical snapshot | **Partly** | N2 covers create, post, save, reopen in a fresh worker. The "end the worker" step and the full snapshot comparison are not explicit. |
| 13 | First fixture: failure injection (publication failures, invalid new entries) proves saved native snapshot, audit, receipts and consumed draft revision remain consistent | **Not verified natively** | Publication-failure and draft-consumption behaviour is covered only by controlled-engine tests (`test_company.py`: `test_exact_draft_revision_is_consumed_with_post`, `test_unrelated_or_stale_draft_is_preserved`). No real-book failure injection was run. |
| 14 | Windows toolchain | **Not verified** | PROGRESS.md states the gate passes on Linux (GnuCash 5.17, Ubuntu 24.04) only. Windows is the stated target (MASTER_PLAN.md) and is unverified. |

## Counts

- Met: 3 (rows 3, 11, and the real-book part of row 3)
- Partly: 7 (rows 1, 2, 4, 5, 8, 9, 12)
- Not verified: 3 (rows 6, 7, 13) plus Windows (row 14)
- Not met: 1 (row 10)

## What would be needed to accept M01

1. A real-book test for an existing imbalanced transaction and an orphan split (rows 6, 7).
2. Real-book rejection tests for mismatched transaction and account units (rows 4, 5).
3. A pre-save full logical-snapshot comparison against the reopened bytes, and an explicit pre-publication reopen in a native run (rows 1, 2, 12).
4. Native failure-injection run for publication failure and draft consumption (row 13).
5. Route payroll journals through `validate_posting` or an equivalent common boundary, or record payroll as a separate producer that is not accepted for M01 (row 10).
6. Windows gate evidence, or an explicit scope decision that M01 is Linux-only (row 14).

## Notes

- Native and controlled-engine results are reported separately above.
- The native gate results come from this worktree with the existing `.runtime/gnucash-build` under the main checkout. No build was rerun.

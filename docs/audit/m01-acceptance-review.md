# M01 acceptance review (strict native journals)

Date: 2026-12-18. Real-book re-review on branch m01-real-book (worktree /home/user/Aera-m01, based on c13831ed).
Prior review: 2026-12-18 on branch v1-engineering (worktree /home/user/Aera-eng, based on 4c4cac0e). Criteria source: MILESTONES.md row M01, plus the "First end-to-end acceptance fixture" section and FOUNDATION_PLAN.md (which has no separate M01 criteria).

## Verdict

**M01 is NOT accepted.** Every criterion except row 14 (Windows) now has real-book native evidence. Row 14 is not verified: this Linux machine cannot produce Windows gate evidence. M01 stays open until row 14 is closed on a Windows machine or the user makes an explicit Linux-only scope decision.

## What changed in this session

1. `tests/test_native_book.py` (new, 11 tests, native-gated). Each test works on a saved GnuCash book written by the native build. Bad states are created as follows:
   - Orphan split and mismatched transaction/account units: the GnuCash bindings mutate a saved book (`tests/native_book_mutator.py`) and save it. The worker's in-memory verdict is recorded, and the saved bytes are then reopened in a fresh worker.
   - Imbalanced transaction: CommitEdit balances an unbalanced transaction with an Imbalance account, so native code cannot store one. The test saves a balanced native book, then edits one split amount by one cent (value and quantity) inside the gzipped XML. This is a byte edit of native output, not a native-created state.
   - Dangling split reference (split account GUID absent from the file): a one-line byte edit of a native balanced book.
2. Worker change in `src/aera/_gnucash_worker.py`: `dangling_split_accounts()` checks the saved XML before GnuCash opens it, and `execute()` refuses non-create operations when it finds a dangling split. Finding: GnuCash's loader silently repairs a dangling split by creating an `Orphan-USD` account (confirmed with a native probe: the loaded book then passes `state()`). Before this change the worker accepted such a saved book, and a later post would have saved the repaired account. That is the silent repair criterion 9 forbids. The mutator applies the same pre-open check.
3. This review.

## Evidence used

| Ref | Evidence | Class |
|---|---|---|
| N1 | `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build` on m01-real-book, final run: **1131 passed, 311 subtests passed, exit 0** (GnuCash 5.17, Linux) | Native, real saved books |
| N0 | Same gate before the new tests and worker change, on the same HEAD: 1120 passed, 306 subtests passed, exit 0 | Native |
| P1 | `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q`, final run: **1107 passed, 24 skipped, 306 subtests passed, exit 0** | Pure, synthetic, controlled-engine; native tests skip |
| D1 | PROGRESS.md 2026-12-17 "Native GnuCash gate passing on Linux" | Narrative |

## Native tests added (tests/test_native_book.py, all pass in N1)

- `RealBookNegativeStateTests`
  - `test_existing_imbalanced_transaction_is_refused_in_saved_book`: control (balanced book accepted), then a one-cent edit refused with "A native transaction is unbalanced."
  - `test_orphan_split_is_refused_in_saved_book`: native detached account, refused in memory and in saved bytes.
  - `test_dangling_split_in_saved_book_is_refused_before_gnucash_repairs_it`.
  - `test_mismatched_transaction_unit_is_refused_in_saved_book`: EUR transaction.
  - `test_mismatched_account_unit_is_refused_in_saved_book`: EUR account commodity.
- `RealBookPublicationTests`
  - `test_presave_snapshot_matches_fresh_reopen_before_publication`: ordered calls (inspect, post, fresh-worker inspect of the exact candidate bytes, publish); exact equality of book view, details, payload bytes and transaction id.
  - `test_saved_bytes_reopen_in_a_fresh_worker_with_the_same_snapshot`.
  - `test_invalid_postings_leave_saved_bytes_and_accounts_unchanged`: imbalance, precision, unknown account, invalid date, other company. File state equal, account set equal, no Imbalance account.
  - `test_locked_period_leaves_saved_bytes_unchanged`.
- `RealBookFailureInjectionTests`
  - `test_failure_after_write_before_publication_keeps_file_and_draft`: failure raised at the receipt INSERT, after the native post, the company-state UPDATE and the audit INSERT. File SHA-256, snapshot, draft, audit events and receipts unchanged.
  - `test_same_post_without_injection_publishes_and_consumes_draft`: control.

## Criteria

| # | Criterion (MILESTONES.md M01) | Status | Evidence and gap |
|---|---|---|---|
| 1 | Exact valid posting saves and reopens in a second isolated native process before publication | **Met (real book)** | `test_presave_snapshot_matches_fresh_reopen_before_publication` (operation order, fresh-process reopen of the candidate bytes). |
| 2 | Matches the pre-save logical snapshot (dates, commodity identity, GUIDs, values, amounts, balances, no unexpected accounts) | **Met (real book)** | Same test: exact equality of candidate and reopened `details` and `book`; account set equals the template set; published bytes equal the candidate. |
| 3 | Initial fixtures require CURRENCY/USD, fraction 100, effective SCU 100 including ROOT | **Met** | Real book passes `state()` in every real-book test. |
| 4 | Mismatched transaction units rejected | **Met (real book)** | `test_mismatched_transaction_unit_is_refused_in_saved_book`. |
| 5 | Mismatched account units rejected | **Met (real book)** | `test_mismatched_account_unit_is_refused_in_saved_book`. |
| 6 | Existing imbalance rejected | **Met (real book, byte-edited amount)** | `test_existing_imbalanced_transaction_is_refused_in_saved_book`. The imbalance is a one-cent edit in the native-saved XML because native CommitEdit balances it. |
| 7 | Orphan splits rejected | **Met (real book)** | `test_orphan_split_is_refused_in_saved_book` and `test_dangling_split_in_saved_book_is_refused_before_gnucash_repairs_it`. The dangling case needed the worker change above. |
| 8 | Invalid balance, precision, date, account, company or period inputs leave authoritative bytes unchanged | **Met (real book)** | `test_invalid_postings_leave_saved_bytes_and_accounts_unchanged` (balance, precision, account, date, company); `test_locked_period_leaves_saved_bytes_unchanged` (period). |
| 9 | No silent repair accounts or splits | **Met (real book)** | Rejected postings add no account and no Imbalance account (test above). Dangling splits are refused before GnuCash's load-time `Orphan-USD` repair (new check). |
| 10 | All producers share the same boundary | **Met (code)** | Unchanged from the prior review. |
| 11 | Multicurrency and lots need explicit fixtures | **Met as rejection** | Unchanged. Out of scope for M01. |
| 12 | First end-to-end fixture: create, post, save, end worker, reopen exact bytes in a fresh worker, compare logical snapshot | **Met (real book)** | Create and post each run in their own worker process, which ends before the next. The presave test compares the candidate snapshot with the fresh-worker reopen. |
| 13 | Failure injection (publication failures, invalid new entries) keeps saved snapshot, receipts and consumed draft consistent | **Met (real book, publication injection)** | `test_failure_after_write_before_publication_keeps_file_and_draft` and its control. Invalid-entry rejection is covered by row 8. |
| 14 | Windows toolchain | **Not verified** | Gate passes on Linux only. Needs a Windows machine. |

## Counts

- Met: 13 (rows 1 to 13; rows 3, 10 and 11 as before)
- Not verified: 1 (row 14, Windows)
- Not met: 0

## What is still needed to accept M01

1. Row 14: Windows gate evidence, or an explicit user decision that M01 is Linux-only. This cannot be closed in code on this machine.

## Notes

- Native and default counts are reported separately above.
- Rows 6 and 7 partly use byte edits of native output (see the table). A native-created imbalance is impossible because CommitEdit balances it. The byte edit is documented in the test module.
- The GnuCash load-time repair of dangling splits is upstream behavior. The worker now refuses such files before opening them.

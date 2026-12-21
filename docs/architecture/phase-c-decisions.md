# Phase C owner decisions (2026-12-21)

The owner answered all six Phase C questions on 2026-12-21. Each decision below is
final for v1. Code that already does what the decision says was not changed.

## 1. M01 acceptance wording — accepted

Accepted wording:

> M01 accepted on 2026-12-21 for one CURRENCY/USD company with commodity fraction 100
> and effective account SCU 100 including ROOT, one user, one process at a time, on
> Linux (Ubuntu 24.04, GnuCash 5.17 uninstalled build) and Windows (windows-latest,
> bundled GnuCash 5.17 engine). Multicurrency and lots are out of scope and need
> separate fixtures. Evidence: `evidence/windows-native-gate.json`,
> `evidence/windows-exe-selfcheck.json`, `evidence/phase-b-tests.json`.

Supporting runs (all exit 0, runner windows-latest, image win25-vs2026):

- `windows-native-gate` run 50825728248: 1412 passed, 0 skipped, 362 subtests passed;
  full suite with `AERA_RUN_NATIVE=1` against the built GnuCash 5.17 engine.
- `windows-exe-selfcheck` run 50830024824: 9/9 checks; the bundled `Aera.exe` creates,
  posts to, saves and reopens a synthetic company with its bundled engine.
- `phase-b-tests` run 50857489925 (main tree 092cddb): 1451 passed, 0 skipped, 412
  subtests passed; default suite plus the native gate with the bundled engine.

The first end-to-end acceptance fixture is `tests/test_native.py`: create a book, post
a balanced entry, save, reopen the exact bytes in a separate process, check balances,
and check that an invalid post leaves the native book unchanged.

## 2. Old-deposit correction format — keep the counter-journal and its own record

A legacy net-basis deposit is corrected by reverse and re-record
(`src/aera/deposit_correction.py`). The old deposit row is never rewritten. The ledger
reversal is a counter-journal posted under the correction command ID. A record in the
`deposit_corrections` records group carries the reason, actor, old and new deposit IDs
and native transaction IDs. It is not added to the hash-chained audit log (which
accepts edit and delete of posted transactions only). This format stays. The gap is
documented in `docs/architecture/v1-missing.md`.

## 3. Audit back-dating for same-day changes — keep the real save clock

Audit entries carry the real save time (UTC). Statements and the banking warning use
the saved reconciliation time (`reconciled_at`) when it exists, so a change made later
on the same day as a reconciliation is listed in the next statement. Older
reconciliations saved without a time compare by date only: a change made later on that
same day is not listed for them. The review text now says so explicitly when the last
reconciliation has no saved time. No back-dating by transaction date is added.

## 4. Check printer layout — net pay as one voucher line

A payroll check voucher carries one line, "Net pay to employee", for the net amount.
The pay stub shows the full earnings and deductions breakdown. The check system keeps
its rule that voucher lines are positive and sum to the check amount. No change.

## 5. Five parked no-wage-tax states — confirmed from primary sources

Alaska, New Hampshire, Tennessee, Washington and Wyoming were confirmed from state
primary sources on 2026-12-21 and moved to `NO_WAGE_TAX_CONFIRMED_SOURCES`. See
`evidence/no-wage-state-sources-2026.json`. Washington's Department of Revenue page
states a new 9.9% income tax from Jan. 1, 2028 over $1 million of adjusted gross
income, so the source needs a new read before tax year 2028. Merged on branch
`phase-c/parked-states` (PR #19).

## 6. Sales-tax footnotes (a), (b), (c) — left unapplied

The footnote text and the source of the user-supplied 51-row state sales-tax table are
not in the repository. Base state rates only stay in use, and every result keeps the
"base state rate only" notice. Local rates and the footnotes are not applied. The
roadmap item is closed as decided.

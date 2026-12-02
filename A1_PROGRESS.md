# A1 financial features — cycle 3
Parent: 1eb07dda1ad05fe09e706f2e691ba29a04255aeb (cycle 2); recovered SlowBooks + Aera base e54fd31044f106c6f4d38bb81ebf16ee567410c6; upstream 9b7ae33a87ba53f60f84426cc2724f3b99b56637.

## Implemented
- Integrated the latest hash-verified cycle-2 XLSX follow-up, including P&L workbook download, precision handling, CSV parity, stable selected-year filenames and export metadata.
- Added selected nonconsecutive calendar year-end Balance Sheet columns with independent as-of balances, computed equity line identity, per-date cash/accrual selection and basis notes.
- Reused the native _bs_period and existing _bs_layout/family_rows. No summation of stocks, no duplicate posting engine, no persistence changes or migration.
- Added existing report modal control, saved report parameters, individual account drill links and CSV/PDF/print/XLSX routes. PDF section grids paginate by the existing column cap. Excel works for single-date, prior-year and selected-date balance sheets.
- Retained four HTTP/database acceptance tests and six workbook regressions.

## Verified
On P: five new standalone balance comparison tests passed; exact extracted balance_sheet route with real family_rows and synthetic period callbacks passed for both bases; exact CSV and PDF-section contracts passed; Node selected-year balance UI contract passed. Cumulative previous P&L UI and new balance UI probes also passed. All candidate source edit anchors and Python AST/Node syntax checked. In the temporary environment: 12 workbook unit tests passed (six P&L regressions, six new Balance Sheet cases); tested workbook source SHA256 922c7cfe8d50afb6095008fed4c41c3122e31b2c21861081f28f98da80963103 matches P: candidate. These checks are not a real database or browser run.

## Remaining
Full HTTP/DB/PDF rendering/browser/desktop tests pending: existing test runtime lacks pytest, FastAPI, SQLAlchemy and openpyxl. No whole milestone marked accepted. No shared migration or central integration. Individual BS drill links use the native fiscal-year opening balance + movements, not a cross-date total. Loan, mileage and improvements recovery still outstanding. Other agents' workspaces untouched. No push or release.

---

# A1 financial features — cycle 4
Independent recovery base: e54fd31044f106c6f4d38bb81ebf16ee567410c6.
Recovery commit: c6796862d635efc04c8c3f2019b76e6839d9b2a5, tree e9fbe1fbda7a958d7850115fbc4935b8ee4d72ba.
Recovered original archive from Library; 75 file hashes and all four historical patch trees matched. Selectively applied loan, mileage, fixed asset evidence patches (0010-0012) without A2 IIF patch or shared PROGRESS.md.
New: native loan schedules UI/API, exact Decimal fixed and variable APR, simple actual/365 and compound equivalent rates, repayment cadence, extra principal, fees, escrow, explicit balloon, current and later principal forecasts, CSV. No ledger posting by planner. Recovered loan posting validation hardened against subcent and binary float input.
Fresh tests: 39 asset, 25 mileage, 57 selected loan posting, 23 planning/precision, 25 Node = 169 passed. Full role tests and Stripe-dependent settings test excluded, final concurrency rerun timed out. Test environment: disposable temporary source and synthetic migrated SQLite. No production data, push or release.
Cycle 3 source package remains preserved; its local commit f1fba457503eeb705daffaf5ef2e35e63b513a68 failed only the recorded whitespace check on tests/test_a1_balance_workbook.py. Repair and integrate separately. See import receipt for verified P: ref; no claim before receipt.

## Final supplementary verification
The previously timed-out combined concurrency rerun was split from the posting suite: all six recovered SQLite concurrency cases passed in 1.13 seconds. Completed focused total: 175 tests (169 plus six concurrency). Six separate migration-integrity checks also passed, verifying 121 preexisting tables, ORM schema agreement, empty downgrade/re-upgrade, refusal of populated downgrade, and SQLite integrity.
Pack import returned pack 20572db5bd879649c711ef5b058d5ca92e7ed996. The imported commit tree independently resolves to e9fbe1fbda7a958d7850115fbc4935b8ee4d72ba; feature ref verification is recorded separately.

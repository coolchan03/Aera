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

---

# A1 financial features - cycle 5

## Reused foundation and cumulative state

- SlowBooks 2.32.0, recovered Aera base e54fd31044f106c6f4d38bb81ebf16ee567410c6.
- Reused the cycle-4 loan, mileage and asset recovery branch at c6796862d635efc04c8c3f2019b76e6839d9b2a5 (tree e9fbe1fbda7a958d7850115fbc4935b8ee4d72ba).
- The prior P: cumulative reporting and recovery merge was confirmed at 80ca2c8655520e61c7d60353c6b86f7e6c002807. This feature branch changes loan files and small shared registration points, not reporting code. An isolated cumulative merge is needed to retain both histories.

## Implemented

- Saved company-local loan profiles with lender, optional original principal and commencement date, forecast balance date, exact Decimal terms, notes and optional dedicated liability account.
- Immutable revision history and archive/reactivate workflows. Expected revision prevents lost updates. Unique UUID retries and unique active account claims prevent duplicates. Account identities are checked against the live chart before use.
- Historical schedule regeneration with saved calculation-format identifier and SHA-256 forecast fingerprint; changed calculation is explicitly flagged. Reuses the existing amortization planner rather than maintaining a new ledger.
- Lender statement checks preserve the independent stated principal, as-of accrual GL principal, count of ledger lines, source reference, note, operator and revision. Reopening a check compares the historical observation with a current GL reading and reports changes. Neither check nor forecast posts a journal.
- Optional conservative A2 bank-payment proposal: current profile/revision, forecast fingerprint, unmatched withdrawal, exact due date and cash amount, exact prior-day ledger principal, and absence of same-day liability movements. Proposal always requires human lender verification; it is not a bank match or posting instruction.
- Native page controls for profile list/load, create, revise, archive/reactivate, read-only saved schedule view, CSV output, statement comparison and history. Guard stale company/route replies and disable controls while requests are in progress.

## Verification

73 Python tests passed, including previous loan calculations/precision, saved profile API, independent SQLite concurrent sessions, company isolation and the additive migration test. 26 Node tests passed, including seven new profile and UI-state contracts and prior planner/payment-review regressions. Three Chromium page cases skipped because the runner administrator blocked browser navigation. Python tests use actual FastAPI routes and disposable SQLite companies, not a mocked accounting ledger. The route-only harness excludes the upstream authentication middleware because full-app dependencies are incomplete; full authenticated, encrypted-company, PostgreSQL, packaged desktop and real browser verification remain required. Existing ledger row preservation and nonposting behavior were asserted.

Migration a84c5d62f9a7 creates three additive tables after a83c4d51f8e6. Empty downgrade/re-upgrade succeeds; a populated downgrade refuses without deleting saved evidence. Coordinate the chain with Codex; never migrate production data during recovery. No other agent workspace or production company data was modified.

---

# A1 development cycle 6 — reviewed book fixed-asset workflows

Base feature commit: `0fcaf64a3895a847075fb99d76c4f2debbc3e0b2` (cycle 5). Its verified P: cumulative counterpart is `41b61ec19e338ca2fe83dc39ac13e04c2966cc19`. This cycle changes only the existing fixed-asset feature, additive migration, tests and A1 documentation.

## Delivered

- Explicit book-depreciable/nondepreciable asset types. The additive migration defaults existing types to depreciable, preserving their behavior. Existing used types cannot have their classification flipped; a new category is required. Nondepreciable assets skip book charges and may be retired without depreciation-account mappings.
- Native book depreciation preview with exact-cent amounts, current register and linked-journal evidence, and a review digest. The user-facing posting form requires review; legacy callers retain the optional token for compatibility. Posting rechecks evidence, mappings, closing dates and the token under native write/row locks. A cutoff behind a linked charge, unsupported accumulated depreciation or incompatible journal evidence blocks overlapping charges.
- Disposal preview, zero-proceeds retirement and optional final book depreciation. The user can review proceeds, carrying value and gain/loss. Any final depreciation and disposal journals post atomically, with rollback on failure. The existing API's no-catch-up default remains for compatibility; the new depreciable-asset UI selects catch-up by default. The native gain/loss account is checked for collisions rather than silently reusing an unrelated account.
- Book history displays linked acquisition, opening balance, depreciation and disposal journals, separates opening from actually posted annual depreciation, and exposes voided or incompatible source evidence. JSON export and journal drill-down are available. Historical amounts are not fabricated from the current rate.
- Read-only forward book depreciation forecast for monthly, quarterly or annual runs, up to 120 scheduled cutoffs. Uses the native calculation on an in-memory copy of the current register, including salvage caps and cadence effects. Annual totals, per-run carrying values and JSON export; no journals or tax records are created.
- Register-to-accrual-GL reconciliation, shared account mappings grouped once, disposed assets excluded from current carrying value, unavailable balances and account conflicts reported explicitly. This is a current-register/all-posted-dates control, including future-dated journals, not historical as-of reconciliation or proof of individual assets.
- Exact-cent input boundaries for API/CSV; nonfinite, overprecision and out-of-range import amounts refused independently, preserving valid neighboring rows. Source identity distinguishes asset opening journals from unrelated opening-balance entries.

## Verification

Final focused verification in the temporary isolated source copy, using real native routes, migrated synthetic SQLite companies, real journal writer, and request-scoped database sessions:

| Suite | Passed |
| --- | ---: |
| Asset workflow, legacy fixed-assets and tax-evidence tests | 80 |
| Classification migration and two competing-request tests | 3 |
| Legacy acquisition, service dates and import regressions | 24 |
| JavaScript review/forecast contracts and original service-date test | 11 |
| Total | 118 |

There were no failures in the final isolated runs. An earlier combined run timed out; the migration/concurrency suite was subsequently rerun separately and passed. The legacy harness adapted only fixture imports/source path and mounted the actual additional routers, avoiding unavailable full-app Stripe dependencies. The browser tests are Node VM contract tests, not a live browser. The migration test verifies all preexisting row data, foreign keys, schema alignment for the changed table, empty downgrade and refusal to downgrade populated nondepreciable evidence. Concurrency tests use two independent requests/connections against a file-backed migrated database.

## Remaining

No statutory federal or state tax depreciation, MACRS, recapture, automatic improvement-basis allocation or Taxora transfer is introduced here. Existing tax workpapers remain independent. Native whole-calendar-month straight-line/declining-balance policies remain unchanged; forecasts are sensitive to selected run dates. A legacy unlinked purchase remains a review warning, not invented evidence or an automatic posting refusal. Changing historical mappings may require manual ledger review; no automated remediation. Full authenticated app, actual browser, PostgreSQL, encryption and desktop verification remain outstanding. No production data changed, no central release or integration, no other agent workspace changes.

---

# A1 financial features — cycle 7

## Base and ownership

Feature base: `f77fab87ecf563fabf72b6cb495bcf389943d958` (tree `7ebcdfa6033d4af09549ef16c4264237dfff0714`). This is the recovered cycle 6 asset/loan/mileage feature history on SlowBooks Pro 2026 v2.32.0. P: cumulative cycle 6 verified as `ed4b53d020d70e998de86510a5686da367653321`, tree `29ced8a87dacb93f6d03aeea8e485b0d4b7930cc`. The temporary branch deliberately starts from the verified feature history because the reporting merge exists on P: only. Retain the cumulative reporting history with a native three-way merge; the shared `app/routes/reports/financial.py` requires overlap verification. No changes to another agent's workspace, production books, or shared database migrations.

## Implemented

- Native Financial analysis page with common-size P&L and balance sheet, arbitrary distinct nonconsecutive calendar-year columns (up to twelve), explicit period/as-of dates, native cash/accrual readings, optional P&L adjusting exclusion, current ratio and liabilities/assets. Percentages use total income including other income or total assets. Nonpositive denominators are unavailable, not zero or fabricated. Each year-end balance sheet retains all earlier ledger activity. Rows carry stable account identities and full account paths; the common-size view is a flat list within native statement sections, not a new configurable tree designer.
- Exact-cent reading option in existing `_totals_by_account`, `_pl_period`, `_bs_period` and `bs_group_totals`; same ledger filters and basis rules, integer-cent grouped sums for SQLite (explicit overflow refusal), native decimal sums for PostgreSQL. Existing routes retain float-shaped responses. No new ledger/posting engine. The new analysis JSON serializes monetary and percentage values as exact decimal strings.
- Existing budget table drives monthly, elapsed-quarter and YTD favorable variance; full quarter/year budget and remaining-plan outlook. A user-selected actual-through month determines cutoff. Missing included account-month budgets stay null; only explicit zero represents zero. Partial quarter variance compares the same elapsed months. Forecast uses actuals plus remaining budget, not a forecast of cash receipts/disbursements. Plans have no stored cash/accrual designation; choose the basis matching the plan.
- Budget grid preserves zero, sends decimal text, validates whole batches and requires explicit amounts, refuses duplicates/non-P&L accounts. Stale company/navigation grids cannot save. A separate Populate Missing Budgets modal previews earlier explicit budgets or completed-year native actuals, optional exact percentage adjustment, inactive accounts skipped, explicit zeros preserved, existing target cells never overwritten. A deterministic review checksum protects against changed inputs/source/target, unique key and transaction rollback prevent competing fill-only writes. No ledger changes. Existing legacy accrual variance dialog remains available and clearly described; use Analyze Budget for basis-aware favorable variance and unknown plans. Ordinary grid blank cells leave previously saved plans unchanged.
- Native CSV, Excel, print and paginated PDF exports from identical report rows/filters; resolved basis preserved in UI. Excel stores amounts beyond fifteen significant digits as exact text with a note, and forces labels/account codes to text. Unknown or duplicated query filters fail closed for all report outputs. Export reruns against current books, not an immutable snapshot.

## Verification

Temporary source restored from original recovery archive, verified Git object packs through cycle 6. Actual migrated disposable SQLite books through `a85d6e73f0b8`. Route-only FastAPI harness mounts production report, budget, journal, invoice, payment, estimate, purchase order, account, settings and class routers; overrides company session with disposable databases. Optional Stripe SDK absent: harness loads the actual provider-independent clearing module without booting online-provider registry. No ledger calculations or manual receipt path stubbed. Actual PDF generated and parsed in a focused case. No production data.

- 68 new focused Python API/DB/export/concurrency tests passed, including independent exact-cent expectations, genuine invoice and partial payment basis difference, estimates and purchase orders excluded, quarter/annual completeness, prior-plan and actual seed, stale review, competing inserts, real PDF, CSV, XLSX, print, and unknown/duplicate filters.
- 18 new JavaScript VM tests passed, including exact display, stale response/company/navigation, filtered export, zero/blank grid, reviewed seed and duplicate save prevention.
- 65 selected upstream legacy Python cases passed: existing budgets and print, cash-basis reporting, detail-type P&L/BS, retained earnings, and rounding. One full-auth budget role test not run; test harness copy excludes `app.main` and adjusts repository path for static source tests. One existing Pydantic enum serialization warning in a legacy test; no new failure.
- Full authenticated application, real-browser, Windows desktop, PostgreSQL, encrypted-company and cumulative runtime testing remain pending. No entire milestone marked accepted. No migration introduced. No new external dependency; openpyxl, WeasyPrint and pypdf are already upstream dependencies (pypdf is development-only).

Remaining: generalized safe formula designer, additional financial ratios/dimensions, saved analysis configurations and immutable report snapshots, explicit removal of existing budget cells, dedicated cash-flow forecasting with timing assumptions, broader asset/vehicle Taxora exchange. No invented industry comparisons or automatic tax depreciation.

---

# Aera A1 cycle 8 — cash forecasting and reusable analysis

Base feature commit: `debb21de86fc320a3a220b0303b2af91bb8e98f3`. Prior cumulative branch independently verified on P: `b93002a7db498c43a0c9e8e63f1f87a72394eabd`. Code implemented in isolated temporary recovery worktree because the Windows runtime previously lacked application/test dependencies. The source commit and recovery pack must be imported into the P: A1 repository; verification receipts are separate from this document.

## Changes

1. Nonposting weekly cash forecast from actual dated accrual-ledger bank balances, native receivables/payables and same-party credit/prepayment offsets; 1–26 weeks. Source-control reconciliation blocks misleading net/ending balances and cash-floor results when the source evidence does not tie. Separates initial actual cash from subsequent projected cash. Parent-billed customers remain together. Excludes estimates, purchase orders and later posted activity from historical cutoff. Reports booked home-currency amounts, deferred obligations, remaining credits, and later-posting counts. Weekly ending cash is not intraperiod liquidity.
2. Explicit collection and payment delays, recurring weekly receipts/payments, minimum cash floor, and up to 16 dated movements (payroll, taxes, debt, capital, owner cash, operations or other). No assumed unbooked future activity. Decimal strings and exact cents; forecast never posts a payment or a journal. Summary and per-party detail.
3. Native export parity, bank and control evidence in all output formats, source documents in detail JSON/CSV/XLSX. Actual PDF generation tested including a 26-week landscape scenario. Exported formulas are guarded; exact large numbers beyond Excel precision remain textual. Named journal items identify source type/date without invented document IDs.
4. Native company-local saved filters for all financial analysis types (common-size P&L/BS, budget outlook, cash forecast). Validates saved filters with the same native calculation, fixes resolved accounting basis, and never caches figures. Opens from the Report Center by ID, preserves dates and assumptions, reruns current books; no template data in navigation hash. Context-guarded saves and loads.

## Verification and limitations

Final receipts are generated after the last complete supported rerun. Early forecast tests (35, then 54, then 56) passed after disposable fixture adjustments for imported irregular control records; later a real foreign-currency/credit-memo case passed. The combined suite found a real export compatibility regression (a legacy workbook fixture omits `kind`); fixed by checking the optional report kind, isolated retest passed. The prior authenticated role-only budget-print case could not exercise `/api/tokens` in the route-only harness; excluded from the final supported run. The upstream application auth test is still required. Existing route-only tests do not establish production role security. Actual browser/desktop, PostgreSQL, encrypted companies, full cumulative runtime and final central acceptance remain open. No new database migration. No real-company ledger altered, no other workspace modified, no release pushed.

Final supported Python rerun: **213 passed, 1 deselected** in 94.24 seconds (57 cash forecast cases, 16 saved analysis cases, 68 prior analysis cases, 72 legacy cases including native dated aging and saved-report CRUD). JavaScript: **29 passed**, 0 failed. A single known full-authentication role test was excluded after the route-only harness returned 404 for `/api/tokens`. The fixed workbook compatibility case passed the complete supported rerun. Native real PDF generation succeeded, including a 26-week scenario. An App router probe confirmed `#/financial-analysis?saved_id=42` invokes the intended page with that ID. No claim of complete product acceptance.

# A1 cycle 3 integration
Base parent: 1eb07dda1ad05fe09e706f2e691ba29a04255aeb. Feature ref: refs/heads/a1/cycle3-balance-reporting.
This cumulative commit contains the selected-year P&L parent and latest XLSX follow-up plus selected year-end Balance Sheet API/UI/export.
No migrations, no new dependencies: openpyxl is already pinned by upstream. No changes to foundation registration or another agent's active workspace.
API: GET /api/reports/balance-sheet?years=2025,2022,2024&basis=accrual (preserves requested order). When years is specified, as_of_date is superseded; compare=prior_year is rejected. Response columns and rows use separate as-of snapshots; no total across years. CSV/PDF/print and XLSX receive identical filters; XLSX ordinary/prior-year BS also supported. Use existing normal endpoint unchanged if years absent. Prior-year computed equity naming remains consistent.
Codex: integrate only after checking the feature ref/receipt and running tests against a complete dependency environment. Run tests/test_a1_balance_columns.py, tests/test_a1_balance_year_ends_api.py, tests/test_a1_balance_workbook.py, tests/test_a1_report_workbook.py, tests/test_a1_xlsx_api.py, tests/test_a1_selected_years.py plus existing reporting and cash-basis suites and browser tests. Node probes tests/js/a1_balance_year_ends.test.cjs and tests/js/a1_selected_years.test.cjs take reports.js path. Re-run native startup and actual print/PDF rendering. Review shared bank_register adjusting filter with A2 (from parent).
See A1_ACCEPTANCE.json and A1_PROGRESS.md for limitations. Do not apply previous XLSX patch again on this commit. Working checkout is incomplete; feature ref avoids the active checkout index and another agent's workspace.

---

# A1 cycle 4 integration
Import the hash-verified incremental pack into the isolated A1 repository against e54fd31044f106c6f4d38bb81ebf16ee567410c6. Expected ref refs/heads/a1/cycle4-financial-recovery, commit c6796862d635efc04c8c3f2019b76e6839d9b2a5.
Pack SHA256 74868094221a9964b02e1ac053e29b5c215b27a3da71aec0c638e7e2c48912c6. See A1-cycle4-commit-receipt.json for actual verification.
This branch is based on the same recovered base as the reporting branch, not a replacement. Merge only A1 changes after cycle3 whitespace fix. Codex/A2/A3 review app/main.py, models/__init__.py, index.html, app.js, fast_rack.js, banking.py, bank_matching.py, banking.js, api.js. Do not overwrite other active agent work.
Additive migration a82b3c40e7d5 (vehicle mileage) then a83c4d51f8e6 (fixed-asset tax evidence) after a81b2f39d6c4. Coordinate with Codex; no real company migration. No migration for loan planner itself.
API POST /api/loan-planning/preview nonposting. Existing bank review remains authoritative; exact payment amounts are decimal strings or whole integers, not floats. Tax evidence/vehicle reports are provisional, not a complete Taxora exchange. No external dependency additions.
Run full authenticated app, role tests, concurrency, PDF/browser/desktop and encrypted/company migration tests in complete runtime before release. Original license preserved.

---

# A1 cycle 5 - integration contract

Feature work is based on c6796862d635efc04c8c3f2019b76e6839d9b2a5, the exact recovered A1 loan branch; retain the prior reporting merge 80ca2c8655520e61c7d60353c6b86f7e6c002807 as well. Check the verified commit receipts before combining, and compare all changed paths against the current Codex foundation. Changes to app/models/__init__.py, app/static/js/app.js, fast_rack.js and index.html are narrowly scoped shared registration/navigation changes; Codex reviews these and migration a84c5d62f9a7 (parent a83c4d51f8e6). No main-router registration is needed because loan_planning is already mounted. Resolve migration heads centrally; do not replace A2/A3 work or upstream notices.

## Saved planning API (`/api/loan-planning`)

- GET `/principal-accounts`: eligible dedicated liability accounts, with active claim identifier. One active profile per account; must be an active non-bank, non-control leaf account with known creation date. The operator explicitly confirms it is dedicated. Unlinked profiles can be planned but cannot compare lender statements.
- GET `/profiles?include_archived=true&limit=50&offset=0`: paginated current profile summaries. POST `/profiles` accepts `record_id` UUID, metadata and existing planner `terms` with decimal-string money/rates. Retrying the same canonical creation request returns the original revision if unchanged; conflicting UUID or account is refused.
- GET `/profiles/{id}`: current metadata and terms. PUT `/profiles/{id}` accepts terms and metadata, expected `revision`, reason; creates a new revision (including reactivation). POST `/profiles/{id}/archive` accepts expected `revision` and reason; releases the account claim while preserving evidence. Stale changes are 409; no delete route.
- GET `/profiles/{id}/revisions`, `/revisions/{revision}`, `/schedule?revision=N`: historical inputs and regenerated forecast. Recalculation must match the saved format and SHA-256 forecast fingerprint; disagreement is prominently flagged. The original inputs and fingerprint are immutable, not a frozen copy of all previously calculated rows.
- POST `/profiles/{id}/statement-checks` accepts `record_id`, expected `revision`, `statement_date`, decimal-string `lender_principal`, `reference` and `note`. Dated native accrual GL natural liability balance is compared, never cached Account.balance. Observations and references are historical. GET `/statement-checks` lists evidence; GET `/statement-checks/{check_id}` recomputes current dated ledger balance/count only if the original account identity and active claim remain valid. Matching zero without activity is not a match; ledger drift is visible. This is not a reconciliation certification, source attachment store or adjusting journal.

## A2 consumer: advisory proposal only

POST `/profiles/{id}/bank-payment-proposal` accepts `{"revision": 1, "period": 1, "statement_line_id": 42}`. Response `format=aera.loan-allocation-proposal.v1`, `requires_lender_review=true`, `ledger_posted=false`, `forecast_only=true`. A `candidate` includes bank account, statement date, payment amount, dedicated principal account and proposed principal, interest, fee and escrow components. Values are decimal strings. A `needs_review` has `proposal=null` and reasons; matched/stale rows are refused. Eligibility requires matching forecast fingerprint, active dedicated account, exact modeled due date and withdrawal, matching prior-day GL principal with actual ledger activity, no same-day liability account movement. A2 must recheck row identity, match/duplicate state and lender documentation and select expense/escrow accounts through the existing native review before any posting. This endpoint does not reserve the row, approve a match or guarantee the forecast equals the lender statement. Do not directly submit the partial proposal to a posting route. UI adoption remains A2's integration responsibility.

## Persistence and roles

Three company-local tables only; no new ledger, balance field or financial transaction. No new external packages. Existing admin/bookkeeper permissions allow writes; accountant/read-only roles can use GET routes to view/regenerate saved evidence. Existing middleware must enforce these rules; do not weaken authentication. Concurrent SQLite writes use the native write lock plus expected revision and unique constraints. Postgres locking is implemented but not runtime-verified. Migration downgrade refuses populated evidence and recommends restoring the pre-migration backup.

Run the focused Python, Node and migration tests listed in A1_PROGRESS.md, then full upstream app/role tests, actual browser, desktop and company isolation/backup/encryption checks in a complete environment. Prior-cycle integration records remain applicable. Release acceptance remains false.

---

# A1 cycle 6 integration handoff

Apply only to A1's cycle-5 feature commit `0fcaf64a3895a847075fb99d76c4f2debbc3e0b2` or merge that feature history into the verified prior cumulative `41b61ec19e338ca2fe83dc39ac13e04c2966cc19`. Retain prior reporting and loan work. Do not replace the central repository or another agent's branch. Review the shared migration chain before a central merge; `a85d6e73f0b8` depends on `a84c5d62f9a7` (saved loan profiles). No router, main-app, security or shared accounting writer edits are needed. The existing fixed-asset router and JavaScript page are extended in place.

## Contracts

- `POST /api/fixed-assets/run-depreciation/preview`: same input run date as native posting; exact amounts, reasons, history warnings/blockers and digest. Posting endpoint accepts optional `expected_preview_token`; new UI requires it, with 409 on changed evidence. Old native response preserved.
- `POST /api/fixed-assets/{id}/dispose/preview`: disposal date, decimal proceeds, nullable deposit account (required for positive proceeds), `catch_up_depreciation` (default false for backward compatibility). `POST .../dispose` accepts same fields and optional `expected_preview_token`; returns existing transaction/gain-loss fields plus final book depreciation and carrying value. One native transaction covers final charge and disposal.
- `GET /api/fixed-assets/{id}/book-history`: exact decimal strings and journal-backed annual evidence, explicit missing or incompatible evidence. This is not tax history.
- `GET /api/fixed-assets/{id}/book-projection?first_run_date=YYYY-MM-DD&frequency=monthly&periods=12`: frequency monthly/quarterly/annual, 1–120 runs, current register only, no writes. Reuses the prior loan planner's pure date-anchor helper, not its financial formula.
- `GET /api/fixed-assets/reports/book-reconciliation`: accrual GL, all posted dates, current active register. Exact money strings. Missing/ambiguous mappings are explicit, not false zero balances.
- Asset type create/update adds `book_depreciable`, default true; existing types with assets cannot be reclassified in place. A migration downgrade refuses to discard an explicit false classification. All separate federal/state tax evidence endpoints stay unchanged.

## Verification steps in a complete development environment

Run `python -m pytest -q tests/test_a1_asset_book_workflows.py tests/test_fixed_assets.py tests/test_asset_tax_evidence.py`, then `python -m pytest -q tests/test_a1_asset_book_migration.py tests/test_a1_asset_book_concurrency.py`, then `python -m pytest -q tests/test_fixed_asset_acquisition.py tests/test_asset_service_dates.py tests/test_asset_service_date_imports.py`. Run `node --check app/static/js/fixed_assets.js` and `node --test tests/js/a1_asset_book_workflows.test.cjs tests/js/asset_service_dates.test.cjs`. The focused fallback ran the same test bodies using a route-only harness; package logs record final runs. Full app auth, browser navigation, PostgreSQL, encrypted-company migration and desktop release remain central acceptance requirements. Coordinate migration ordering with Codex/A2/A3, keep tax workpapers separate, and never migrate real company files for verification. Original native monthly depreciation convention and prior license preserved.

---

# A1 cycle 7 integration notes

Use feature parent `f77fab87ecf563fabf72b6cb495bcf389943d958`, previously verified on P:. Cumulative cycle 6 ref `a1/cycle6-cumulative` at `ed4b53d020d70e998de86510a5686da367653321` contains the earlier reporting feature. Do not replace it: merge this cycle's feature branch into the cumulative history with `git merge-tree --write-tree <cumulative> <feature>` (no working checkout required). `financial.py` is intentionally shared with the earlier A1 report extensions: this patch adds optional exact amounts to the native period readers, not the earlier selected-year route or export changes. Verify merged functions preserve both edits. All other paths should merge without conflict, subject to exact Git tree comparison. Copy current cycle acceptance/progress/integration records into cumulative tracking files without discarding history. Coordinate main router registration/nav with Codex before central integration.

## Production paths and API

- `app/routes/reports/analysis.py`, `app/services/a1_financial_analysis.py`, `app/services/a1_analysis_exports.py`: native `/api/reports/analysis/{kind}` where kind is `common-size-pl`, `common-size-bs`, or `budget-outlook`; `/csv`, `/xlsx`, `/pdf`, `/print` share the same validated request filters. Use `years=2024,2022` or explicit statement dates; budgets `year=2024&through_month=2&view=quarterly&basis=accrual`. JSON numeric cells are strings, or null for unavailable. Existing `/api/reports/profit-loss` and balance sheet contracts remain unchanged. Native print registration automatically adds the print pages.
- `app/routes/reports/financial.py`, `app/services/statement_layout.py`: opt-in `exact_amounts=True`; SQLite grouped integer cents, native decimal on PostgreSQL; native basis and adjusting filters unchanged. Exact mode is internal only, not a public filter.
- `app/routes/budgets.py`, `app/schemas/budgets.py`, `app/services/a1_budget_seed.py`: existing budget table; stricter valid account/year/month/amount and atomic bulk writes. Explicit amount now required. `POST /api/budgets/seed/preview` returns proposed rows and review_token; `POST /api/budgets/seed/apply` requires same inputs plus token, inserts missing cells only. Source budget or actuals; source and target distinct; actual source must be a completed calendar year. Growth adjustment -100 to +1000 percent, up to two decimal places, rounding each plan cell to cents. Original and seed flows do not post transactions. Existing zero cells are not overwritten by seed. No DELETE workflow introduced.
- `app/static/js/financial_analysis.js`, `budgets.js`: native report and reviewed budget UI. `app/static/js/app.js`, `fast_rack.js`, `index.html` add navigation/script. Existing company context, desktop print/CSV save behavior retained. Shared UI navigation edits are narrow; review during other agent integration.
- `tests/test_a1_financial_analysis.py`, `tests/js/a1_financial_analysis.test.cjs`: regression and frontend logic tests. The accompanying recovery archive includes focused route harness and receipts; actual application tests should use upstream fixtures when full runtime is available.

## Migration and acceptance

No schema migration and no extra dependency. The prior migration head in the restored test source is `a85d6e73f0b8`. Run new tests with full app auth/roles, actual browser, desktop, PostgreSQL, and encrypted/disconnected-company paths on the final integrated source. Validate long report layouts and performance with real-size synthetic ledgers, not production files. Check upstream financial reporting regression tests and A1 cycles 2–6 on cumulative branch. Do not claim whole milestone accepted until the missing workflow gates pass. No final release or push by A1.

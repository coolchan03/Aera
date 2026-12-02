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

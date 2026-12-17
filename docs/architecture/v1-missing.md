# Known missing items for v1 (recorded 2026-12-17)

These are deliberately left open. Each one blocks only the feature named; nothing here is assumed to be zero.

## Payroll and tax values (no primary source read in full)
- State withholding rates and wage bases for all 51 jurisdictions.
- State unemployment rates and wage bases for all 51 jurisdictions.
- Social Security wage base 2026: $184,500 comes from the IRS Publication 15 full read; not yet confirmed against SSA (SSA returns HTTP 403).
- No-income-tax states, confirmation needed from each state's own page:
  - Texas: confirmed from the full Field Guide text (old publication; re-check).
  - Alaska, Florida, Nevada, New Hampshire, South Dakota, Tennessee, Washington, Wyoming: unconfirmed.
- Until these are confirmed, pay runs for the unconfirmed states refuse.

## Payroll features
- Pay-run amounts post to the ledger: the journal is validated and marked pending native, not posted.
- Check voucher carries net pay as one line only (the check system needs positive lines); the full breakdown is on the stub.

## Accounting and native
- Native posting of invoices, bills, payments and deposits: currently records in the company file only.
- Invoice payments and deposits do not post to the ledger (no AR or clearing account in the native path).
- The P&L sign convention has not been checked against the native engine.
- The native gate passes on Linux only (GnuCash 5.17, pinned); Windows is unverified.
- M01 acceptance is not formally reviewed.

## UI (not yet built or merged)
- Transaction register and journal entry.
- Crash recovery for in-progress edits.
- Banking review screen is built (categorise, match, post, controlled-engine reconciliation). Native GnuCash reconcile flags are not written; the native worker only reads them. A live feed sync in the UI is not built.
- Customers, vendors, invoices, bills and payments screens.
- Banking review and reconciliation screens.
- Customers, vendors, invoices, bills and payments screens: built as records only (not posted to any ledger); native posting is still missing (see "Accounting and native").
- Backup and restore.
- Chart of accounts create and edit (refused until an engine operation exists; the native worker has none).
- Reports need account types and cash-account categories saved in the company file (P&L, balance sheet, cash flow).
- Dashboard reads saved bank lines (bank_lines group) and reconciliation records; "not available" until a feed is synced.
- Chart of accounts: create and edit are built through the native engine. Still open: moving an account to another parent, placeholder changes, deletion, and importing a chart.
- Account types and cash accounts are saved in the company file (records group "chart") for new native companies. Companies created before this change have no saved chart and show the reason.
- Unmatched bank lines and reconciliation records need to be readable for the dashboard (bank feed lines are not saved in the company file).

## Data and safety
- Crash recovery (M03) and autosave.
- Encryption (M04): deferred by decision.
- Migration and upgrade of company files.
- Backup and restore tests.

## Packaging and legal
- Windows installer, signing and release build.
- License decision for distribution.
- Dependency license audit (GnuCash GPL, PySide6 LGPL, openpyxl, pypdf, reportlab).

## Deferred to a future version (by decision)
- OCR and table-based PDF import; AI features; benchmarks; Taxora export; online and mobile access; multi-user; tax forms (W-2, W-3, 940, 941, 944, 1096, 1099); governmental reporting.

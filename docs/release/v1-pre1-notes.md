# Aera v1 pre-release 1 (Linux-verified)

Suggested tag: `v1.0.0-pre1` at the commit this file is merged into. Mark as pre-release.

## Included
- Core ledger on GnuCash 5.17 (pinned); postings checked by the common validator and saved natively.
- Crash recovery; company backup and restore; company file version checks.
- Banking: SimpleFIN sync (fixture-tested), bank file import (OFX, QIF, CSV), review, matching, categorising, native reconciliation.
- Edit and delete of posted transactions, recorded in a hash-chained audit log, with bank-line warnings and reconciliation change lists.
- Invoices, bills, payments and customer deposits posted natively. Deposits clear invoices by the gross amount; the fee is an expense. Old net-basis deposits are corrected by reverse and re-record.
- Payroll: pay runs, federal withholding, FICA, Additional Medicare, FUTA, pay stubs, check vouchers, payroll account set-up (create or map), ledger posting.
- Reports: P&L, balance sheet, trial balance, general ledger, cash flow (CSV, HTML, XLSX, PDF).
- Desktop UI (PySide6): dashboard, chart of accounts, register and journal, banking, customers and vendors, invoices and bills, reports, payroll, budgets, backup, tax estimate.

## Verified
- Default test suite: 1334 passed, 68 skipped (native tests run only with the native gate on).
- Native GnuCash gate on Linux, GnuCash 5.17: last run 1396 passed.

## Not verified or not available
- Windows: build, UI, packaging and native GnuCash have not run on Windows.
- Live SimpleFIN: tested only against a local fixture server.
- Assets and loans: no screens yet; calculators are not saved to the company file.
- Attachments: not stored in the company file yet.

## Parked and deferred
- Pay runs for Alaska, New Hampshire, Tennessee, Washington and Wyoming refuse until confirmed from primary sources. Florida, Nevada, South Dakota and Texas are confirmed.
- Chart moves, placeholders, deletion and import; company file migration; license review; Pub 15-T table conflict.
- Owner or role checks for overriding linked-document changes.

# Aera v1 scope (decided 2026-12-17)

## In v1
- One user, one Windows machine, one company file at a time.
- Core ledger on native GnuCash (sole ledger), with posting checked by the validator and saved natively.
- Crash recovery for in-progress edits (M03). Encryption is deferred (M04) and says so in the UI.
- Banking: bank-feed review (SimpleFIN), matching, categorising, reconciliation.
- Invoices, bills and payments, with ledger posting (native AR/AP posting is required; records-only is not enough).
- Financial reports: P&L, balance sheet, trial balance, general ledger, cash flow.
- Payroll, limited to:
  1. Gross and net pay for each employee, per pay run.
  2. Federal taxes to pay: employee and employer Social Security and Medicare, Additional Medicare withholding, federal income tax withholding, and FUTA.
  3. Printed pay checks for employees, with a stub showing earnings and deductions.
- State payroll for states without a wage income tax (AK, FL, NV, NH, SD, TN, TX, WA, WY): no state income-tax withholding. The list must be confirmed from a primary state source before it is used.
- State income-tax withholding for states that have one: NOT in v1. The app refuses these employees' pay runs with a clear message until the rules are sourced.
- Company backup and restore of the company file.

## Not in v1
- Encryption and roles (M04), payroll for states with income tax, state unemployment reporting, tax forms (W-2, W-3, 940, 941, 944, 1096, 1099), AI, OCR, Taxora, online and mobile access, multi-user, benchmarks, budgets beyond the existing module, governmental reporting.

## Sourcing rules for v1 payroll
- Federal withholding needs the Pub 15-T 2026 percentage tables (read in full: present), the standard-withholding amounts and the Form W-4 Step 2–4 adjustments (MISSING: must be read in full from Pub 15-T 2026 before use).
- Social Security wage base 2026 is UNCONFIRMED (SSA page returned 403). It must be confirmed from a full primary read before pay runs use it.
- Each state rule used carries its source URL and read date. A missing value blocks the pay run, it is never assumed to be zero.

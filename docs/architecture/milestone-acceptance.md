# Milestone acceptance assessment, 2026-12-22

> Historical assessment. No gate acceptance is changed here; current status is in
> [../WHAT_IS_LEFT.md](../WHAT_IS_LEFT.md) and [../feature-registry.json](../feature-registry.json).
> Changes after this assessment include: M10 entry and tag drill detail now shows source split IDs and
> cash-basis/tax-basis fixture coverage was added (2026-12-29); M16 employer HSA rules for CA, NJ and PA and
> HSA annual limits were built (2026-12-21 and 2026-12-29); M17 2026 withholding coverage now includes all
> 50 states and DC (2026-12-28); M18 checks designer/positive pay and M13 loan split review screens exist;
> M20/M21 Taxora export/import and AI setup exist; M22 web/Android screens were expanded. Real-display,
> real-device, Windows and outside-review checks remain open.

Judged against the "Observable acceptance" column of `MILESTONES.md`. A gate passes only when every part of
it is shown. **Only M01 passes** (owner decision, 2026-12-21). This assessment accepts nothing new.

Evidence: the Linux suite (native GnuCash tests skipped there) and the Windows default and native suite in
`evidence/phase-b-tests.json`. The "Missing" column is what a code search and the progress notes show; it
may not be complete. Much of the "Built" column is calculation code with tests but no screen.

| Gate | Built and tested | Missing before it can pass |
|---|---|---|
| M00 | Source hashes and licence notices kept; GnuCash 5.17 builds on Windows in CI and the bindings import | No upstream GnuCash test run is recorded (the build stages have none); a locked, reproducible rebuild |
| M01 | Accepted | None for its stated USD-only scope |
| M02 | Multiple companies, renaming, four starter charts, one `.aera` file, version rejection and migration code | Validated fiscal settings and migration tests not reviewed against the gate |
| M03 | Autosaved journal draft, recovery screen, idempotent posting with receipts, one process-kill test | Process-crash tests for drafts and publication; power-loss evidence |
| M04 | Optional password encryption, roles, key change, backups with rotation and restore | Encryption is optional, not the default; temporary engine files are unencrypted; no outside review; live restore on real hardware |
| M05 | Design system, one navigation bar, themes, shortcuts, register columns, saved workspaces, named controls | Verification in real use on Windows, including a screen reader and keyboard-only pass |
| M06 | CSV, Excel, OFX/QFX/QBO, QIF, IIF, PDF and clipboard readers; review and duplicate flags; an import log with each file's SHA-256 and lines, and reversal of every entry posted from one file (2026-12-24, service code) | Confidence scoring and PDF page retention not shown in the app; no screen for the import log or the reversal |
| M07 | SimpleFIN sync against a local test server, reconciliation and reports | A live bank connection; Plaid (optional) is only an adapter; discrepancy handling against a real feed |
| M08 | Invoices, bills, payments, deposits, customer/vendor lists; estimate and purchase-order screen with conversion | Merchant fees, refunds and credits not shown end to end |
| M09 | Account changes, period locks, edit/void history, schedule and batch calculations, close-checklist, workpaper and accrual-schedule screens | Schedules are not tied to entries; native prepaid/accrual fixtures |
| M10 | P&L, balance sheet, trial balance, ledger, cash flow, partial cash basis | Drill-down stops at the account ledger, not the source splits; full cash-basis fixtures (credits, inventory, fees); tax basis |
| M11 | Period columns, saved templates, formula rows | Grouping and filtering by customer, project, class or fund in the app |
| M12 | PDF, XLSX, CSV and HTML export; budgets; benchmarks | A cover, one note, three statements and simple forecasts only; export fixtures for every format |
| M13 | Loan screen with eight payment frequencies, due dates, schedule and split payments recorded once; rate changes and actual/360 or actual/365 interest on the saved loan; lender statement tie-out kept with the loan; approved automatic splitting of imported bank payments, with fees and escrow (2026-12-24, calculation and service code) | Desktop and web forms for rate changes, the day basis, statement lines and split rules; the bank review screen does not call the automatic split yet |
| M14 | Depreciation and disposal, asset screen, lease classification; MACRS tax depreciation by jurisdiction from IRS Pub 946 tables with a tax-ready report; ASC 842 operating and short-term lease schedules with journals posted once and a ledger tie-out; land and building split; repairs-as-capital review; recorded market values (2026-12-24, calculation and service code) | Screens for tax attributes, leases, the property split, repairs review and market values; methods other than MACRS stay MISSING; a live quote service (owner to choose) |
| M15 | Vehicle, trip and mileage screen and calculations | Attached evidence; annual report export; ledger tie-out |
| M16 | Pay runs entered, approved, posted; payroll accounts; pay stubs; 401(k), 403(b), SIMPLE IRA, designated Roth deferrals, cafeteria plans and employee and employer HSA contributions | Direct deposit file not tested with a bank; employer HSA in CA, NJ and PA; HSA annual limits |
| M17 | 2026 941, 940, 944, W-2, W-2c, W-3, W-4, W-9, 1099-NEC, 1096, 941-X, W-3c; withholding for 38 states; state unemployment in pay runs | E-file formats; other states' withholding; unemployment returns; local taxes |
| M18 | Check layout and register, attachments with hashes | Check designer (one fixed layout with offsets); printer alignment; positive-pay bank layouts |
| M19 | Fund, HOA, job-costing and intercompany calculations; inventory, fund, HOA, job and group screens | Screens take typed figures, not ledger data; consolidation and reconciliation fixtures against native books |
| M20 | Versioned export and import of returned adjustments | A round trip with the real Taxora application |
| M21 | Ollama client and proposal checks; MCP connections limited to the tools and actions the owner lists (2026-12-24) | No in-app setup; OCR; scopes are set by environment variables, not a screen |
| M22 | Web server with sign-in and roles; Android client builds | Offline use covers journal entries only and needs the page already open; testing on a real device |
| M23 | Windows executable and unsigned installer built and self-checked in CI; licence inventory | Code signing, reproducible distribution, rollback and upgrade tests, stress tests, distribution licence |

## State income tax withholding

Implemented for 2026: 38 states, including the nine with no wage income tax. GA covers pay dates from May 11 and
UT from June 1. DC, DE, MA and NM are refused. Local income taxes (except entered MD and IN county rates) and
employee-paid unemployment or disability contributions are not figured.

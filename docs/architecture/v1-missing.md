# v1 status and remaining items

Recorded 2026-12-18 on branch v1-closeout. Supersedes the 2026-12-17 list. Scope is in [v1-scope.md](v1-scope.md).

## Status vocabulary

- **built**: implemented and covered by default-suite tests (synthetic fixtures or controlled doubles).
- **native-verified**: covered by a test that passed under the native gate (`scripts/run-native-gate.sh` on Linux, or `.github/workflows/windows-native-gate.yml` on GitHub's windows-latest runner), real pinned GnuCash 5.17 build.
- **controlled-only**: works only against the controlled DemoEngine or an in-memory double, not against the native engine.
- **partly built**: some of the item exists; the remainder is named in the same entry.
- **blocked**: cannot be finished without an external input (a primary source, a Windows machine, an owner decision). The input is named in the entry.
- **open**: not built and not blocked. This is v1 work that remains.
- **parked by decision**: deliberately outside v1. Not open work. Listed under its own heading below.

The native gate runs on Linux and on Windows. Windows verification is recorded on 2026-12-21 in `evidence/windows-native-gate.json` and `evidence/windows-exe-selfcheck.json`; see Accounting and native and Packaging and legal below.

## Payroll and tax values

- **verified from primary sources (2026-12-21)**: Social Security wage base 2026 is $184,500. Confirmed by the SSA 2026 COLA Fact Sheet (`https://www.ssa.gov/cola/factsheets/2026.html`), SSA Federal Register notice 2025-19763 (`https://www.federalregister.gov/documents/2025/11/03/2025-19763/cost-of-living-increase-and-other-determinations-for-2026`) and IRS Publication 15 (2026) (`https://www.irs.gov/pub/irs-prior/p15--2026.pdf`), all read on 2026-12-21. Evidence: `evidence/tax-sources-2026.json`. The older `ssa.gov/oact/cola/cbb.html` attempt still records HTTP 403 and is not used as a source.
- **verified from primary sources (2026-12-21)**: 2026 federal tables reconciled. IRS Publication 15-T (2026) annual percentage-method tables match all 48 bracket rows in `PERCENTAGE_ANNUAL_2026` and `CHECKBOX_ANNUAL_2026`; standard withholding is $12,900 (married filing jointly) and $8,600 (otherwise). FUTA: 6.0% on the first $7,000, credit up to 5.4%, net 0.6% (Publication 15 (2026) and Instructions for Form 940 (2026)); California is the only 2026 credit reduction state at 0.015 (1.5%) (Form 940 instructions and Schedule A (Form 940) 2026). Values stay marked "draft, not verified for filing": they are confirmed against primary sources, not against IRS e-file acceptance.
- **unconfirmed, parked**: Alaska, New Hampshire, Tennessee, Washington and Wyoming have no confirmed primary source on wages; pay runs for them refuse (see Parked by decision).
- **built, refused by design**: state income-tax withholding is not in v1. A pay run for an employee in a state with a wage income tax is refused with a message. Nothing is assumed to be zero.
- **not in v1 scope**: state withholding rates and wage bases for all 51 jurisdictions, and state unemployment rates and wage bases. v1-scope lists only the no-income-tax states and federal taxes for payroll, so pay runs do not use these values.
- **built**: no-income-tax states with a confirmed primary source. Each rule carries its source URL and read date. Confirmed: Florida, Nevada, South Dakota and Texas (`src/aera/tax_rules.py`, `NO_WAGE_TAX_CONFIRMED_SOURCES`). Texas uses the 2025 Comptroller small-business page, which replaced the older Field Guide as its source.

## Payroll features

- **built, controlled-verified**: payroll journal accounts. Seven roles (`src/aera/payroll_roles.py`) match the journal keys: gross wages expense, employer payroll tax expense, federal withholding payable, Social Security and Medicare payable, FUTA payable, employee deductions payable, net pay (bank or clearing). There is no separate SUTA role because the journal has no SUTA line. Set-up (`src/aera/payroll_accounts.py`) offers two paths on the payroll page: **create missing accounts** (native through the account create path on a real company; labelled `[DEMO]` records on the demo, not native accounts; idempotent; existing accounts are never renamed, and a default name already in use gets " (Aera)" appended) or **map existing accounts** (a table per role, offering only accounts of the allowed type). The mapping is saved in records group `payroll_accounts`; a change needs a reason and is kept in its history, and affects future postings only. An unset role blocks posting and the message names the role. Tests: tests/test_payroll_accounts.py, tests/test_payroll_account_mapping.py (controlled double, not native), tests/ui/test_payroll_accounts_page.py (offscreen).
  - **native-verified**: auto-create on a real synthetic GnuCash book adds one account per role, the accounts exist natively, and a repeat run adds none (`tests/test_native_payroll_accounts.py`, native gate). Demo remapping is refused. Net pay default is an ASSET clearing account.
  - **verified from primary sources (2026-12-21)**: the 2026 federal payroll numbers in `src/aera/payroll_v1.py` and `src/aera/tax_rules.py` are confirmed from IRS and SSA primary sources (see Payroll and tax values and `evidence/tax-sources-2026.json`). No TEMPORARY placeholder remains for tax year 2026. The table keeps its draft status because the product is not filing-verified.
- **native-verified**: approved pay-run journals post to the native book (`tests/test_payroll_posting_native.py` reads back a balanced synthetic journal).
- **built, with a limit**: the check voucher carries net pay as one line only, because the check system needs positive lines. The full earnings and deduction breakdown is on the pay stub.

## Accounting and native

- **native-verified**: invoices and bills post to the native ledger, and so do their payments (`tests/test_native_arap.py`).
- **native-verified, partly built**: customer deposits post to the ledger as one balanced journal (`arap_posting.deposit_command`, `post_deposit`). Dr Bank (gross less fee) / Dr Fee expense (fee, when any) / Cr Accounts Receivable (gross: the amount applied to invoices plus any unapplied excess, which shows as a customer credit). Accounts are the first non-placeholder RECEIVABLE, BANK and, only with a fee, EXPENSE account; a missing type is refused by name and nothing is created. Each applied invoice must be posted natively first. Retry with the same deposit returns the saved link. Evidence: `tests/test_native_arap.py` (real book) and `tests/test_deposit_posting.py` (builder, controlled service double). Use "Post deposit to ledger" on the party history page; each deposit shows "posted native <id>" or "pending native: <reason>".
  - **Decided, fee**: a merchant fee is an expense. The customer's invoice is paid in full, so a deposit clears the applied invoices by the GROSS amount (`allocate_deposit`, `ReceivablesBook.deposit`). The fee is recorded on the deposit and posted as its own expense line. The book and ledger now agree: Dr Bank (gross less fee), Dr Fee expense, Cr Accounts Receivable (gross = applied to invoices + unapplied excess). Example: invoice 125.20, gross 150.00, fee 3.00 gives invoice balance 0.00, applied 125.20, excess 24.80 held as a customer credit, fee 3.00 as expense. Evidence: `tests/test_deposit_gross_clearing.py`, `tests/test_native_arap.py` (asserts the invoice balance is 0.00 after the deposit).
  - **Old deposits needing review**: deposits saved before this rule (a saved deposit with a fee, no `basis` marker) cleared invoices by the net amount. They are detected by `ReceivablesBook.legacy_net_deposits()`. Their saved applications and history are left unchanged and are not rewritten. They show "needs review: <reason>" on the party history page and cannot be posted (`arap_posting.DepositNeedsReview`, refused before any native call). Correction (owner decision: reverse and re-record, never rewritten in place): `deposit_correction.correct_legacy_deposit` reverses the saved applications with refunds `REV-<old id>` on the same invoices, counter-journals the old native posting when one exists, and records the same gross amount as a new deposit whose id is derived from the command ID. The link is kept in the `deposit_corrections` group (`replaces_deposit_id`, `replaced_by_deposit_id`, reason "Correct net-basis deposit to gross basis", native transaction ids). The old deposit row is not changed and its history shows "reversed and replaced by <new id>". A correction that would take an invoice below zero is refused with the reason and nothing is saved. A retry with the same command ID adds nothing. Party history offers "Correct to gross basis" with a required reason and a confirmation. Evidence: `tests/test_deposit_correction.py` and `tests/test_deposit_correction_ui.py` (controlled and offscreen) and `tests/test_native_deposit_correction.py` (real book). Gap: the reversal is a counter-journal, so it is not an audit-chain entry (the hash-chained audit log only accepts transaction edit and delete); the correction record in `deposit_corrections` carries the audit fields instead.
  - Applications to invoices are posted only with the deposit. `post_payment` refuses `DEP-` payment ids, and the party history no longer lists them as payments.
  - Deposits recorded before gross amounts were saved (older files) show "pending native" with the reason and cannot be posted.
- **native-verified**: the P&L sign convention. Native credit-normal income is negative, and the report shows it as positive income (`tests/test_native_pl_signs.py`).
- **native-verified**: P&L, balance sheet, trial balance, general ledger and cash flow on a real synthetic company, checked against hand-computed figures (`tests/test_native_reports_real_company.py`). The balance sheet previously dropped bank, cash, receivable, credit-card and payable accounts. That is fixed and covered by `tests/test_balance_sheet.py`.
- **built**: cash flow is refused, not shown as zero, when a cash movement touches an equity, asset or liability account. Those accounts have no cash-flow category yet (see Reports below).
- **native-verified (2026-12-21)**: chart of accounts create, edit, move, placeholder change, deletion and chart import (`tests/test_native_accounts.py`; service rules in `tests/test_chart_accounts_controlled.py`; offscreen UI in `tests/ui/test_account_changes.py` and `tests/ui/test_accounts_page.py`). Rules: a move goes only under a placeholder (group) account or to the top level, never under the account itself or one of its descendants; an account with postings cannot become a placeholder, change its type or be deleted; deletion also needs no child accounts; the root account is never edited, moved or deleted. The edit dialog offers parent and placeholder. Deletion needs a confirmation and appears on the accounts page with "Import chart...". A chart import reads a CSV file (`name,type` required; `code,parent_code,placeholder` optional), validates every row and parent before any native call, creates all new accounts in one native operation with one receipt and one generation step, never changes existing accounts, and is idempotent by command ID. New code: `src/aera/chart_import.py`, `account_changes.import_rows`/`validate_import_specs`, `CompanyService.delete_account`/`import_chart`, worker operations `delete_account`/`import_accounts` and extended `update_account` (parent, placeholder), `CompanyStore.publish_chart_import`. Result of the Windows native run is in `evidence/phase-b-tests.json`.
- **open**: M01 acceptance review. The native evidence exists (Linux, GnuCash 5.17), but the criteria in MILESTONES.md have not been reviewed against it.
- **native-verified (Windows)**: Windows native verification. `windows-native-gate` run 50825728248 on GitHub's windows-latest runner (GnuCash 5.17 engine built under MSYS2 UCRT64): 1412 passed, 0 skipped, 362 subtests passed, exit 0 (`evidence/windows-native-gate.json`). The bundled exe (`aera-windows-bundled`, run 50824727852) also creates, posts to, saves and reopens a real synthetic company with its bundled engine and no `AERA_GNUCASH_*` setup (`windows-exe-selfcheck` run 50830024824, 9/9 checks, exit 0; `evidence/windows-exe-selfcheck.json`). The desktop window on a real display has not been checked.

## Banking and reconciliation

- **native-verified**: reconciliation writes GnuCash's reconcile flag and date on the cleared split only (`tests/test_native_reconcile.py`, `tests/test_native_bank_reconcile.py`). Earlier notes that said the flag was not written are out of date.
- **native UI tests added (2026-12-21)**: the banking review screen (categorise, match, post, reconcile) has native tests in `tests/ui/test_banking_page_native.py`. They drive `BankingPage` against a real `GnuCashEngine` company: categorise and post a native transaction, reconcile with native flags, match a feed line to a native posting without a new posting, and refuse an unbalanced statement with no flag written. Gated by `AERA_RUN_NATIVE=1`; result in `evidence/phase-b-tests.json`.
- **built**: changes to a posting that a saved bank line points to are not refused. The register Edit and Delete dialogs list each such bank line and need an explicit tick before saving. The audit entry records the bank lines (`linked_bank_lines`). Reconciliation keeps the line as a cleared item, lists the change with its bank lines, reason, actor and effect, and states that the beginning balance differs because of user changes when a reconciled posting changed. A line with no posting and no recorded change is still refused. Evidence: `tests/test_linked_bank_lines.py` (controlled double, including a reconciled-posting change), `tests/ui/test_linked_bank_lines_ui.py` (offscreen Qt, controlled double), `tests/test_native_linked_bank_lines.py` (real GnuCash: unreconciled delete listed, statement ties, unexplained line refused). **native-verified** for the unreconciled delete and the refusal only. A reconciled posting changed on the real engine, and the register warning on the real engine, are not yet tested.
- **after v1 (moved by owner decision 2026-12-18), work continuing**: live SimpleFIN sync in the UI. The adapters are stubs (`src/aera/simplefin.py`, `src/aera/bank_adapters.py`): no network call and no token storage.
- **built, controlled-only**: OFX, QIF and CSV import into the review screen ("Import bank file...", with format detection, a column-mapping dialog, a preview before anything is saved, and saved mappings). Covered by `tests/ui/test_banking_file_import.py` and `tests/test_bank_file_import.py` (default suite). Not run on the native engine. Earlier notes saying it was not wired were out of date.

## Screens and tools

- **built, theme pass (2026-12-21)**: `src/aera/ui/theme.py` applies the reviewed design tokens (Fusion style, Segoe UI 16 px body and 14 px data scale, light/dark palettes, System/Light/Dark choice, accent colour, styled navigation, tabs, tables, buttons, inputs and dialogs). Checked by `tests/test_ui_theme.py`, `tests/ui/test_theme_shell.py` and offscreen renders in `evidence/ui-theme/`. Not a full M05 UI review: the desktop window on a real display, 200 percent text scaling, screen readers, configurable columns and saved workspaces are still open.
- **built**: transaction register and journal entry. Posting goes through `post_and_record`, which uses the native engine when one is configured. UI tests use the controlled engine.
- **built**: crash recovery and autosave for unsaved register and journal drafts (`src/aera/ui/recovery.py`, `tests/ui/test_recovery.py`), including the conflict and unreadable-autosave cases.
- **built**: reports screens (P&L, balance sheet, general ledger, trial balance, cash flow) with CSV, HTML, XLSX and PDF export. Native figures are verified as above.
- **built**: dashboard task and reconciliation cards, and the unmatched bank lines card, all read from saved records.
- **built**: customers, vendors, invoices, bills and payments screens. Each document shows its ledger posting state.
- **built, CLI only**: company backup and restore (`aera backup`, `src/aera/backup.py`, `tests/test_backup.py`). The manifest SHA-256 is verified before restore. There is no desktop screen for it.
- **built**: backup and restore screen in the desktop app (`src/aera/ui/backup_page.py`, `tests/ui/test_backup_page.py`). Earlier notes listing it as open were out of date.
- **built**: the Company page and the Help menu state that file encryption and multi-user access are not in this version.

## Data and safety

- **partly built**: migration and upgrade of company files. The format upgrade framework and a version-1 test layout exist (`src/aera/migrations.py`, `tests/test_migrations.py`). No upgrade path for real company files beyond that is built or tested.
- **built**: backup and restore library tests (see above).

## Packaging and legal

- **built, verified on Windows**: PyInstaller onedir build with the bundled GnuCash 5.17 engine (`packaging/aera-windows.spec`, `.github/workflows/windows-bundled-build.yml`). Run 50824727852 on windows-latest passed all 5 stages and uploaded `aera-windows-bundled` (159 MB). A GUI launch on a real display is still unchecked.
- **open**: Windows installer, code signing and the release build. Needs a Windows release environment.- **blocked**: license decision for distribution (M23). This is an owner decision.
- **open**: dependency license audit (GnuCash GPL, PySide6 LGPL, openpyxl, pypdf, reportlab).

## Parked by decision

These five states are in the v1 no-wage-tax list, but no full primary-source read has confirmed them. Pay runs for them refuse until a source is confirmed. The owner has decided to table them for now. They are not open work for v1.

- Alaska (AK)
- New Hampshire (NH)
- Tennessee (TN)
- Washington (WA)
- Wyoming (WY)

Source: `src/aera/tax_rules.py`, `NO_WAGE_TAX_UNCONFIRMED`.

## Deferred to a future version (outside v1 scope)

- Encryption (M04) and roles: deferred by decision. v1 says so in the UI.
- Multi-user access: outside v1.
- OCR and table-based PDF import; AI features; benchmarks; Taxora export; online and mobile access; tax forms (W-2, W-3, 940, 941, 944, 1096, 1099); state unemployment reporting; governmental reporting.

## Remaining v1 work, summarised

- Open: SimpleFIN live sync in the UI (after v1); M01 acceptance review; migration of real company files; dependency license audit. The 2026 Social Security wage base and federal payroll tables are verified from primary sources as of 2026-12-21; chart-of-accounts moves, placeholders, deletion and chart import are built with native tests as of 2026-12-21.
- Open on Windows: the installer, code signing and the release build, and a GUI launch on a display. Windows native verification and the bundled exe build passed on windows-latest on 2026-12-21.
- Blocked on an owner decision: license decision.

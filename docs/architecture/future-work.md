# Future work: what is missing, why, and what it needs

Recorded 2026-12-18 on branch claude/adoring-johnson-3328wm; updated 2026-12-18 after the production push on main d2efe1be. Companion to [v1-missing.md](v1-missing.md) (v1 status) and [v1-scope.md](v1-scope.md). Each item says why it is not done and what is needed to finish it. Nothing here is verified on Windows unless stated.

## Blocked on a Windows machine or the owner

- **Windows desktop run of Aera.exe.** Built by GitHub Actions (run 50340856347, commit 36b4a79f), tested only on the Windows runner. Needs: the owner runs the exe and reports results.
- **Native GnuCash tests on Windows.** The native gate runs only on Linux. Needs: a Windows build of GnuCash 5.17 and the native gate run there. Until then the exe cannot open or create a real company.
- **Native tests for the banking review screen, reconciled-posting changes on the real engine, and payroll account auto-create on Windows.** Written or partly written on Linux; run after v1 per owner decision.
- **M01 acceptance.** Native evidence exists on Linux; Windows row still open. Needs: owner decision to accept as Linux-only or wait for Windows.
- **Release notes for a full (non-pre) release.** Needs: Windows run results.

## Blocked on an external source or input

- **Live SimpleFIN check.** Real HTTP sync, the sync button and protected Windows token storage (DPAPI) are built and tested against fixture servers (`src/aera/simplefin.py`, `src/aera/secret_store.py`, `tests/ui/test_banking_sync_button.py`). Needs: a real SimpleFIN access token from the owner for a live check, and a Windows run of the DPAPI save/load path.
- **Social Security wage base 2026 (resolved 2026-12-18).** Confirmed at $184,500 from the SSA Contribution and Benefit Base page (https://www.ssa.gov/oact/COLA/cbb.html), which agrees with IRS Publication 15; recorded in `tax_rules.py`. No action left.
- **Federal 2026 percentage tables and FUTA net rate (resolved 2026-12-18).** The 2026 Pub 15-T percentage-method tables and FUTA net 0.6% on $7,000 from Form 940 are in `src/aera/tax_rules.py` and covered by `tests/test_tax_rules.py`; the records agree. No action left.
- **Sales-tax base-state table footnotes (a), (b), (c).** Not applied; their meaning was not supplied. Needs: owner to supply the footnote text.

## Parked by owner decision

- **Five no-wage-tax states (resolved 2026-12-18):** Alaska, New Hampshire, Tennessee, Washington and Wyoming are confirmed from primary sources read on 2026-12-18 and recorded in `src/aera/tax_rules.py`; all nine v1 no-wage-tax states now run. No action left.
- **Encryption and multi-user access.** Deferred. The Company and Help pages state they are not in this version. Needs: a later milestone (M03/M04) and an owner decision on the design.
- **Benchmarking and AI features** (M20 to M23 and related). Paused.

## Deferred past v1 by owner decision

- **Chart-of-accounts moves, placeholder changes, deletion and chart import (built 2026-12-18).** Built with controlled-engine tests and offscreen UI tests (`chart_import.py`, `ui/shell.py`). Needs: native tests for the worker operations in `_gnucash_worker.py`, which are written but not yet run on real GnuCash.
- **Real company file migration.** Only the format-upgrade framework and a version-1 test layout exist (`src/aera/migrations.py`). Needs: real sample files from the owner (synthetic only in the repo) and an upgrade path per format version.
- **Dependency license audit (done 2026-12-18) and distribution license decision (M23).** Inventory and notices are in `docs/licenses/THIRD_PARTY_NOTICES.md` and `evidence/licenses/inventory.json`, included in the Windows spec. Needs: owner decision on the distribution license.

## Known limits in the current v1 build (not blocked, but unfinished)

- **Old net-basis deposits:** blocked from posting and marked "needs review". Fix is the owner-chosen reverse-and-re-record correction, which exists. Limit: the reversal is a counter-journal, not an audit-chain entry; a separate `deposit_corrections` record carries the audit fields. Needs: owner decision whether to keep this or move it into the audit chain.
- **Overrides of linked-document changes:** any caller passing the approval flag can override. Needs: an owner/role model. Deferred by owner.
- **Attachments (built 2026-12-18):** saved in the company file's records group `attachments` with SHA-256 and size checks, add/save as/remove on the attachments page. No action left for v1.1.
- **Loans and assets (built 2026-12-18):** saved in records groups `assets` and `loans` with straight-line and amortization schedules and a screen. The early branches still hold accruals, check register and fund features that were not ported; port them only if asked.
- **Bank categorisation rules (built 2026-12-18):** deterministic rules in records group `bank_rules` with direction, account scope, All/Any conditions (description or exact amount), priority order, optional auto-post and CSV export/import. Applied on sync, on file import and by button to unmatched lines only. Auto-post is off unless a rule ticks it and posts through the common posting path. Tested in the default suite.
- **Documents, reports, recurring (built 2026-12-19):** document numbers, terms/due date and line items on invoices and bills; document and statement PDFs; Books Check, hide-zero rows and report drill-down; recurring transaction templates with Enter now. All tested in the default suite on the controlled engine; not native-verified and not viewed on screen.
- **Cash flow (built 2026-12-18):** all account types have categories (operating, investing, financing); unknown types are still refused. Native report test was updated but not run here.
- **Company-file encryption, passwords and roles (M04):** still open; needs an owner design decision and engineering work. Backups have rotation and automatic external backup; SimpleFIN tokens use Windows DPAPI outside the company file.
- **Audit back-dating:** statements do not list same-day changes made later, because the audit uses the real clock. Needs: owner answer on the intended behaviour.
- **Live payroll state-withholding and state unemployment:** out of v1 scope. Not calculated; pay runs refuse states with a wage income tax. Needs: a future tax-rules milestone with primary sources for all states. A worksheet of saved state wages and state tax withheld, with typed payment details, is built (`state_tax_report.py`, State tax payments page); it does not calculate state tax.
- **Printed checks and stubs layout:** the check voucher carries net pay as one line only. Needs: the check-printer format confirmed with the owner.

## Process items

- **Full QuickBooks / SlowBooks parity (open, multi-wave):** built in two 2026-12-19 waves: documents/report tools/recurring, then purchases (POs, vendor credits, paid-now expenses), email (SMTP), and an inventory module plus screen (stock and COGS not posted to the ledger yet). A third 2026-12-19 wave added donations (donors, gifts, receipts, giving statements), collections reminders, and an analytics page. A fourth added inventory ledger posting, time tracking with invoicing, IIF and CSV list export/import, and credit memos. A fifth wave added sales tax on invoices (rates with sources, exemptions, payable posting), mileage and vehicles, an audit log viewer, and prepaid expense schedules. A sixth wave added jobs and projects, a lease register with user-supplied classification rules, vendor W-9/1099 tracking (records only, no form), global search, opt-in prepaid amortization posting, and an optional inventory payable account credited on receive stock (tested on controlled engines only). A seventh wave added estimates with convert-to-invoice, typed purchase tax on bills (posting and PDF), a sales tax period report, functional expense allocation pools, an HR directory with a PTO ledger, and a period lock screen (forward only). An eighth wave added opt-in asset depreciation and loan payment posting, estimate PDFs with email, a bill link on stock receive movements, recurring invoice templates, a low-stock reorder report with purchase order creation, and purchase order PDFs with email. A ninth wave added asset and loan editing plus record-only asset disposal, opt-in gift posting, a payroll summary by calendar quarter, a Pay Bills screen, employee expense reports with an approval workflow, and paid-now expenses in vendor 1099 totals. A tenth wave added opt-in expense reimbursement posting, budget CSV export and version comparison, a forecast page, a nonprofit fund summary report, pay stub PDF export from the Payroll page, and purchase order close/reopen. A follow-up added a state payroll tax payment worksheet (saved state wages and state income tax withheld by state and quarter, plus typed per-state payment details such as agency, website, phone, account reference and source; no rates, due dates or forms are built in). Still missing: Windows engine and installer, encryption/roles/multi-user, online/mobile/API, payroll state rules and forms, HR pay and benefits, full nonprofit mode (fund accounting postings, Form 990), sales tax filing forms, online payments, bank bill pay, QBO file migration, posting a linked receive bill and the stock journal as one unit, and more.
- **UI design review** against AGENTS.md (UI UX Pro Max review) is not done. Needs: the review run and its findings applied.
- **Demonstration data** is labelled `[DEMO]`; keep it that way in any release.


## Owner decisions 2026-12-19 (and what was built)

- **Report footnotes are separate from sales tax (built).** Every report can carry company-wide footnote lines, editable on the Reports page, default "These reports have not been audited." (`report_footnotes.py`, records group `report_footnotes`). Footnotes appear on the Reports screen, in Reports page exports (CSV/HTML/XLSX/PDF) and in CSV exports of the other report pages. They are not tax rates or tax rules.
- **State sales tax research (done) and local sales tax line (built).** A table of all 51 jurisdictions with state-level general rate or none, local-tax status, official agency and official source URL checked 2026-12-19 is in `state_sales_tax_rates.py`. It is a reference on the State tax payments page and CSV only, not applied to invoices. Local sales tax lines (city/county/other, rate, source) are typed by the user and saved in records group `state_sales_tax`. Maine local-tax status is unverified. Rates can change; re-check before filing.
- **GnuCash bundling (open, needs a build).** Owner wants the needed GnuCash runtime bundled inside the app, and the app to be its own thing when GnuCash is not needed. Today the desktop frozen exe runs demo-only without GnuCash; the native engine is a separate interpreter through `AERA_GNUCASH_PYTHON`. Bundling a GnuCash 5.17 runtime inside the package needs a verified Windows/Linux build and is not done here.
- **QuickBooks and GnuCash company-file conversion (deferred).** Owner: not a high priority, future version. No conversion work in this version.
- **Check printer (built, owner alignment check open).** A check printer screen lets the user choose the blank check type from 4 starting templates, shows field boxes in mm, and prints one check as PDF through the in-memory check flow. Not saved in the company file. Positions are not verified against real check stock; the owner must test alignment on the chosen stock.
- **Distribution and encryption/passwords (no owner preference).** No distribution license chosen; company files stay plain files and the app states encryption and multi-user are not in this version. Owner said either choice is acceptable, so nothing is blocked on this.
- **Mobile (reopened by owner).** Desktop sync engine and Aera Mobile Android app source plus the GitHub Actions APK workflow are written (see items 61-62 in `docs/ROADMAP.md`). Not compiled in the authoring environment; APK build and phone test open.
- **Tax form PDFs received.** Blank W-2 (2026), W-3 (2027), 1099-NEC (Rev. 12-2026), 1099-MISC (Rev. 12-2026) and W-9 (Rev. 3-2024) are kept as owner reference only. Form generation and filing are not built.

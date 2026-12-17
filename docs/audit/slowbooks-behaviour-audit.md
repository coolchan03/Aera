# SlowBooks behaviour audit against Aera

Status: working audit, not a gate acceptance. No milestone is accepted by this document.

## Scope and method

- Source read: the SlowBooks feature overview (`docs/features.md`) and the areas it links to, read at audit time from a local checkout. No code, tests, schema text or UI text was copied. Behaviour is restated in our own words.
- Aera side: the repository at the base commit of branch `m13-m19-round7`. Module and test names were checked against the tree.
- Each area lists three things: what SlowBooks does, what Aera has (module and test files, or NOT BUILT), and the gap.
- "Pending native" means a posting path that has not been verified against the native GnuCash engine. Nothing in Aera is native-verified.

Areas covered: accounts receivable and invoicing; accounts payable and bills; banking and reconciliation; check printing; payroll and HR; payroll tax forms; nonprofit mode; HOA and groups; reports and tax reports.

---

## 1. Accounts receivable and invoicing

**What SlowBooks does.** Invoices are numbered automatically, take a due date from payment terms, and carry dynamic line items with running totals. Creating an invoice posts it to receivables and income at once; marking it sent changes status only. Invoices can be voided with a reversing entry, edited with a reposted journal, and linked to purchase orders that fill them (a link only, with no posting). Documents print or save as PDF on the paper size chosen in settings. Receipts, deposits and credit memos follow the same pattern. Aging reports bucket receivables and payables.

**What Aera has.**
- `src/aera/ar_ap.py`, `src/aera/receivables.py`: receivables book and AR/AP lifecycle. Tests: `tests/test_ar_ap_lifecycle.py`, `tests/test_receivables.py`, `tests/test_receivable_credits.py`.
- `src/aera/collections_workflow.py`, `src/aera/receivables.py`: collections summary. Tests: `tests/test_collections_workflow.py`, `tests/test_collections_summary.py`.
- `src/aera/export.py`: CSV, HTML, XLSX and PDF export. Tests: `tests/test_export_pdf.py`, `tests/test_export_xlsx.py`, `tests/test_report_export.py`.
- Non-posting documents (estimates, purchase orders): `tests/test_nonposting_documents.py`, `tests/test_purchase_orders.py`.
- Refunds: `tests/test_refunds.py`. Batch entry and reversal: `src/aera/batch.py`, `tests/test_batch_entry.py`, `tests/test_batch_reversal.py`.

**Gap.**
- No invoice numbering, due-date terms engine or dynamic line UI. The core ledger effect of receivables is covered; the document layer is not.
- No linked-purchase-order behaviour on invoices.
- No PDF paper-size setting or document print layouts for invoices.
- No inventory-tracked items that reduce stock on invoice.
- No draft/sent status flow with the posting rule that creating an invoice posts.

---

## 2. Accounts payable and bills

**What SlowBooks does.** Bills post each line to its account, falling back to the item's expense account and then the vendor's default. A bill number is unique per vendor. Bills can be edited after posting, with the journal reposted, but not below what has been paid and not after voiding or into a closed period. Bill payments allocate across bills; an early-payment discount is posted as a vendor credit applied to the bill. Expenses are paid-now entries with multiple lines; they are voided rather than edited. Sales tax on a purchase is spread into the cost, not posted to sales tax payable. The vendor page shows balances, 1099 status, W-9 on file and payment history. The AP aging report buckets by days past due.

**What Aera has.**
- `src/aera/vendors.py`: vendor records and balances. Tests: `tests/test_vendor_1099.py`, `tests/test_w9_tracking.py`.
- Purchase orders and non-posting documents: `tests/test_purchase_orders.py`, `tests/test_nonposting_documents.py`.
- Merchant fees and payment matching: `src/aera/matching.py`, `tests/test_merchant_fees.py`, `tests/test_competing_matches.py`.
- Sales tax: `src/aera/salestax.py`, `tests/test_sales_tax.py`. Base state table only; purchase-tax spreading is not built.

**Gap.**
- No bill entry UI, bill edit with reposting, or bill-number uniqueness enforced at the record level in the bill flow.
- No early-payment discount as a vendor credit.
- No payment allocation across multiple bills as a dedicated flow; matching exists at the feed level.
- No expense-entry model with multiple accounts and void-only correction.
- Purchase tax spreading into unit cost is not built.

---

## 3. Banking, feeds and reconciliation

**What SlowBooks does.** Bank and card accounts have registers with running balances and a typed entry row; an entry can be split across accounts. Transfers move money between bank and card accounts. Deposits collect pending customer payments and other money into a bank account, with a printable slip. Feeds (Mercury, SimpleFIN, OFX/QFX/QBO and CSV) land in a review queue; each line is auto-matched to an existing posting within a window, categorised, excluded or added. Bank rules suggest categories and never post by themselves. Reconciliation takes a statement balance, a set of cleared lines and a difference that must be zero; completed reconciliations lock lines and are never reopened.

**What Aera has.**
- Feed and import: `src/aera/feeds.py`, `src/aera/feed_import.py`, `src/aera/imports.py`, `src/aera/import_posting.py`, `src/aera/bank_adapters.py`, `src/aera/simplefin.py`. Tests: `tests/test_bank_feed.py`, `tests/test_feed_import.py`, `tests/test_bank_adapters.py`, `tests/test_simplefin_feed.py`, `tests/test_import_*.py` (CSV, OFX, QIF, IIF, XLSX, PDF text, clipboard, mapping, duplicates, recognition).
- Matching: `src/aera/matching.py`, `tests/test_competing_matches.py`.
- Reconciliation: `src/aera/reconciliation.py` (history, JSON and persistence). Tests: `tests/test_reconciliation.py`, `tests/test_reconciliation_history.py`, `tests/test_reconciliation_json.py`, `tests/test_reconciliation_persistence.py`.
- Batch entry: `tests/test_batch_entry.py`.

**Gap.**
- No register UI with a typed entry row, split dialog or running-balance grid.
- No deposits module (undeposited funds, deposit slip, deposit of several people's money in one entry).
- No transfer records between bank and card accounts as a dedicated type.
- No bank-rule records that suggest categories from payees; matching exists but rules do not.
- No cleared-mark control on register lines.
- No Mercury adapter; SimpleFIN and file imports exist.
- Reconciliation has history and persistence but no completion lock tied to register lines in an end-to-end flow.
- None of the feed or reconciliation paths is native-verified; any posting is pending native.

---

## 4. Check printing and check register

**What SlowBooks does.** Checks are numbered from the next check number, print in voucher or three-per-page layouts, have a check memo chosen in settings, and include the payee's address for window envelopes. Printing on pre-printed stock lays only values, with nudges and a test print; printing on blank stock draws the bank details and an MICR line. Checks in a batch are marked printed. Pay Bills by check leaves the check waiting until it is printed. Voids and reprints are controlled by role.

**What Aera has.**
- `src/aera/checks.py`: check register with issue, void, reprint, history, positive-pay CSV, layout model with bounds, JSON backup and positive-pay spec rendering. Tests: `tests/test_check_register.py`, `tests/test_check_layout.py`, `tests/test_check_register_backup.py`, `tests/test_positive_pay.py`, `tests/test_positive_pay_spec.py`.
- `src/aera/check_access.py`: role-gated void and reprint with an access log. Tests: `tests/test_check_access.py`.
- `src/aera/check_flow.py`: draft with voucher lines, printing as data, linked voucher records and a JSON book. Tests: `tests/test_check_flow.py`.
- `src/aera/attachments.py`: source attachments with hashes. Tests: `tests/test_attachments.py`.

**Gap.**
- No printed output. Layout is data only; no PDF, no printer alignment and no test-print action.
- No voucher-stock or blank-stock printing; no MICR line.
- No "check waiting to print" state tied to bill payments.
- No check memo setting chosen at bill payment.
- No payee postal address on the check face.
- No per-field layout nudges in a UI.
- Access rules are enforced in the Python layer only; no sign-in model.

---

## 5. Payroll and HR

**What SlowBooks does.** Pay runs compute federal, state (all 50 states and DC) and FICA withholding, post balanced journal entries, produce pay stubs and YTD totals, and support direct-deposit files. Tax tables are chosen by pay date. A processed run can be voided, which reverses its journal entry, backs out YTD amounts and returns time entries to approved. Drafts can be discarded. Opening year-to-date balances can be entered when a company switches mid-year. Pre-tax deductions reduce the wages each cap is measured against. Payroll accounts are configurable per component. HR covers onboarding checklists, time tracking, PTO accrual and requests, benefits, garnishments and a self-service portal for employees. Supplemental wages and a gross-up calculator are supported.

**What Aera has.**
- Employee records, earning and deduction lines, liability records, journal validation (pending native): `src/aera/payroll_records.py`. Tests: `tests/test_payroll_records.py`.
- Cost view with draft taxes, management and tax views side by side: `src/aera/payroll.py` (`payroll_cost_view`), using the draft table in `src/aera/tax_rules.py`. Tests: `tests/test_payroll_cost_view.py`.
- End-to-end entry with approval (preparer cannot approve), journal marked pending native, reversal and correction: `src/aera/payroll_flow.py`. Tests: `tests/test_payroll_flow.py`.
- Persistence as a group in the shared records document: `src/aera/payroll_store.py`, `src/aera/records_store.py`, `src/aera/company_records.py`. Tests: `tests/test_payroll_group_shared_file.py`, `tests/test_round6_tax_and_store.py`.
- Deposit split validation and liability payments: `tests/test_payroll_deposits.py`.
- Paycheck and payroll run: `src/aera/payroll.py` (`compute_paycheck`, `PayrollRun`, `reverse_paycheck`). Tests: `tests/test_paycheck.py`, `tests/test_payroll_run.py`.
- Tax estimate: `src/aera/tax_estimate.py`. Tests: `tests/test_tax_estimate.py`.

**Gap.**
- Withholding tables are not built. Federal percentage-method brackets exist for 2026 annual periods only. The standard withholding amounts and the W-4 adjustments are missing, so income-tax withholding is a caller input.
- State withholding and unemployment: all 51 jurisdictions are MISSING. Nothing is computed for states.
- No pay-date table selection, no supplemental wage rule, no gross-up calculator.
- No direct-deposit file (NACHA) generation and no encrypted bank details.
- No pay-stub output, no YTD totals, no opening-balance entry flow, no discard of draft runs.
- No void of a processed run with reversal of burden job cost and YTD.
- HR is not built: no onboarding, time tracking, PTO, benefits, garnishments or employee portal.
- Payroll accounts are not configurable through settings; the journal account mapping is caller-supplied.
- Posting is pending native.

---

## 6. Payroll tax forms

**What SlowBooks does.** Produces W-2, W-3, Form 940, Form 941, 1099-NEC and 1096, plus a state unemployment report, a tax liability schedule and a new-hire report. Each form has JSON and a PDF with a tamper-evident hash in the footer. Form 941 lines 5a to 5d are computed from rates. The 1099 threshold is year-specific. Form 940 shows the 2026 credit reduction for California from the Department of Labor's list. Form 941 and 940 count only employees who were paid.

**What Aera has.**
- Payee (1099-style) structural validation: `src/aera/forms.py` (`validate_payee_record`, `validate_form_structure`). Tests: `tests/test_form_1099.py`, `tests/test_form_structure.py`.
- 1099 vendor data: `tests/test_vendor_1099.py`.
- FUTA 2026 net rate 0.6% from the full read of the 2026 Form 940 instructions; California is the only 2026 credit-reduction state, with its rate still MISSING: `src/aera/tax_rules.py`. Tests: `tests/test_tax_rules.py`.
- Tax table by year with sources and draft label: `src/aera/tax_rules.py`.

**Gap.**
- No W-2, W-3, 940, 941, 944, 1096 or 1099-NEC forms, PDFs or data outputs.
- No field specifications for those forms beyond the generic validator; no form revisions.
- No tamper-evident hash on any output.
- No credit-reduction calculation (the California rate is MISSING).
- No state unemployment report or new-hire report.
- Structural validation is presence and type only; it makes no filing claim and must not be presented as filing support.

---

## 7. Nonprofit mode

**What SlowBooks does.** One company setting switches the vocabulary to nonprofit terms. Funds carry a restriction (without, with donor restriction, or permanent). Releasing a restriction moves net assets and is tagged to the fund. Every posted line carries a function (program, management or fundraising). Allocation rules split shared costs across funds and functions by percent, square feet or hours, with a period-end reclass. Statements include a Statement of Activities by restriction, a Statement of Financial Position, Fund Balances, a Functional Expenses statement in Form 990 columns, and a pledge report. Donation receipts carry the IRS no-goods-or-services block. Acknowledgment letters and year-end giving statements are generated per donor. Pledges can recur and write off to bad debt. A nonprofit files Form 990 rather than Schedule C.

**What Aera has.**
- Fund definitions, restriction totals, reserves, donor and restricted reporting: `src/aera/funds.py`. Tests: `tests/test_funds.py`, `tests/test_fund_reserves.py`, `tests/test_fund_reconciliation.py`.
- Nonprofit fund reporting from one definition set: `src/aera/fund_groups.py` (`nonprofit_report`). Tests: `tests/test_fund_groups.py`.
- Modified-accrual tie-out with caller fund IDs: `src/aera/funds.py` (`reconcile_governmental_funds`). Tests: `tests/test_fund_reconciliation.py`.
- Job-cost ledger and inventory valuation with labelled methods: `src/aera/job_costing.py`. Tests: `tests/test_job_costing.py`, `tests/test_inventory_unsupported.py`.
- Cash basis and tax basis presentation: `src/aera/cashbasis.py`, `src/aera/tax_basis.py`. Tests: `tests/test_cash_basis.py`, `tests/test_tax_basis_presentation.py`.

**Gap.**
- No release-from-restriction journal and no release record tied to a fund.
- No functional classification (program, management, fundraising) on every line; no functional allocation rules.
- No Statement of Activities or Statement of Financial Position in the SlowBooks layout; the fund tie-out is the only statement.
- No donation receipts, acknowledgment letters, giving statements, in-kind gifts or pledge schedules.
- No Form 990 output. The company type switch is not built.
- Donor reporting exists over caller-supplied gift data only.

---

## 8. HOA and groups

**What SlowBooks does.** The features overview has no HOA section. Its nonprofit and construction sections cover groups and jobs, and the group reporting is described above.

**What Aera has.**
- Owner ledger with assessments, payments and credit balances: `src/aera/hoa.py`. Tests: `tests/test_hoa.py`.
- HOA period close with owner balances and a reserve fund: `src/aera/fund_groups.py` (`hoa_period_close`). Tests: `tests/test_fund_groups.py`.
- Intercompany matching and consolidation with approved eliminations: `src/aera/intercompany.py`. Tests: `tests/test_intercompany.py`, `tests/test_consolidation.py`.

**Gap.**
- The HOA behaviour here is an Aera design requirement, not a SlowBooks feature, and SlowBooks provides no reference behaviour to audit it against.
- No assessment schedules, late fees, collection letters or owner statements in document form.

---

## 9. Reports and tax reports

**What SlowBooks does.** Reports include a Profit and Loss, Balance Sheet, Trial Balance, General Ledger, Cash Flow, aging reports and a Books Check. Each report can hide zero balances, switch between cash and accrual basis, be saved, and be exported as PDF, CSV or XLSX with the same totals. Drill-down from a report reaches each source document, with edit or void-and-replace where allowed. Tax reports include a Schedule C view for businesses, sales tax reports and the 1099 summary.

**What Aera has.**
- Core statements: `src/aera/reports.py`, `src/aera/periods.py`, `src/aera/cashflow_indirect.py`. Tests: `tests/test_profit_loss.py`, `tests/test_balance_sheet.py`, `tests/test_trial_balance.py`, `tests/test_general_ledger.py`, `tests/test_cash_flow.py`, `tests/test_cashflow_methods.py`, `tests/test_cash_basis.py`, `tests/test_cash_basis_expense.py`.
- Report definitions, formulas and snapshots: `src/aera/definitions.py`, `src/aera/formulas.py`, `src/aera/snapshots.py`. Tests: `tests/test_report_definitions.py`, `tests/test_formula.py`, `tests/test_report_snapshots.py`, `tests/test_report_formulas.py`.
- Financial package: `tests/test_financial_package.py`.
- Period columns and annual columns: `tests/test_period_columns.py`, `tests/test_annual_columns.py`.
- Dimensions and grouping: `src/aera/dimensions.py`. Tests: `tests/test_dimension_grouping.py`, `tests/test_dimension_filters.py`.
- Workpapers and close: `src/aera/workpapers.py`, `src/aera/controls.py`. Tests: `tests/test_close_checklist.py`, `tests/test_lock_enforcement.py`.
- Vehicle mileage and deduction guard: `tests/test_mileage.py`, `tests/test_vehicle_records.py`, `tests/test_deduction_guard.py`.
- Reconciliation reports: `tests/test_reconciliation.py`.

**Gap.**
- No Books Check report (cross-check of subledgers against control accounts). The module-level tie-outs exist but no report.
- No drill-down to source documents, and no edit or void-and-replace from a report line.
- No hide-zero switch as a report option.
- No printable PDF with the same totals for every report (export tests cover formats, not each statement).
- Native-backed report reconciliation is not verified; the report layer runs on the controlled engine.

---

## Cross-cutting gaps

- Native verification: nothing in Aera is verified on the native GnuCash engine. Every posting path is pending native.
- Persistence: payroll entries persist as a group in the shared records document (`src/aera/payroll_store.py`); checks persist as JSON books (`src/aera/check_flow.py`). Fund and HOA records are in-memory only.
- Document output: Aera has data models and exports, but no printed or PDF forms for checks, payroll forms, invoices or statements.
- User interface: none of the SlowBooks screens exist in Aera.
- Tax values: the 2026 federal values in `src/aera/tax_rules.py` were read in full from IRS PDFs except the Social Security wage base ($184,500, unconfirmed because the SSA source returned 403). All state values are MISSING.

## Gate status

No milestone is accepted by this document. Each area above is partial or not built.

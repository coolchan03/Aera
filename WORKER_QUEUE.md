# Aera setup queue

Work the queue in order. When an item is finished (tests passing, independent expected values, committed locally), move to the next. Do not push.

1. [x] M04.01 Verify professional file, staging, attachments and backup encryption
2. [x] M04.02 Exercise application and company authentication, wrong key, tampering, key rotation and recovery
3. [x] M09.01 Batch enter and reclassify with explicit approval and period locks
4. [x] M09.02 Reverse and replace an entry and disclose consequences for reconciliation
5. [x] M09.03 Recover close checklists, workpapers, notes and historical dimension assignments
6. [x] M09.04 Reconcile prepaid and accrual schedules across period boundaries, revisions and duplicate runs

## Blockers (recorded earlier, resolved by building the models: user approval)
- M09.03: no persisted storage exists for close checklists (app/services/closing_status.py is a pure function; reviewer ticks are not saved), workpapers, accountant notes, or dimension-assignment history (class/job on lines are overwritten; only the audit log records changes). Building these needs new models, an alembic migration and routes: a feature decision, not a test gap.
- M09.04: no prepaid or accrual schedule model, amortization engine, revision history or run tracking exists in app/. Same class of blocker.

## Backend checklist items completed after the M09 lane (worker)
- [x] M08.01 open balances tie to the GL (test_m08_01_open_balances.py; commit added with this line)
- [~] M08.02 partial: canonical Payments + PaymentAllocations own receipts/applications; CreditMemos + CreditApplications own credits; deposit journal transactions link Undeposited Funds lines; provider payout journals record fees. Cross-route expected-value coverage passes (test_m08_02_settlements.py and supporting suites). OPEN: a cash refund is not a source-linked settlement record; provider refunds are unsupported, and voiding a payment reverses it rather than recording a refund.
- [x] M08.03 estimates and purchase orders leave journals and balances unchanged (test_m08_03_nonposting.py)
- [x] M08.04 customer collections and credit; vendor W-9/1099 eligibility through the vendor API (test_m08_04_1099_eligibility.py, test_m08_04_1099_wiring.py plus vendor/1099 route suite; 141 passed, 1 browser test skipped because Playwright is unavailable)
- [~] M10.03 partial: cash vs accrual across a year-end partial settlement (test_m10_03_cross_year_basis.py). OPEN: cross-year credits, prepayments, inventory and fees.
- [!] M08.05 blocked: Stripe/PayPal/Square collection needs provider test credentials, which the worker cannot enter; no test keys are in the repo.
- [x] M12.02 CSV Unicode, quoting and formula guard (test_m12_02_csv_and_html_escaping.py, 2 passed) and HTML escaping (existing test_jinja_autoescape_audit.py and test_inline_handler_escape_xss.py, 4 passed)

## Integrated gate review (Codex, local branch)
- [x] Merge lane integration: setup and reporting branches merged locally; Alembic merge revision 7c2e9a4f1b60 joins their heads. A follow-on migration c4f1a8d2e6b0 preserves credit memo line taxability. Single migration head verified.
- [~] M16.02 partial: encrypted employee/company bank instructions, processed-run review state, check printing and audited NACHA export exist (test_direct_deposit_file.py). OPEN: verify an explicit review/approval path for both checks and direct-deposit instructions against the full gate; no bank API transmission is implemented.
- [x] M17.02 withholding and unemployment wage/contribution reports by state and calendar quarter: `/api/tax-forms/liability` now returns separate state-withholding and unemployment schedules, including state taxable wages, gross/SUI-taxable wages and contributions. Pay stubs freeze their income-tax withholding jurisdiction so reciprocity (for example IN work / KY withholding) remains correct if the employee profile later changes. `test_m17_02_payroll_reports_books_tie.py` covers IL, CA, IN/KY in Q2, ties reports to state detail and liability accounts 2320/2360, and confirms Q3 remains separate (2 passed).
- [~] M17.05 partial: GET /api/reports/sales-tax/by-location and /csv group sales and taxable sales by assigned class/location for a date period, include estimated tax and source documents, offset credit memos, and now report missing locations, unsupported location assignments and taxable sales without a recorded rate (test_m17_05_sales_tax_location_package.py; 3 passed). OPEN: governed jurisdiction/rule history, durable user-approved exemption receipts, and full filing-package acceptance.

## AERA_REMAINING status (worker, latest)
- [x] M16.04 correct a paid run without losing the audit trail: test_draft_payroll_store.py (audit events, original lines kept) and test_draft_payroll_ledger_tie.py (ledger reversal, balances tie). Gate met as worded for the payroll runs in scope.
- [~] M16.03 ledger tie for runs, payments and filing remittance: test_draft_payroll_ledger_tie.py (2 passed). Left draft: direct deposit and tax-payment flows not tied.
- [~] M17.04 filing records persisted (test_draft_filing_store.py). Left draft: historical rule tables are not persisted.
- [~] M16.01 and M16.03-M16.04 draft payroll APIs remain parallel to the production payroll. M16.02 has an encrypted employee-bank and NACHA export path but still needs its full approval gate verified. M17.02 reports and liability tie are implemented and tested across jurisdictions and periods. M17.05 location export is implemented above, with jurisdiction, exception, durable receipt and package acceptance open. M17.03 jurisdiction/nexus setup and M17.04 persisted jurisdiction rule history remain open drafts.

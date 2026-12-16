# Aera Feature Parity Register

This is the central running checklist for the requested product scope: **all
features in the pinned SlowBooks Pro 2026 foundation plus all QuickBooks
Desktop Enterprise Diamond features**, with Aera branding and Aera-owned
acceptance evidence. The product-level acceptance gates are in
[`MILESTONES.md`](MILESTONES.md); this register makes their source coverage
explicit. A feature is not complete because a source catalog lists it, because
code exists, or because a unit test passes. It is complete only after its
production workflow and applicable acceptance gate are verified and recorded.

## Source baseline

- SlowBooks Pro 2026 v2.32.0, commit
  `9b7ae33a87ba53f60f84426cc2724f3b99b56637`: pinned in the separate foundation
  worktree. Use its [`full feature catalog`](https://github.com/VonHoltenCodes/SlowBooks-Pro-2026/blob/9b7ae33a87ba53f60f84426cc2724f3b99b56637/docs/features.md),
  README and linked module guides as the baseline. Recheck newer releases as a
  separate update; do not silently change the target revision.
- QuickBooks Desktop Enterprise **Diamond**: use Intuit's current
  [Enterprise feature catalog](https://quickbooks.intuit.com/desktop/enterprise/features/),
  [Advanced Inventory](https://quickbooks.intuit.com/desktop/enterprise/advanced-inventory/),
  [Advanced Reporting](https://quickbooks.intuit.com/desktop/enterprise/advanced-reporting/),
  [job costing](https://quickbooks.intuit.com/desktop/enterprise/industry-solutions/contractor/job-costing/)
  and current payroll/service documentation. Enterprise availability varies
  by subscription and connected service; Diamond is the target for the included
  Enterprise feature tiers.
- LedgerDesk's [feature catalog](https://ledgerdesk.novascriptum.com/features/)
  is an additional product/workflow reference. Its Windows desktop scope includes
  assemblies and units (FIFO/average costing, sites/bins, lots/serials, reorder
  points, landed cost); contractor jobs, time/mileage/billable costs and staged
  progress invoices; sales orders, pending invoices and collections; receiving
  before bills, vendor credits, prepayments and Pay Bills discounts; OFX/QFX/CSV
  import and reconciliation undo; report customization, memorized reports,
  budgets/forecasts; manual payroll and 940/941/W-2 worksheets; Accountant's
  Copy, audit/close controls, local backups/verify/rebuild, named roles, and
  form/check printing. The site's open-source page says the public source is
  coming to GitHub; I could not find a repository to inspect or reuse today.
  These workflows map into the existing Aera IDs below. Treat feature
  descriptions as parity targets, not proof of implementation or code reuse.
- Aera acceptance mapping: `M00`–`M23` in [`MILESTONES.md`](MILESTONES.md).
- **Release scope:** Aera–Taxora exchange and adjustment features (M20) are
  deferred to a post-v1 release while Taxora is completed. They remain in the
  parity register as future work and are not first-release blockers.

### Source-catalog crosswalk

| Source catalog area | Register IDs | Aera gate |
|---|---|---|
| SlowBooks receivables, payments, invoices, estimates, credits and recurring work | AR-001–AR-005 | M08, M18 |
| SlowBooks payables, accounting, payroll, banking, tax and reports | AP-001–AP-004, CORE-001–CORE-004, PAY-001–PAY-007, BANK-001–BANK-005, RPT-001–RPT-007 | M01, M06–M10, M16–M18 |
| SlowBooks keyboard/dialog behavior, classes, nonprofit, construction, dashboard and analytics | SB-005, RPT-003–RPT-007, JOB-001–JOB-006 | M05, M09–M12, M19, M21 |
| SlowBooks online payments, communication/export, inventory, duplicate detection and security | AR-004–AR-005, AP-003, INV-001–INV-007, SB-003–SB-004, RPT-005, INT-004 | M04, M06–M08, M18–M19, M23 |
| SlowBooks administration, document activity, UI, QuickBooks 2003/IIF, utilities and API | SB-001–SB-005, CORE-004, INT-001–INT-003, INT-007 | M00–M06, M18, M20, M22–M23 |
| SlowBooks sub-customers, jobs, company-wide workflows and platform/install targets | AR-001, JOB-001–JOB-003, SB-001–SB-003, INT-001, INT-007 | M02–M05, M08–M09, M19, M22–M23 |
| SlowBooks and QuickBooks tax reports, payroll filing and sales/use tax help | PAY-004–PAY-005, TAX-001 | M10, M17 |
| QuickBooks Enterprise Advanced Inventory, fulfillment and pricing | INV-001–INV-007 | M06–M08, M19 |
| QuickBooks Enterprise reporting, budgets, forecasting and intercompany | RPT-001–RPT-007, CORE-005 | M10–M12, M19 |
| QuickBooks Enterprise job costing, permissions, approvals, payroll, payments, time and industry editions | JOB-001–JOB-006, SB-003, AP-002–AP-003, PAY-001–PAY-007, AR-004, INT-004 | M08–M09, M16–M19, M22 |
| LedgerDesk assemblies/units, contractor jobs and progress invoicing, purchasing, reconciliation undo, reports/planning, manual payroll, Accountant's Copy, file recovery, roles and form printing | INV-001–INV-007, AR-002, AP-001/AP-003, BANK-003/BANK-005, JOB-001–JOB-003, PAY-001/PAY-002/PAY-005/PAY-007, QB-002, SB-003/SB-004, RPT-001–RPT-007 | M03, M06–M09, M11–M19, M23 |

## Status rules

- **Open** means the behavior is absent, incomplete, or not yet proven against
  the product acceptance gate. That is the initial status for every item
  below.
- **In progress** means implementation is underway; include the working
  branch/commit in `PROGRESS.md`.
- **Implemented, unverified** means code exists but the full user workflow or
  required evidence is still missing.
- **Accepted** requires the production path, regression evidence, source and
  accounting checks where applicable, documented limits, and a verified
  commit. Record the evidence beside the task in `PROGRESS.md` and link it
  here.
- Keep unsupported, third-party-service, and jurisdiction-dependent behavior
  visible as open work. Do not silently remove it from scope. If a feature
  depends on a service Aera cannot provide, document and implement the
  replacement workflow or a clear user-controlled integration.

## Feature checklist

### Product foundation, companies, users and protection — M00–M05, M22–M23

- [ ] **SB-001** Windows desktop application, local company files, launch,
  upgrade and recovery; remove SlowBooks product branding in the Aera product.
- [ ] **SB-002** Local multi-user Server Edition, remote/team access, company
  selection, always-on server operations, scheduled consent-scoped bank-feed
  sync, service recovery and clear self-hosted-versus-hosted deployment.
- [ ] **SB-003** Named users, role templates, custom roles, activity and
  record-level permissions, session lifecycle, audit attribution and
  company-scoped API tokens.
- [ ] **QB-001** Enterprise scale permissions and collaboration, including
  permissioned users, multi-user editing, data-level access and a safe
  equivalent to the advertised 40-user Diamond capacity.
- [ ] **SB-004** Company-file protection, encryption/key handling, backups,
  restore, retention, accountant copies and security diagnostics.
- [ ] **QB-002** Company-file close/lock, audit history, backup/restore,
  multi-company work and accountant workflows.
- [ ] **SB-005** Desktop settings, local document/print templates, company
  identity/logo, saved preferences, keyboard navigation, dark/light themes,
  responsive views and accessibility behavior.
- [ ] **QB-003** Windows desktop workflows and hosted/multi-location access
  represented by an Aera-supported deployment path.
- [ ] **QB-004** Enterprise-scale company lists and transaction history,
  including performance and recovery acceptance at the published scale target.

### General ledger and core accounting — M01–M04, M09–M10

- [ ] **CORE-001** Chart of accounts, account types, opening balances,
  journals, recurring/memorized entries, void/reversal/correction and
  period-close controls.
- [ ] **CORE-002** Exact double-entry posting, account registers, transfers,
  classes/dimensions, audit trail and safeguards against unbalanced or
  silently repaired entries.
- [ ] **CORE-003** Cash, accrual and tax-basis accounting with settlement,
  payment, inventory and adjustment lineage.
- [ ] **CORE-004** Company setup, fiscal year, accounting preferences, import
  of opening data and durable company migration/upgrade.
- [ ] **CORE-005** Multi-currency setup, exchange rates, foreign-currency
  transactions/payments and revaluation, with explicit rounding and report
  reconciliation rules.

### Sales, customers, receivables and payments — M08, M10, M18

- [ ] **AR-001** Customer and sub-customer records, duplicate detection,
  statements, aging, collection history and customer-specific documents.
- [ ] **AR-002** Estimates/quotes, invoices, sales receipts, recurring sales,
  sales orders, order-to-invoice conversion, payment terms, numbering,
  discount handling and zero-total safeguards.
- [ ] **AR-003** Receive payments, allocate one payment across invoices,
  partial/multiple payments, customer credits/refunds, deposits, prepayments,
  merchant fees and payment reconciliation.
- [ ] **AR-004** Provider-independent, token-scoped invoice payment links for
  Stripe, PayPal and Square, with an Aera-owned route that does not require
  Intuit Payments; verify signed provider events, prevent duplicate callbacks,
  post receipts/fees to the correct invoice and accounts, and retain settlement
  reconciliation evidence. Provide supported card, ACH and prepayment routes.
- [ ] **AR-005** Invoice/statement emails, saved messages/templates, branded
  PDFs, print layouts, customer portal/payment page and delivery history.

### Purchasing, vendors and payables — M08, M09, M17–M18

- [ ] **AP-001** Vendor center, bills, credits, expenses, purchase orders,
  item receipts both with and before bill entry, partial/multiple bill
  payments, aging and remittance history.
- [ ] **AP-002** Purchase-order and bill approvals, configurable approvers,
  audit trail, reminders and separation of duties.
- [ ] **AP-003** Checks, bill pay with eligible discounts, EFT/ACH,
  credit-card charges, deposits, vendor credits, payment batching and
  positive-pay exports.
- [ ] **AP-004** Vendor onboarding, W-9 evidence, 1099 eligibility and
  year-specific 1099/1096 preparation and correction workflows.

### Banking, imports, reconciliation and matching — M06–M07

- [ ] **BANK-001** CSV/XLSX, OFX/SGML, QFX, QBO, QIF, IIF, PDF and clipboard
  imports; recognition, mappings, review, duplicate/conflict handling,
  evidence retention and reversible posting batches.
- [ ] **BANK-002** Consent-scoped SimpleFIN/Plaid or equivalent feeds, secure
  credential handling, server-scheduled repeat-sync idempotency,
  changed/deleted/late activity detection and review queues. The scheduler has
  optional SQLite persistence for cadence and run history and uses bounded
  exponential retry; renewable owner-token leases now protect long provider
  syncs, while durable feed records, service supervision and full restart/retry
  idempotency remain open. See `PROGRESS.md`, 2026-12-09.
- [ ] **BANK-003** Bank and credit-card registers, transfers, deposits,
  cleared/uncleared matching, complete statement checks, reconciliation undo
  with disclosed consequences, and permanent reconciliation reports/history. Bank-feed comparisons now retain references
  to tied statements and already-posted rows affected by later changed/deleted
  source activity; see `PROGRESS.md`, 2026-12-09. Approved discrepancy
  resolution, durable history and complete ledger reconciliation remain open.
- [ ] **BANK-004** Match bank rows to customer receipts, bills, checks, fees,
  refunds, deposits, transfers and payment-provider settlements without losing
  source links.
- [ ] **BANK-005** Check printing, check numbering, alignment, reprints,
  vouchers, deposit slips and supported bank-file exports.
- [ ] **BANK-006** Feed transactions retain the bank's original date, amount,
  payee/memo and account/source identity. New or changed rows enter an
  uncategorized review queue; users assign vendor and account/category, may
  accept a source-backed suggestion, and approve posting. No guessed
  classification is silently posted.

### Inventory, orders and fulfillment — M06, M08, M19

- [ ] **INV-001** Item/service catalog, units of measure and conversions,
  assemblies/bills of materials, purchase/sales documents, perpetual quantities,
  valuation, COGS and inventory adjustments.
- [ ] **INV-002** Multiple sites/warehouses, bins/pallet locations, transfers,
  multi-level categories, on-hand/on-order/available counts and stock history.
- [ ] **INV-003** Serial and lot tracking, expiration dates, recall/traceability
  queries, cycle counts, physical counts and inventory audit history. Partial
  lot and serial receipt/issue, expiry enforcement, lot/serial-specific FIFO
  valuation, as-of source traceability and dated variance counts are covered
  in `PROGRESS.md`; warehouse-wide count scheduling, durable persistence and
  native posting remain open.
- [ ] **INV-004** Barcode scanning and mobile receiving, picking, packing,
  shipping and stock counts; printed labels and shipment tracking.
- [ ] **INV-005** Sales-order fulfillment, linked purchase orders, split/partial
  orders, customer deposits, pick-pack-ship queues and delivery commitments.
- [ ] **INV-006** Landed cost, weighted/FIFO costing as applicable, preferred
  and alternate vendors, reorder forecasting, category pricing and bulk item
  edits.
- [ ] **INV-007** Manufacturing/assembly workflows, build costs, shortages,
  purchasing needs, inventory reports and supported operational controls.

### Job costing, projects and industry workflows — M08–M09, M14–M15, M19

- [ ] **JOB-001** Customer jobs/projects, estimates versus actuals, budgets,
  expense/time assignment, profitability, flexible billing rates and project
  reporting. Partial backend workpaper evidence: `PROGRESS.md`, 2026-12-09
  job estimate versus actual cost workpaper, including cost-code budgets; full
  workflow remains open.
- [ ] **JOB-002** Contractor cost codes/types, committed costs, purchase
  commitments, change orders, progress billing, retainage, WIP and accrued
  costs before vendor bills. Partial backend commitment tracking and period-end
  projection, including sourced A/P purchase-order linkage: `PROGRESS.md`,
  2026-12-09 job cost workpaper; full contractor workflow remains open.
- [ ] **JOB-003** Employee/subcontractor time, burdened labor, field tickets,
  material/delivery records, trade packages and subcontractor compliance.
  Partial reviewed time-entry workpaper evidence: `PROGRESS.md`, 2026-12-09
  reviewed job time-entry workpaper; payroll synchronization and field workflows
  remain open.
- [ ] **JOB-004** Industry editions/workflows for contractors, manufacturing,
  wholesale/distribution, nonprofits, professional services, retail and
  accounting professionals, with explicit contractor job-costing and nonprofit
  fund/donor workflows rather than a starter chart alone.
- [ ] **JOB-005** Nonprofit donors, restricted funds, grants, pledges, gifts,
  in-kind donations, acknowledgments, functional expenses and year-end
  donor/giving statements. Partial gifts, restricted cash-fund workpapers,
  acknowledgments, donor statements, and functional expense evidence:
  `PROGRESS.md`, 2026-12-09 nonprofit gifts and fund workpapers; grants are
  tracked through basic sourced award/expense summaries, pledges through sourced
  gift receipts, and in-kind asset use through a sourced workpaper. Grant
  compliance, in-kind valuation/ledger accounting, and ledger posting remain
  open.
- [ ] **JOB-006** HOA owner balances, assessments and reserves; governmental
  fund accounting and government-wide reconciliation; document supported
  accounting policies for each.

### Payroll, HR, time and statutory workflows — M15–M17, M22

- [ ] **PAY-001** Employee records/onboarding, earnings, deductions, benefits,
  garnishments, PTO, overtime, time entry and payroll approvals.
- [ ] **PAY-002** Payroll runs, printed checks, direct deposit, liabilities,
  payment history, void/reversal/correction and year-to-date opening balances.
- [ ] **PAY-003** Employee self-service portal for pay stubs, tax forms, PTO
  and personal information, with scoped credentials and access history.
- [ ] **PAY-004** Federal and supported state/local withholding rules,
  effective-dated tax tables, unemployment wages/contributions, payroll tax
  filing/payment history and corrections.
- [ ] **PAY-005** W-2/W-3/W-4/W-9, 1099/1096, 940/941/944 and state forms:
  verified form-year/jurisdiction matrix, validation fixtures and corrections.
- [ ] **PAY-006** Diamond-level time tracking, mobile clock/approved location
  evidence where enabled, job-code assignment and payroll/job-cost sync.
- [ ] **PAY-007** Retirement/benefit integrations, enhanced and assisted
  payroll service alternatives, tax e-file/e-pay where jurisdictionally
  supported, and clear handling when a third-party service is unavailable.

### Sales/use tax reporting and filing — M10, M17

- [ ] **TAX-001** Sales/use tax setup and reporting by jurisdiction and filing
  period: nexus, effective-dated rates, tax codes, taxable/exempt sales,
  customer exemptions, marketplace treatment, collected/paid/liability totals,
  return schedules, due dates, payment history, amendments and ledger
  reconciliation. Location reports cover each sale's assigned location,
  including mobile/travel sales, and show total sales, taxable sales and
  estimated tax by location and jurisdiction for a selected period; drilldown
  retains source transactions and visibly flags unassigned or unsupported
  locations/rules. Help prepare filing packages and support opt-in e-file/e-pay
  integrations where available; retain user approval and filing receipts, and
  offer usable export/checklist support when electronic filing is unavailable.
  Partial source-backed reports, package export/receipts, configured
  effective-dated due-date calendars, source-backed closure-date rollover,
  sourced item-to-code assignments in the durable inventory catalog, and an
  optional invoice consistency check plus reviewed sales-tax-payment journal
  routing are recorded in `PROGRESS.md`; durable tax-book recovery, complete
  return-map coverage, supported tax codes/exemptions, official filing
  integrations, complete jurisdiction holiday calendars and full ledger
  tie-out remain open.

### Reports, dashboards, budgets and forecasts — M10–M12, M19, M21

- [ ] **RPT-001** Profit and loss, balance sheet, trial balance, general
  ledger, cash flow, aging, sales, purchase, inventory, payroll, tax, job and
  industry reports with summary/detail drilldown.
- [ ] **RPT-002** QuickBooks Enterprise report breadth: built-in report
  families, industry-specific reports and a searchable report center; reconcile
  each enabled report to ledger sources.
- [ ] **RPT-003** Custom report builder with filters, fields, columns, rows,
  grouping, formulas/ratios, comparisons, saved definitions and templates.
- [ ] **RPT-004** By customer/vendor/item/class/job/employee/site/fund reports,
  unclassified activity, prior-period/year comparisons and multi-company
  consolidated reports.
- [ ] **RPT-005** PDF/XLSX/CSV/HTML export, print packages, cover pages,
  notes/footnotes, reproducible snapshots and exact exported-value checks.
- [ ] **RPT-006** Budgets, plans, scenario revisions, revenue/cash-flow
  forecasts, customer/vendor analytics and source-dated industry benchmarks.
- [ ] **RPT-007** Dashboards, analytics KPIs, graphs, drill-through, report
  scheduling/sharing and print-ready analytics packages.
- [ ] **RPT-008** User-set financial and operating targets, including net
  profit/profitability, minimum cash/bank balance and return on investment;
  define entity, period, baseline, target and calculation, monitor actuals
  against goals, and retain the source-linked progress history and forecasts.
- [ ] **RPT-009** Management-accounting allocation runs for direct and shared
  costs: configurable overhead pools, allocation drivers/rates (including
  labor hours, units/items, revenue and project usage), cost and profitability
  per hour/item/job/customer, reconciliation of allocated totals to source
  pools, versioned assumptions and reviewable reversible adjustments.

### Assets, loans, vehicles and schedules — M09, M13–M15, M20

- [ ] **OPS-001** Loan accounts, fixed/variable rates, simple/compound
  interest, schedules, fees, escrow, payment splitting and lender tie-out.
- [ ] **OPS-002** Asset register, capitalization/improvements, placed-in-service
  dates, book/tax depreciation, business use, disposal and tax-ready schedules.
- [ ] **OPS-003** Vehicle/trip/odometer logs, purpose and classification,
  annual business-use, actual costs and mileage method without double-counting.
- [ ] **OPS-004** Prepaid/accrual schedules, leases, scheduled transactions,
  effective dates, period controls, reversal/correction and duplicate-run
  prevention.
- [ ] **OPS-005** Taxora exchange of accounts, balances, transactions, payroll,
  assets, mileage and evidence; stale-data detection and approved adjustment
  round trips.

### Integrations, migration, API and automation — M06, M20–M21, M23

- [ ] **INT-001** Documented authenticated API, scoped tokens, idempotent
  requests, audit attribution, pagination and stable company identities.
- [ ] **INT-002** QuickBooks Desktop IIF import/export, QuickBooks Online
  company export migration, mappings, opening balances and round-trip checks.
- [ ] **INT-003** Migration paths for Xero, MYOB, Sage, Wave, Zoho and GnuCash
  where supported by the pinned SlowBooks baseline; preserve source evidence
  and reconcile the converted opening state.
- [ ] **INT-004** Payment and commerce connections: Stripe, PayPal, Square,
  e-commerce/marketplace sync, Salesforce/CRM, time tracking and field-service
  workflows, or documented Aera-supported equivalents.
- [ ] **INT-005** Optional AI/OCR for receipts, bills and checks; proposed
  categories, journal entries, reports and forecasts retain sources/confidence
  and require human approval for financial mutations.
- [ ] **INT-006** Optional Ollama local models, OpenClaw/MCP agents and a
  documented adapter for the user's Project Atlas where its interface allows;
  permission-scoped tools, user-owned credentials, safe fallback and fully
  usable no-AI workflows. AI may prepare sourced proposals, but sensitive
  accounting or filing actions require explicit human approval. Partial local
  Partial local stdio MCP CLI with OS-user attribution, one-company scope and
  viewer-only permissions, plus accrual report and human-reviewed proposal
  boundary code: `PROGRESS.md`, 2026-12-09 MCP server wiring. Native operation
  still depends on the unavailable GnuCash binding; OpenClaw registration
  instructions are in `docs/AI_INTEGRATION.md`. Ollama invocation, Project
  Atlas adapter, durable identities, and authenticated remote service remain
  open.
- [ ] **INT-007** Schedule/recurring automation, notifications, email delivery,
  PDF generation, saved templates, support diagnostics and external app
  interoperability.

## Coverage and progress

The current broad gate coverage is M00–M23; every feature above remains **Open**
until it has a verified acceptance result. `PROGRESS.md` is the chronological
implementation/evidence ledger. Add a stable child ID here whenever a gap is
found during coding or review, then link its test/evidence and commit when
accepted. Do not mark a whole feature family complete while any included
workflow is open.

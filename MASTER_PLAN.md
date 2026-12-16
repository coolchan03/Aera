# Aera master requirements
Windows desktop first; web and Android later, same authoritative ledger. Preserve GnuCash engine where practical. Baseline build/tests first. Company selection and simple setup; chart templates for businesses, HOAs, nonprofit and government. Single .aera file per company, autosave drafts and atomic posting, external rotating backups, crash recovery, optional app and file passwords, encryption by default for professional data, multiuser safe API, audit history, period locks. Never create silent imbalance/orphan accounts; reject invalid postings while preserving explicit repair and multicurrency handling.
Unified import inbox CSV XLSX QIF OFX QFX QBO IIF PDF clipboard, saved mappings, bank feeds SimpleFIN/Plaid, duplicate detection, statement completeness, matching and categorized review; reversible batches; OCR checks/receipts/bills with multiple attachments, source trace. Registers configurable columns, split-level customer/vendor/project/location/department/class/fund/custom dimensions. Invoice/bill matching partial/multiple payments, fees, refunds, deposits, clearing, AR/AP, customer/vendor tracking and forecasting, estimates and orders nonposting, inventory/job costing, fixed assets, leases, prepaid/accruals, intercompany/consolidation. True cash/accrual/tax basis reporting with reconciliation, not clearing date; detailed P&L/BS/GL/TB/cash flow, annual columns 2022/2023/etc, custom periods, by customer/vendor/project/location, custom rows/columns/formulas/filters, professional PDF/XLSX/CSV/HTML exports, cover pages, notes/footnotes, report templates and snapshots, budgets/forecasts and source-backed industry benchmarks. Accountant tools batch entry/reclassification, closing checklist, corrections, review notes, workpapers, check designer/printing, positive pay. Loan manager simple/compound fixed/variable interest, payment dates/fees/escrow, principal/interest allocation manual/suggested/automatic with lender reconciliation. Payroll employees, withholding, direct deposit integrations, federal/state/local payroll, W-2/W-3/W-4/W-9/1099/1096/940/941/944 and corrections, unemployment wage/contribution reports, sales/use tax state/local rates exemptions nexus returns and payments, historical rules. Sales-tax reports must show total sales, taxable sales and estimated tax by each sale's assigned location and jurisdiction, including travel/mobile sales, with source drilldown and explicit missing-location/rule flags. Vehicle mileage business/personal/commuting/other, trip logs odometers date purpose vehicle, annual business-use percentages, actual vehicle expenses vs mileage evidence, no duplicate deductions. Asset register acquisition and placed-in-service dates, depreciable/nondepreciable flag with reason, cost basis, business-use percentage, book depreciation, disposal dates/proceeds, improvements, separate tax attributes and federal/state depreciation schedules. Post-v1: export to Taxora with approved mappings and source IDs; import approved accounting adjustments only. AI OCR, categorization, review, report generation, Ollama/OpenClaw tool API; no unapproved financial actions.

## Purpose and immediate objective

Aera is a professional accounting application intended as a QuickBooks alternative. Deliver Aera Desktop on Windows first, then Aera Online for the web and Aera Mobile for Android, all using the same authoritative accounting service and ledger. Preserve the GnuCash accounting foundation where practical; evaluate other projects as isolated references rather than combining competing ledgers.

The original requirement outline above is retained verbatim. This expanded plan organizes that outline and the governing development rules. A listed requirement is not a claim that the feature is implemented. [FEATURE_PARITY.md](FEATURE_PARITY.md) is the running source-to-feature checklist for SlowBooks Pro 2026 and QuickBooks Desktop Enterprise Diamond; [FEATURE_ACCEPTANCE.json](FEATURE_ACCEPTANCE.json) contains implementation checks; [MILESTONES.md](MILESTONES.md) defines acceptance, and [PROGRESS.md](PROGRESS.md) records verified work and remaining blockers.

The immediate objective is a reliable native foundation with strict transaction validation and simple company management:

1. Preserve pinned upstream sources, notices and baseline evidence; complete the unchanged GnuCash build, upstream tests and Python-binding capability checks.
2. Require every journal to resolve real native accounts, preserve exact supported amounts and balance before mutation, and pass native read-back checks before publication. Reject invalid requests without adding imbalance or orphan accounts.
3. Create and open real GnuCash-backed companies through a small company service, with stable identity, validated settings and starter charts. Missing native runtime support must fail closed without creating a substitute book.
4. Prove create, valid posting, save and fresh-process reopen against the real native engine, then prove invalid requests and publication failures preserve the authoritative prior state.

The first implementation slice is deliberately limited to ordinary USD journals with a currency fraction of 100. Future multicurrency, lot/trading and business-subledger operations require their own native fixtures and controls. A passing pure validator, synthetic storage fixture or controlled native-API fixture does not satisfy the native accounting gate.

## Product and architecture contract

[ARCHITECTURE.md](ARCHITECTURE.md) is the current technical direction. GnuCash owns accounting state. A Python command service owns validation and publication policy; future online and mobile products use that same boundary. No import, payroll, AI, Taxora, UI or API route may bypass it.

The versioned .aera envelope holds an opaque native GnuCash XML snapshot and application records such as metadata, drafts, audit history and command receipts. It must not become an independent ledger with alternative posted balances. The service stages native work, checks exact values and identity sets, saves the candidate, and reopens those exact saved bytes in a fresh native process before publishing. Publication commits the native payload, audit event, idempotency receipt and any consumed draft revision atomically. Failed work preserves the preceding committed state.

A closed or exported company is one self-contained .aera file. Transient staging and database recovery files must be handled safely; they must never be deleted merely to make the directory appear to contain one file. Unknown format versions, migration, recovery and export behavior require explicit tests.

## Companies, drafts, security and controls

Provide simple company selection and setup, with create/open/rename workflows, stable company identity, fiscal settings and separate files for separate companies. Offer starter charts for ordinary businesses, HOAs, nonprofits and governmental organizations. Do not invent opening balances, overwrite an existing company, or imply that choosing a chart supplies all accounting or tax rules for that industry.

Autosave incomplete drafts without affecting posted balances. Preserve draft identity and revision through restart and reject stale edits. Posting consumes only the approved draft revision; a consumed draft identity must not be reused by a stale editor. Retried identical commands return their existing result, while reusing an identifier for changed content fails.

Require period locks, audit history, approved corrections and clear consequences for reconciled transactions. Corrections must preserve the original source and review trail. Explicit repair workflows and future multicurrency support must never become silent balancing shortcuts.

Professional data requires encryption by default, with optional application and company-file passwords, deliberate key management and recovery, and authorization appropriate to each action. Encryption must cover attachments, temporary native files, logs and backups as well as the main envelope. Provide external scheduled/rotating backups, recovery and verified restore. Plaintext development files do not meet this requirement.

**Exception (user decision):** company-file encryption is opt-in in the new-company setup, not on by default. The user chose this. Encryption-by-default remains the target for professional release; the setup must still offer encryption clearly and must not weaken other required account security.

Multiuser access belongs behind an authenticated owning service with roles, revisions, conflict handling and idempotency. Do not treat concurrent writes to a shared company file as a multiuser architecture. Relevant acceptance gates are M01-M04, M09 and M22.

## Desktop experience and source records

Use the required [UI UX Pro Max design system](design-system/aera/README.md) before interface work. Preserve its generated seed as provenance and follow the reviewed Aera desktop overrides. The product needs one unified navigation system, keyboard-first entry, compact accessible tables, configurable register columns, light/dark themes, optional accents and saved workspaces.

Support split-level customer, vendor, project, location, department, class, fund and custom dimensions. Preserve historical dimension/classification meaning when definitions change.

Transactions may have multiple receipt, check-image and bill attachments. Keep source identity, content hashes, row/page references where applicable, permissions and export/backup behavior. Provide check, voucher and payroll-check design/printing, numbering and reprint history, alignment controls and positive pay. These requirements span M05, M18 and the report/import gates; a design-system file alone is not an implemented interface.

## Import, banking and reconciliation

Provide one review inbox for CSV, XLSX, QIF, OFX, QFX, QBO, IIF, PDF and clipboard data. Support saved mappings and reusable import templates, automatic recognition with confidence and manual correction, OCR/extraction of receipts/checks/bills, categorized review, duplicate detection and statement-completeness checks.

Support SimpleFIN and optional Plaid bank connections with consent and isolated credentials. The always-on Server Edition can schedule repeat sync and recover interrupted jobs safely. Preserve the bank-provided date, amount, payee/memo and account/source identity; put new or changed activity in a review queue with vendor and account/category left for user confirmation. Suggestions may speed classification, but no uncertain or AI-generated category is silently posted. Repeated feeds and imports must be idempotent. Retain source evidence and distinguish duplicates, changed records and competing matches.

Match bank activity to invoices, bills, payments, fees, refunds, deposits and clearing activity. Review and approve batches through the common posting boundary; support traceable reversal and correction. Reconciliation must retain beginning/ending balance evidence and history, and detect late, changed or removed activity. These are M06-M08 requirements.

## Sales, purchases and operational accounting

Provide customer and vendor tracking, customer credit management, AR/AP, invoices, bills, credits, collections and payment histories. Track vendor W-9 records and 1099 eligibility with their supporting information. Support partial and multiple payments, merchant fees, deposits, refunds and clearing without losing settlement lineage. Generate token-scoped invoice payment links for Stripe, PayPal and Square without requiring Intuit Payments; validate provider callbacks, post receipts and fees to the proper invoice/ledger accounts idempotently, and reconcile provider settlements. Estimates and purchase orders remain nonposting until an appropriate accounting event is approved.

Plan inventory and job costing, fixed assets, leases, prepaid and accrual schedules, and intercompany/consolidation workflows. Customer/vendor/project/location analysis and forecasting must trace to the underlying accounting records. Industry modules need explicit rules and fixtures: HOA assessments/reserves/owner balances; nonprofit funds/restrictions/donor reporting; and scoped governmental fund and government-wide treatments.

M08, M14 and M19 cover the main modules. The acceptance matrix assigns prepaid/accrual schedules to M09, leases to M14, and intercompany/consolidation to M19. These are required future fixtures, not completed functionality.

## Reporting, financial packages and planning

Provide reconciled profit and loss, balance sheet, general ledger, trial balance and cash-flow reports, in summary and detail. Each figure must retain the source snapshot/revision, report definition, basis policy and exact native contributions needed to drill back to its transactions and attachments.

True cash, accrual and tax-basis reporting are separate policies. Cash recognition requires settlement lineage and tested handling of cross-year and partial settlements, credits, prepayments, fees and relevant inventory treatment. Bank clearing or reconciliation dates must not substitute for recognition rules. Tax-only adjustments remain separate from financial-book postings.

The universal report designer needs individual annual columns such as 2022, 2023 and later years, month/quarter/custom periods, comparisons, ratios and safe formulas. Support custom rows/columns/filters and grouping by customer, vendor, project, location, department, class, fund and custom dimensions. Retain reusable templates, saved definitions and report snapshots.

Export professional PDF, XLSX, CSV and HTML reports and financial packages, including cover pages, notes/footnotes and consistent presentation. Reconcile exported values to report contributions. Provide versioned budgets and forecasts, customer profitability/revenue and vendor spending analysis, and industry benchmarks with sources, dates, units and comparability limits. Let users define profit/profitability, minimum bank-balance and ROI goals with entity/period/baseline/target settings and source-linked progress. Provide management-accounting overhead allocation pools with versioned drivers such as labor hours, items/units, revenue and project use; report cost and profitability per hour, item, job and customer, and reconcile every allocation to its approved source pool with a reviewable reversal path.

M10-M12 govern this area. M12 explicitly requires all four export formats and reproducible saved-snapshot evidence.

## Accountant tools and loans

Provide batch entry, batch reclassification, adjusting entries, review notes, workpapers and a closing checklist. Every financial mutation must respect approval, period locks and provenance. Reclassification and correction must explain their effect on previously reviewed or reconciled records.

The loan manager needs original/beginning principal, simple and compound interest, fixed and variable rates, payment dates/frequencies, fees, escrow and extra principal. Support manual, suggested and approved automatic loan splitting across principal, interest and fees when reviewing imports. Reconcile the schedule and allocation to lender statements; do not silently expense principal. Retain changed assumptions and schedule history. Acceptance is defined by M09 and M13.

## Assets, vehicles and tax evidence

The asset register must retain acquisition and placed-in-service dates; a depreciable/nondepreciable flag and reason; cost basis and improvements; business-use percentage; book depreciation; and disposal dates/proceeds. Keep book accounting separate from tax attributes and federal/state depreciation schedules. Preserve source evidence and year-specific treatment rather than inventing missing classifications.

Track vehicles and trips with stable IDs, odometers, dates, purpose, distance/unit and business/personal/commuting/other classification. Produce annual business-use percentages and retain supporting evidence. Track actual vehicle expenses separately from mileage and prevent silent duplicate deductions. M14 and M15 cover these requirements; transfer to Taxora is deferred to post-v1 under M20.

## Payroll and statutory coverage

Plan employee records, earnings, withholding, deductions, overtime/benefits, payroll checks, direct-deposit integrations, liabilities, approvals, payments and corrections. Payroll journals use the same validated posting boundary.

Required statutory scope includes federal/state/local payroll; W-2, W-3, W-4, W-9, 1099, 1096, 940, 941 and 944 records/forms and corrections; state unemployment wage/contribution reporting; and sales/use tax rates, exemptions, nexus, returns and payments. Provide sales-tax liability reports by jurisdiction and period, reconcile them to sales and ledger balances, prepare return schedules/filing packages, and support user-approved e-file/e-pay where providers and jurisdictions permit, retaining confirmations and amendments. When electronic filing is unavailable, provide exportable schedules and a filing checklist. Historical effective rules, jurisdictions, periods and filing histories must be explicit.

A requirement list is not coverage evidence. Maintain a verified jurisdiction/form/version matrix and authoritative fixtures before enabling or advertising a supported treatment. Do not claim nationwide tax coverage or current filing support from source acquisition, templates or draft schemas. M16-M17 remain acceptance gates.

## Taxora interoperability

**Deferred to a post-v1 release at the user's direction.** Aera's first release
does not depend on Taxora being complete. Keep the existing schemas and draft
contract as future-version design material; do not spend first-release work on
the exchange or adjustment adapter until Taxora can adopt and verify the shared
contract.

Follow [INTEGRATION_SPEC.md](INTEGRATION_SPEC.md), [the transfer schema](schemas/taxora-transfer-v1.schema.json) and [the adjustment schema](schemas/taxora-adjustment-v1.schema.json). They are draft contracts until both products adopt the same version and pass shared fixtures.

Exports must preserve permanent company/client/package IDs, year/period/basis/currency, source generation and native hash, approved mappings and native account/transaction/split identities. Required sections cover adjusted trial balance, accounts/mappings, transactions, assets and placed-in-service/depreciation attributes, vehicles/mileage, actual vehicle expenses, payroll, ownership and supporting records. Distinguish unavailable data, not-applicable data and a legitimate empty list.

Returned accounting AJEs are proposals. Check the company and source snapshot, stale exports, changed-content collisions and duplicate retries; obtain local approval and apply the common validator, period locks, generation check and idempotency contract. Taxora's remote approval field cannot grant local posting authority. Tax-only proposals stay in separate tax overlays; converting one to a financial-book adjustment requires separate review and approval. M20 defines the post-v1 release gate.

## Optional AI and automation

Accounting must remain usable without AI. Offer local-first Ollama integration, permission-scoped OpenClaw/MCP tools, and a documented adapter for the user's Project Atlas if its supported interface permits, for OCR/extraction, categorization, review, research, journal proposals, reports and forecasts.

Keep source evidence and confidence with proposals. Deterministic checks must reject invented balances, unsupported rules, invalid mappings and invalid postings. Sensitive actions require human approval; no AI output may silently post, pay, file, change permissions or bypass the shared accounting service. M21 governs these capabilities.

## Delivery, evidence and unresolved decisions

Use [FOUNDATION_PLAN.md](FOUNDATION_PLAN.md) for the immediate execution sequence, [MILESTONES.md](MILESTONES.md) for observable acceptance and [PROGRESS.md](PROGRESS.md) for actual results. Preserve the distinction between pure tests, synthetic SQLite tests, controlled native-API fixtures, real native round trips and upstream build/test evidence.

Keep development files, sources, caches, toolchains and synthetic company data on P:. Use isolated worktrees and preserve concurrent work. Never commit client data, credentials or proprietary reference material. REA is limited to authorized interoperability research, with no copied proprietary code or assets.

The unchanged native baseline is documented in [GNUCash baseline notes](docs/GNUCASH_BASELINE.md). The [upstream review](docs/UPSTREAM_REVIEW.md) records pins, retained notices, isolated references and unresolved compatibility questions; it is not blanket clearance to combine or distribute their code. The whole-Aera distribution license and final packaging model remain decisions to resolve before release, including compatibility of the exact GnuCash component/distribution and bundled dependencies. Do not infer a combined application license from a development tool or a repository label.

Web/Android parity, offline draft conflict handling, reproducible signed distributions, migration/rollback, installer/uninstaller behavior, accessibility/performance/storage testing, safe upgrades and restore belong to M22-M23. A professional release requires the applicable financial, native-runtime, recovery, security and licensing gates to pass; no complete product milestone is accepted merely because this plan or a development checkpoint exists.

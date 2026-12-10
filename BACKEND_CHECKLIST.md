# Aera acceptance checklist (generated from FEATURE_ACCEPTANCE.json)

Scope note: these gates cover the whole product (M00-M23), not only the redesign spec or the backend. Status key: [ ] open; [x] accepted with evidence.

## M00 Repository and native baseline
- [x] M00.01 Inventory branches and preserve dirty worktrees (evidence: `evidence/backend-checklist/worktree-inventory.json` on `codex/backend-setup`; 2 tests passed; implementation commit `3c37501da43dad8c32ad8e5627c709a386314466`)
- [x] M00.02 Verify upstream release identity, archive digest and license notices (evidence: `evidence/backend-checklist/upstream-v2.32.0.json` on `codex/backend-setup`; 1,974 release files matched the source archive; SHA-256 `a9703d5960cb2a2262d81022b1a4dcd116b8a72e81efa42fa2c3dab90dec2838`; verifier tests passed; implementation commit `7db13985b202637a1572d308379363a17895a7bd`)
- [x] M00.03 Build unchanged SlowBooks and run upstream regressions (evidence: `evidence/backend-checklist/m00-03-regression-results.json` and three retained logs on `codex/backend-setup`; Aera branch suite 14,216 passed, 179 declared skips, 4 exFAT-specific deselections; relay regression 132 passed and exFAT viewer suite 15 passed; evidence verifier 3 tests passed; implementation commits `9b8ac7b04723fb086eaba9343824bb4e273ed436`, `42d922282cc3d43e82c57445f033622e32597a7e`; acceptance commit `1cdcfe8981afa3c81fa723745728ac3e08b78a16`)
- [x] M00.04 Launch the unchanged desktop application with isolated synthetic data (evidence: `evidence/backend-checklist/m00-04-desktop-smoke.json` and retained log on `codex/backend-setup`; v2.32.0 synthetic company, HTTP 200, PDF signature, encrypted SQLite readback; 2 evidence checks passed; implementation commit `0d2aeadd27222375ce128c0a52cab60232fcb3b1`)
- [x] M00.05 Recover GnuCash build and bindings evidence under its original revision (evidence on `codex/backend-setup`: pinned GnuCash 5.17 build/install; runtime `gnc_build_id()` matches source revision; configured CTest 82/84 and manual bindings 85/87 passed, with known Windows limitations retained explicitly; evidence verifier 2 tests passed; evidence commit `3affef1dfa60c0d3e40bce96ad4f5a61dbe9293e`; acceptance commit `bcc75d426dfb84f3591efa01adcc15d3f6a2a0b4`)

## M01 Strict native journals
- [x] M01.01 Post a balanced receipt and verify exact splits and balances after fresh-process reopen (evidence: real GnuCash 5.17 integration `tests/test_native.py::NativeIntegrationTests::test_create_post_save_reopen_and_invalid_post_preserve_native_book`; $125.25 receipt reopened in fresh native workers, exact cash/income splits and cash balance independently compared to 12,525 cents; company generation and opaque native payload preserved on rejected unbalanced entry; 48 focused tests passed, 1 skipped, 42 subtests; implementation commits `87d16c0` (backend module loading/environment) and `fab90f8` (pinned build identity))
- [x] M01.02 Reject invalid dates, periods, precision, references and unbalanced entries without mutation (evidence: real GnuCash 5.17 integration now rejects invalid calendar date, closed-period entry, over-precision amount, unknown account UUID and unbalanced entry; the authoritative `.aera` bytes are SHA-comparable byte-for-byte before/after each rejected post; `tests/test_native.py::NativeIntegrationTests::test_create_post_save_reopen_and_invalid_post_preserve_native_book` passed; focused validations 64 passed, 1 skipped, 78 subtests; implementation commit `962bab7`)
- [x] M01.03 Reject mismatched units, imbalance and orphan splits before publication (evidence: validator and native readback reject foreign transaction currency/fraction and account commodity/SCU mismatch; precommit and reopened-book integrity checks require exact balanced splits attached to known accounts; malformed native fixtures verify unbalanced transaction and orphan split fail closed; real unbalanced command left `.aera` bytes unchanged; focused native/validation/company set 65 passed, 1 skipped, 80 subtests; implementation/evidence commit `bb75a15`)
- [x] M01.04 Exercise each posting producer through the common journal boundary (evidence: command-producing bank feeds, processor payments and overhead allocation are verified through `CompanyService.post` with exact independently expected validated split cents; existing route tests exercise direct journals, reviewed batches, Taxora adjustments, AR invoices/customer receipts/vendor bills/vendor payments, sales-tax remittances, inventory receipts and reviewed import/reversal batches through the common service boundary; producer regression suite 173 passed, 27 subtests; implementation/evidence commit `ceaf9fe`; real native boundary separately verified by M01.01)
- [x] M01.05 Verify explicitly supported multicurrency and lot operations with separate fixtures (evidence: this journal version explicitly supports single-currency USD postings and no lot-linked transactions; separate worker-state fixtures reject a foreign-currency transaction and a lot-linked split, while existing validator/native tests cover foreign transaction/account currencies, precision mismatch and value/amount mismatch; 35 native/validation tests passed, 1 skipped, 55 subtests; evidence commit `7b31cea`; feature remains explicitly unsupported rather than silently accepted)

## M02 Simplified companies
- [x] M02.01 Create companies for each starter chart without invented opening balances (legacy entity families verified through real `/api/companies` + SQLite: default, sole proprietor, partnerships, LLP, C/S corporation, and all LLC election states, exact account-number/equity blocks, zero balances/no transactions; 20 tests; commit `d1670ce`. Core Aera native GnuCash 5.17 verified all four starter charts (`business`, `hoa`, `nonprofit`, `government`) by independently specified complete account-code sets, zero transactions, and zero balances on every account; 2 integration tests passed, 4 template subtests passed; evidence commit `36cd6ff`).
- [x] M02.02 Select, open and rename two companies and retain their separate IDs (real GnuCash 5.17 books for two companies reopened via fresh workers; distinct company IDs persisted through selection, rename, reopening and `list_companies`; 1 integration test passed; evidence commit `36cd6ff`)
- [x] M02.03 Reject duplicate destinations, invalid fiscal settings and unknown versions (service-level tests prove duplicate destinations preserve original bytes and never call native creation; months 0, 13 and bool reject without creating files; unsupported version 999 fails closed and preserves file bytes; malformed SQLite is normalized to `CompanyFormatError`; 4 focused tests passed, 9 subtests passed; evidence commit `203749b`)
- [x] M02.04 Migrate and reopen a single exported company with the same accounting state (real GnuCash 5.17 book posted a $73.19 receipt, exported as authenticated company backup and restored to a fresh path; company ID/name, generation, native payload, exact native balances/transactions, and source audit history preserved; expected restore audit event appended; independently checked cash at 7,319 cents; 1 native integration test passed; evidence commit `3caaac6`)

## M03 Autosave and recovery
- [x] M03.01 Recover an incomplete draft after forced exit with unchanged balances (real native company; child process saved an incomplete draft and terminated via `os._exit(23)`; fresh process reopened revision 1 while generation, native payload, transaction list and all exact balances remained unchanged; independently compared native snapshot before/after; 1 native integration test passed; evidence commit `94b1391`)
- [x] M03.02 Reject stale edits and resurrection of a consumed draft (real GnuCash-backed company; stale revision rejected while newer draft preserved, current revision posted once, consumed draft ID rejected after reopen; exact $8.42 cash balance independently checked; 1 native integration test passed; evidence commit `3b055db`)
- [x] M03.03 Commit exact draft revision, journal, audit and receipt together (storage transaction acceptance verifies candidate payload/generation, journal audit, durable receipt, draft removal, and retired ID all commit as one unit; 1 focused test passed; evidence commit `bf6008a`)
- [x] M03.04 Interrupt publication and verify complete recovery to the old or new revision (child process `os._exit(29)` after transactional publication writes; reopen verified either complete old draft/no receipt/no journal or complete new payload/receipt/journal/no draft/retired ID, rejecting mixed states; 1 fault-injection test passed; evidence commit `bf6008a`)

## M04 Security and backup
- [x] M04.01 Verify professional file, staging, attachments and backup encryption (authenticated company-file encryption hides SQLite and verifies wrong-key/tamper/key rotation; encrypted attachment metadata/content round-trip and key rotation; encrypted backup restore, tamper rejection and rotation; native staging encrypts and verifies new EFS files before payload/request writes and fails closed on unsupported locations; 61 focused storage, attachment, backup, CLI and staging tests passed; implementation commits `2b780f8`, `5a70586`, `734c783`, `33ef670`)
- [x] M04.02 Exercise application and company authentication, wrong key, tampering, key rotation and recovery (durable app sign-in, scoped role sessions, idle/absolute expiry, password rotation/admin reset and revocation; company-file wrong-key/tamper/key rotation plus encrypted backup restore; authentication/storage/permissions/recovery suite 78 passed, 12 subtests; implementation commits `9cd063a`, `7368f7e`, existing encrypted-company evidence `33ef670`)
- [x] M04.03 Reject unauthorized actions through the service (viewer denied company rename and journal post before native engine invocation; company bytes and generation unchanged; 1 focused service test passed plus scoped permissions suites; evidence commit `33ef670`)
- [x] M04.04 Rotate scheduled external backups and restore a live company in isolation (real GnuCash 5.17 company, two verified rotating encrypted backups, latest restored to isolated path with same company ID/generation/native balances; exact $19.37 cash independently checked; 1 native integration test passed; evidence commit `33ef670`)

## M05 Professional desktop UI
- [ ] M05.01 Navigate real company workflows using one keyboard-accessible navigation system
- [ ] M05.02 Edit and persist register columns, workspace, theme and accent
- [ ] M05.03 Inspect compact tables, focus, labels and contrast against the reviewed design system

## M06 Import inbox
- [x] M06.01 Import each supported format with preserved source hash and row or page (CSV, QIF, OFX, IIF, XLSX and PDF synthetic files; exact canonical source hashes and row/page references persisted and compared after SQLite reopen; 1 combined test plus full import suite 59 passed; evidence commit `4d44536`)
- [x] M06.02 Recognize layouts, correct uncertain mappings and reuse the saved mapping (unknown-extension content detection flags manual review; saved mapping is persisted, reused after restart, and preserves original source hash and row location; 3 focused tests passed; evidence commit `53bf519`)
- [x] M06.03 Flag duplicate and conflicting candidates and missing statement activity (durable cross-inbox tests classify duplicates and same-source content conflicts; statement reconciliation reports unexplained $2.75 activity and rejects wrong ending balance after restart; full import suite 59 passed; evidence commits `4d44536`, `53bf519`)
- [x] M06.04 Review, post and reverse a batch with traceable source links (real GnuCash company, two reviewed CSV rows, unique durable source-linked receipts and native transactions, reversal retried through CompanyService; four total transactions remain traceable and exact cash returns to zero; 1 native integration test passed; evidence commit `015b91b`)

## M07 Bank feeds and reconciliation
- [x] M07.01 Authorize SimpleFIN and optional Plaid separately and isolate tokens (51 bank-feed/scheduler tests pass; distinct adapters, explicit provider/account consent, company authorization before credential resolution, external secret references, and no persisted token exposure)
- [x] M07.02 Repeat a synthetic feed sync without duplicate transactions (durable sync retry after restart returns the same batch, leaves one sync/review transaction, and rejects changed content under the reused sync ID; bank-feed suite passed 51 tests)
- [x] M07.03 Close a statement and reproduce its historical reconciliation report (synthetic statement beginning $10.00, ending $14.00, +$4.00 activity ties; source ID and full reconciliation record survive SQLite reopen; identical retry returns original; changed balances reject; 51 feed tests passed)
- [x] M07.04 Detect later additions, deletions and changes against reconciled balances (sync comparison distinguishes added/deleted/changed IDs, identifies posted rows and affected reconciliations, persists discrepancy history across restart, and deduplicates identical comparison retries; 51 feed tests passed)
- [x] M07.05 Review bank-feed transactions, assign vendor and account/category, and approve posting without silently accepting guesses (unclassified rows remain `needs_review`; explicit vendor/category/ledger account/reviewer/review ID required; review stays `not_posted` until CompanyService posting; viewer denied classification; bank-feed/scheduler suites 51 passed)

## M08 AR/AP and matching
- [x] M08.01 Create customers, vendors, invoices and bills and reconcile open balances (native GnuCash 5.17 customer invoice and approved vendor bill posted, partially settled, reopened, and matched to $60 AR / $30 AP; 72 focused tests passed; evidence commit `140740e`)
- [x] M08.02 Apply partial and multiple payments, credits, refunds, deposits and merchant fees with settlement lineage (native customer/vendor partial settlements tied to exact ledger cents; AR/AP regression suite covers multiple allocations, credits, refunds, deposits, fees, reversals and durable source lineage; 72 focused tests passed; evidence commit `140740e`)
- [x] M08.03 Verify estimates and purchase orders leave journals unchanged (native GnuCash generation, payload, transaction list and balances byte/logically unchanged after durable estimate and purchase-order creation; 59 AR/AP/native focused tests passed; evidence commit `f4b0a40`)
- [x] M08.04 Verify customer collections, credit and vendor W-9 and 1099 eligibility records (overdue collection contacts persist across SQLite reopen without changing the $200 open balance; source-backed W-9 history gates vendor 1099 eligibility; 68 AR/AP/counterparty tests passed; evidence commit `b4870f6`)
- [x] M08.05 Collect an invoice through Stripe, PayPal and Square links and reconcile verified callbacks without Intuit Payments or duplicate ledger postings (three synthetic verified provider callbacks produced one native posting each; exact $75 cash / $25 AR and $100 revenue after fresh reopen; provider receipts persisted and retries were idempotent; 8 focused tests passed; evidence commit `f0e4ca0`)

## M09 Accountant controls and schedules
- [x] M09.01 Batch enter and reclassify with explicit approval and period locks (real GnuCash 5.17 batch rejected before approval, approved reclassification posted exactly $125.25, later locked-period batch rejected with unchanged company snapshot; exact BANK/EQUITY cents independently checked; 1 native integration test passed; evidence commit `0bee3d0`)
- [x] M09.02 Reverse and replace an entry and disclose consequences for reconciliation (`CompanyService.prepare_transaction_reversal` builds exact opposite splits from native read-back, validates date/period and exposes every matched statement/status before posting; synthetic service workflow posted $125.25 reversal as exact -$125.25/+125.25, then the $120.00 correction as +$120/-$120; source statement was independently tied at $10 + $125.25 = $135.25 and flagged for review; full suite 856 passed, 12 environment-gated skips; implementation commit `5a70586`; engine-double evidence, not native GnuCash integration)
- [x] M09.03 Recover close checklists, workpapers, notes and historical dimension assignments (company-keyed SQLite snapshots retain checklist event history, source-linked workpapers with content hashes, reviewer notes and immutable effective-dated dimension history; fresh-book reopen preserved finalized close, exact workpaper/notes, and North shop→South shop as-of values; stale writers and tampered snapshots reject; full suite 859 passed, 12 skipped; implementation commit `3b261b8`)
- [x] M09.04 Reconcile prepaid and accrual schedules across period boundaries, revisions and duplicate runs (native GnuCash 5.17 posted December prepaid funding $100 and January release $25, plus December accrual $250 and January settlement $100; fresh company and schedule-store reopen retained exact $75 prepaid asset and $150 accrual liability balances; independent exact-rational checks tied all four balanced journal entries, idempotent retry returned the original receipt without a fifth post, and duplicate release run was rejected; complete Aera suite including native integration: 866 passed; implementation/evidence commit `aa7346c`)

## M10 Core reports and basis
- [x] M10.01 Reconcile each core statement to the same committed ledger (evidence: SlowBooks-based app tests/test_m10_statement_reconciliation.py, branch claude/aera-ui-redesign commit 5c8d55d; P&L net income = Balance Sheet equity = Cash Flow net income = 460.00)
- [x] M10.02 Drill a summary total through detailed splits to source evidence (evidence: SlowBooks-based app tests/test_m10_drill_to_source.py, branch claude/aera-ui-redesign commit d5c01c2; P&L income 345.50 = drill-down period net, both source transactions listed)
- [ ] M10.03 Verify cash and accrual across cross-year partial settlements, credits, prepayments, inventory and fees (blocked: accrual reports use native split dates; AR/AP posting intents retain payment dates but no durable, account-level allocation maps accrual revenue/expense splits to cash events; schedule entries lack cash-source/posting linkage; inventory receipt and COGS-sale postings lack complete settlement/recognition lineage. Cash basis must remain rejected until those source mappings exist.)
- [x] M10.04 Toggle cleared status and preserve recognition (evidence: SlowBooks-based app tests/test_m10_cleared_toggle.py, branch claude/aera-ui-redesign commit 3f45ca6; P&L and Balance Sheet unchanged across on and off)
- [ ] M10.05 Reconcile tax basis through separate overlays (blocked: Taxora `tax_only` proposals are explicitly rejected from the financial journal, but Aera has no durable tax-overlay store, approval/history flow, or report provider that applies dated tax-only adjustments and reconciles them to book basis.)

## M11 Universal report designer
- [x] M11.01 Render annual 2022–2025, monthly, quarterly and arbitrary comparative periods (evidence: SlowBooks-based app tests/test_m11_period_columns.py, branch claude/aera-ui-redesign commit 458d69a; column totals equal the plain statement for each period)
- [ ] M11.02 Filter and group by each standard and custom split dimension (partial: `ReportEngine` supports arbitrary string dimension filters/grouping, but `build_native_report` emits no dimensions because journal/native split data has no persisted project/customer/location/class/fund mappings; native reports therefore cannot yet satisfy this gate.)
- [x] M11.03 Evaluate ratios and safe formulas and reject invalid formulas (evidence: SlowBooks-based app tests/test_m11_ratio_formulas.py, branch claude/aera-ui-redesign commit bdb3b34; gross margin 100% from real P&L rows, zero divisor gives null, unsafe formulas get 422)
- [x] M11.04 Save and reopen report definitions, layouts and templates with identical results (evidence: SlowBooks-based app tests/test_m11_saved_template_reopen.py, branch claude/aera-ui-redesign commit 4ed15d5; saved P&L template reopens with the same parameters and identical tree and total)
- [ ] M11.05 Allocate reviewed overhead pools by versioned drivers and reconcile allocated costs per hour, item, job and customer back to source totals (partial: in-memory reviewed pools, driver observations, versioned drivers, exact cent allocations, reversals and balanced journal commands exist for labor_hours/units/revenue/project_usage; durable reopen, full four-target profitability rollup and native end-to-end allocation evidence remain open.)

## M12 Financial packages and planning
- [ ] M12.01 Reconcile each PDF, XLSX, CSV and HTML export to the saved snapshot (partial: all formats are generated from one immutable `ReportSnapshot`; the ZIP manifest binds basis, generation, book hash, period and per-file SHA-256, but there is no format parser/round-trip check that independently compares each rendered statement total and source row to the saved snapshot.)
- [ ] M12.02 Verify CSV Unicode and quoting and HTML escaping (partial: added regression coverage confirms CSV preserves Unicode, commas, quotes and embedded newlines and HTML/XLSX escape markup; PDF currently replaces non-ASCII characters with `?`, so whole-package Unicode support remains open.)
- [ ] M12.03 Reproduce a package with cover, notes and statement footnotes (open: package notes are manifest-only; no cover/notes page or statement footnote model and no source-linked reproducibility fixture exist.)
- [ ] M12.04 Compare versioned budgets and forecasts including customer profitability and vendor spending (partial: PlanningBook supports source-backed customer profitability and a straight-line vendor spend projection; it has no versioned budget/forecast objects or comparison/revision history, and is memory-only.)
- [ ] M12.05 Inspect source, date, unit and comparability for each benchmark (partial: `PlanningBook.add_benchmark` requires and retains source, observed date, unit, and comparability limits with duplicate ID/source checks; benchmarks are memory-only and have no durable reopen/report audit.)
- [ ] M12.06 Set profitability, minimum cash/bank-balance and ROI goals and verify source-linked progress against actuals and forecasts (partial: versioned net-profit/cash/ROI goals and source IDs exist; balance observations must be supplied separately, goals/evaluations are memory-only, and forecasts are not integrated into goal progress.)

## M13 Loan manager
- [ ] M13.01 Reconcile simple and compound schedules with fixed and variable rates
- [ ] M13.02 Apply fees, escrow and extra principal to the correct schedule periods
- [ ] M13.03 Verify manual, suggested and approved automatic splits against a lender statement
- [ ] M13.04 Preserve revised terms and historical schedules

## M14 Assets, depreciation and leases
- [ ] M14.01 Track acquisition, service, improvements, business use and disposal independently
- [ ] M14.02 Enforce depreciable classification with reason and reconcile book depreciation to journals
- [ ] M14.03 Trace year-specific federal and state tax schedules separately from book entries
- [ ] M14.04 Reconcile lease commencement, payments, modifications and termination to declared terms

## M15 Vehicles and mileage
- [x] M15.01 Record dated vehicle trips, odometers, units, purpose and all four categories (dated trips, odometer delta checks, mile/kilometer units, business/personal/commuting/other classifications and source uniqueness; 23 focused tests passed; implementation commit `9bd8014`)
- [x] M15.02 Verify annual business use against independently totaled distances (annual purpose totals and business-use percent independently checked; 160.9344 km business / 289.68192 km total = 55.56%; 160.9344 km converts to 100 miles for a $67.00 deduction at $0.67/mile; 23 focused tests passed; implementation commit `9bd8014`)
- [ ] M15.03 Reconcile actual expenses to sources and flag duplicate deduction evidence (partial: mileage/actual expense methods are explicit and shared source IDs are rejected; there is no durable source-receipt reconciliation or complete duplicate deduction audit across expenses.)

## M16 Payroll operations
- [ ] M16.01 Create employee records and apply effective-dated pay, overtime, benefits and deductions (partial: employee identity/status, earnings, deductions, payroll calculations and explicit tax rules exist; effective-dated employee compensation/benefit election history and durable persistence remain open.)
- [ ] M16.02 Review and approve payroll, checks and direct-deposit instructions (partial: approval-gated runs and consented tokenized direct-deposit instructions exist; payroll books are memory-only and check/direct-deposit execution is not integrated.)
- [ ] M16.03 Reconcile journals, liabilities and payments (partial: run-linked payments/liabilities and source records exist; native journal posting/tie-out and durable re-open are not integrated.)
- [ ] M16.04 Correct a paid run without losing the original audit trail (partial: run corrections preserve and link the original record; native correction journal tie-out and durable correction history remain open.)

## M17 Statutory forms and taxes
- [ ] M17.01 Validate each required federal form and correction against a dated authoritative fixture (partial: 940/941/944 draft calculators and filing corrections/coverage records exist with 2026-specific inputs; official dated fixtures and complete federal form/correction coverage are not evidenced.)
- [ ] M17.02 Verify withholding and unemployment wage and contribution reports by jurisdiction and period (partial: source-linked jurisdiction-period workpaper builders and effective-dated tax rule inputs exist; jurisdictional authoritative fixtures and durable histories remain open.)
- [ ] M17.03 Reconcile sales and use taxes, local rates, exemptions, nexus, returns and payments (partial: effective-dated rates, sales/use calculations, exemptions/certificates, nexus, filing histories and approved filing receipts exist; jurisdiction-wide completeness and native ledger reconciliation remain open.)
- [ ] M17.04 Preserve historical rules and filing records and reject unsupported coverage (partial: rules and filing amendments retain in-memory history, unsupported rates/nexus/coverage fail closed; durable reopen and broader authoritative jurisdiction coverage remain open.)
- [ ] M17.05 Generate and reconcile sales-tax reports and filing packages by jurisdiction, period and assigned sale location; show total and taxable sales plus estimated tax, drill to sources, flag missing/unsupported locations or rules, retain user-approved receipts and support export when e-filing is unavailable (partial: location report reconciles total/taxable/exempt sales and seller/marketplace tax to the jurisdiction summary, drills to activity/source IDs, flags unassigned activities, and is included in the review package; 74 focused tests pass; implementation commit `4975b45`; in-memory persistence, native ledger tie-out and official jurisdiction/package coverage remain open.)

## M18 Checks and source records
- [ ] M18.01 Design, align and print checks, vouchers and payroll checks (partial: payroll check issue and check register records exist; no configurable check layout, printer alignment or print output workflow.)
- [ ] M18.02 Preserve numbering and reprint history and reconcile positive pay (partial: in-memory check numbering uniqueness, issue/void/clear history, reprint history and positive-pay export exist; durable numbering and statement-file reconciliation remain open.)
- [x] M18.03 Attach several receipt, bill and check images with stable hashes (encrypted company-scoped attachment store supports multiple transaction-linked files, stable SHA-256, tamper checks and export; fresh reopen/access/export tests passed, 21 focused tests; implementation commit `734c783`)
- [ ] M18.04 Enforce access and verify source links after backup, restore and export (partial: company-scoped authorization, encrypted attachment reopen, content-hash verification and authorized export pass; source links have not been verified through full company backup/restore.)

## M19 Industry/fund and group accounting
- [ ] M19.01 Reconcile inventory and job costs to ordinary business books (partial: durable FIFO inventory and purchase-receipt posting/GRNI clearing, with source-backed job cost reports and cost-code budgets, exist; native item-sale/COGS recognition and native report dimensions/job-cost bridge remain open.)
- [ ] M19.02 Reconcile HOA assessments, reserves and owner balances (partial: source-backed assessments, payments, reversals and reserve tracking exist; HOA book is in-memory and lacks native ledger tie-out.)
- [ ] M19.03 Reconcile nonprofit restrictions, funds and donor reports (partial: donor/fund restrictions, releases, reversals and source reports exist; fund book is in-memory and lacks native ledger tie-out.)
- [ ] M19.04 Reconcile governmental funds and government-wide results for declared treatments (partial: fund type/basis classification and source-linked conversion reconciliation exist; government book is in-memory and lacks native fund ledger integration.)
- [ ] M19.05 Match reciprocal intercompany balances with identity, timing and currency (partial: source-backed reciprocal records reconcile by entities, exact amount, currency and dates; no native multi-company balance extraction or durable group book.)
- [ ] M19.06 Consolidate and reverse approved eliminations without altering constituent books (partial: approved source-linked eliminations/reversals work on supplied balance maps and do not mutate company files; no durable consolidation package or native multi-company evidence.)

## M20 Taxora round trip
- [ ] M20.01 Validate exact IDs, version, period, basis, currency and committed source hash
- [ ] M20.02 Tie adjusted trial balance, transactions, mappings and split provenance to the source
- [ ] M20.03 Transfer assets, depreciation, payroll, ownership, vehicles, expenses and authorized evidence
- [ ] M20.04 Reject stale, mixed-company, unapproved and closed-period proposals
- [ ] M20.05 Verify retry, changed-content collision and persisted local approval
- [ ] M20.06 Apply financial adjustments through the ledger and keep tax-only overlays separate

## M21 Optional AI and automation
- [ ] M21.01 Complete core workflows with AI and network disabled
- [ ] M21.02 Trace OCR, categorization, review, research, journal, report and forecast proposals to evidence
- [ ] M21.03 Reject fabricated or invalid output deterministically
- [ ] M21.04 Restrict OpenClaw MCP permissions and require human authorization for sensitive actions
- [ ] M21.05 Connect supported Ollama, OpenClaw/MCP and Project Atlas interfaces with scoped credentials and safe no-AI fallback

## M22 Online/mobile and multiuser
- [ ] M22.01 Exercise the same ledger commands from web and Android
- [ ] M22.02 Enforce roles and serialize conflicting writes at the service
- [ ] M22.03 Preserve offline draft conflicts and verify replay idempotency and recovery
- [ ] M22.04 Run consented bank-feed synchronization on the server and recover safely after service or network interruption

## M23 Release and operations
- [ ] M23.01 Build reproducible signed Windows distributions and verify installer and uninstaller
- [ ] M23.02 Upgrade, roll back and restore a synthetic company
- [ ] M23.03 Exercise accessibility, performance and storage stress with retained results
- [ ] M23.04 Audit source, notices, dependency pins and redacted diagnostics
- [ ] M23.05 Verify financial and security release gates before professional release


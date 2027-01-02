# Progress
## 2026-12-25 owner requests after trying the browser edition

- Bank review: tick several lines; set a category, exclude or restore them; Excluded list.
- Import: any CSV or Excel layout, choosing header row and columns with a preview.
- Voiding moved to the register, journal (web) and reconcile screens.
- Employees: additional states or employers, picked per pay run. One pay line is one state; splitting one
  paycheck between states and per-state W-2 boxes are not built.
- Checked on Linux: full suite passed; web bank screen driven in a browser on the Pages build.

## 2026-11-30 foundation session
Verified local initial commit 82980c38d3e649585eca023ec0c318d5137c46ae and reachable empty remote. Read all six required files. Three isolated worktrees created under P:\AI Projects\Aera-workspaces.
Implemented immutable posting commands, exact decimal validation, canonical command IDs, native date/text limits, account ownership/status/commodity checks, inclusive period locks, nonposting rejection and deterministic request hashing.
Validation evidence: 17 tests passing after initial RED and independent-review regression RED/GREEN. See evidence/validation-red.txt, validation-green.txt, validation-boundaries-red.txt and validation-boundaries-green.txt.
Architecture: native GnuCash remains the sole engine; the .aera envelope stores opaque native snapshots plus application records, not an independent ledger.
In progress: transactional envelope/draft tests; simplified company/native adapter; complete source/license acquisition; UI UX Pro Max installation/design system; unchanged GnuCash build and upstream tests. None of those native/product gates is claimed complete yet.
Environment: P: small-file operations are unusually slow and New Tunnel intermittently times out. Work stays on P:. No filesystem repair, C: toolchain installation or global Git configuration change.


## Storage format v2 checkpoint

Date: 2026-11-30 (America/Chicago). This is a development checkpoint; no complete product milestone is accepted.

- Published foundation commit: 031e031c15041d5a522600f0e01b4f30e47d0359; remote main was verified at that exact commit.
- Implemented a SQLite envelope holding opaque GnuCash-produced bytes, metadata, drafts, audit events and command receipts. There is no secondary ledger. Format v2 retires posted draft identifiers permanently, preventing stale editors from reusing a consumed revision lifetime.
- Verified 17 strict-validator tests plus two real SQLite in-memory draft/rollback tests. A separate real-disk smoke test passed in 478.207 seconds and reopened the written company file after publication. Evidence and per-file SHA-256 values are recorded in evidence/storage-verification.json.
- The disk fixture contains explicitly synthetic opaque bytes. It proves envelope behavior only; native GnuCash creation, posting and serialized-book reopening are not yet verified. Full disk suite, process-crash/power-loss behavior, encryption and production multi-user acceptance remain open.
- Draft Taxora JSON contracts now distinguish financial transfers, availability states, approved adjustment proposals and tax-only overlays. These are draft interface artifacts; no end-to-end Taxora transfer is claimed. Cross-record and accounting validation are still required.
- P: filesystem operations are severely delayed: a focused disk test took approximately eight minutes and prior suites were stopped after extended I/O stalls. Durability settings were retained, and active recovery files were preserved. Root cause has not been established.
- GnuCash toolchain extraction, a complete native build, upstream tests and Python bindings remain blockers. Company service/CLI and upstream review work are developed in separate branches and require verified integration before they can be claimed available from main.

Exact files for this checkpoint: src/aera/storage.py; tests/test_storage.py; tests/test_storage_lifetime.py; tests/test_storage_memory.py; tests/test_storage_disk_smoke.py; evidence/storage-red.txt; evidence/storage-memory-red.txt; evidence/storage-memory-green.txt; evidence/storage-disk-smoke.txt; evidence/storage-verification.json; INTEGRATION_SPEC.md; schemas/taxora-transfer-v1.schema.json; schemas/taxora-adjustment-v1.schema.json; AGENTS.md; PROGRESS.md.


## 2026-12-01 integrated foundation checkpoint

Engineering status: foundation implemented within the verification scope below. All 24 product acceptance gates remain open; no production accounting, native-build, payroll or jurisdictional coverage claim is made.

Source checkpoints retained for provenance:
- foundation: 24ef8478ffc8f597ed52ca7a2b9e3ced024de6fa
- upstream: 5048c2287e5519cb5e443d02d7693201aa70b8d9
- baseline: 35a8beba31a5a99c2aa47fb3c0c881ed7908a10f
- company: 4f94cca5426d92c2b1a82b59efb089f478ed1083

### Implemented and verified scope

- Strict journal validation rejects exact imbalance, unsupported/posting accounts, lossy numeric input, invalid native dates/text, stale company identity and locked periods. No imbalance account is generated by Aera.
- Storage format v2 atomically publishes opaque native book bytes with audit events, command receipts and exact draft consumption; retired draft identities prevent stale-editor reuse. GnuCash remains the sole authoritative ledger.
- Company service and CLI provide validated profiles, four zero-balance starter charts, company discovery, drafts, posting and period-lock commands. The native worker verifies the candidate logical state and a second isolated process reopens the exact saved bytes before publication. Actual native execution remains unverified.
- The fresh consolidated selection ran 38 tests: 37 passed and one real-native test was explicitly skipped. It covers 17 validator tests, two SQLite-memory tests, six company boundaries and 12 controlled native-adapter tests. The auxiliary acquisition/packed-checkpoint selection passed all 18 tests. CLI template output matched business 18, HOA 19, nonprofit 18 and government 18 accounts.
- Earlier unchanged-storage evidence includes one passing real-disk smoke test (478.207 seconds) using explicitly synthetic opaque bytes. It verifies envelope persistence and conflict behavior; it does not verify GnuCash accounting or power-loss recovery.
- All 21 listed primary source archives are downloaded, pinned to exact revisions and hash-verified. Complete archive bytes remain on P:. Notices and revision evidence are retained. Primary archive verification does not establish submodule/LFS completeness, dependency locking or license compatibility of a distributed product.
- UI UX Pro Max is pinned and installed: 50 original skill files are hash-verified, its supported generator completed, and Aera token checks passed 30 contrast cases. The preserved generator seed has documented desktop/theme overrides. No rendered application UI is claimed.
- REA has a source-only interoperability/security review. No proprietary target or REA runtime was executed. Powerful host tools and optional HTTP MCP exposure require isolated, authenticated, permission-scoped use.
- Architecture, the full product plan and 24 milestone gates cover Aera Desktop/Online/Mobile, reports and traceability, banking/imports, customers/vendors, loans, assets/mileage, payroll/tax jurisdictions, storage/security, AI/MCP and Taxora. Draft Taxora schemas distinguish financial records, approved adjustment proposals and tax-only overlays; executable shared transfers are not implemented.
- Build runners now resolve evidence paths from their current checkout rather than a retired worktree. The four synthetic build-environment tests pass; they do not run the native compiler or GnuCash tests.

### Remaining blockers and limits

- MSYS2 extraction was stopped incomplete after measured extreme P: file I/O latency. Verified downloads and partial extraction remain intact. Native configure, compilation, installation, upstream tests, bindings import and real create/post/save/reopen have not run.
- The prepared GnuCash 5.17 plan is for a headless engine/SQL/Python foundation. A complete desktop GUI build and a locked reproducible rebuild remain acceptance requirements.
- Fourteen full company workflow tests, the full storage disk suite, crash/power-loss recovery, encrypted company/staging/backup files and production multi-user authorization remain unverified. Development company envelopes are plaintext.
- National payroll/tax coverage, genuine cash/accrual reports, imports/bank feeds, report designer, loan/asset/payroll engines and a usable desktop/online/mobile UI are later implementation gates, not completed features.
- Whole-application licensing and packaging remain unresolved. The provisional untracked packaging file is excluded from the checkpoint. No unrelated accounting engine was merged.
- Native worker and verification subprocesses use controlled environment values; tests use synthetic credentials. Affected historical diagnostic material is excluded from the commit.
- All project/source/build artifacts remain on P:. No recovery files were deleted, no filesystem repair was performed and no global Git safe-directory exception was added.

Exact incoming checkpoint paths, prepared document/path edits, source SHA-256 values and complete observed test records are in evidence/integration-verification.json. The integration changes exactly these paths (including this progress record and its verification artifact):

- .agents/.gitattributes
- .agents/skills/ui-ux-pro-max/LICENSE
- .agents/skills/ui-ux-pro-max/SKILL.md
- .agents/skills/ui-ux-pro-max/data/app-interface.csv
- .agents/skills/ui-ux-pro-max/data/catalog-summary.json
- .agents/skills/ui-ux-pro-max/data/charts.csv
- .agents/skills/ui-ux-pro-max/data/colors.csv
- .agents/skills/ui-ux-pro-max/data/data-provenance.json
- .agents/skills/ui-ux-pro-max/data/google-font-licenses.json
- .agents/skills/ui-ux-pro-max/data/google-fonts.csv
- .agents/skills/ui-ux-pro-max/data/icons.csv
- .agents/skills/ui-ux-pro-max/data/landing.csv
- .agents/skills/ui-ux-pro-max/data/motion.csv
- .agents/skills/ui-ux-pro-max/data/phosphor-icons-upstream.json
- .agents/skills/ui-ux-pro-max/data/products.csv
- .agents/skills/ui-ux-pro-max/data/react-performance.csv
- .agents/skills/ui-ux-pro-max/data/stacks/angular.csv
- .agents/skills/ui-ux-pro-max/data/stacks/astro.csv
- .agents/skills/ui-ux-pro-max/data/stacks/avalonia.csv
- .agents/skills/ui-ux-pro-max/data/stacks/flutter.csv
- .agents/skills/ui-ux-pro-max/data/stacks/html-tailwind.csv
- .agents/skills/ui-ux-pro-max/data/stacks/javafx.csv
- .agents/skills/ui-ux-pro-max/data/stacks/jetpack-compose.csv
- .agents/skills/ui-ux-pro-max/data/stacks/laravel.csv
- .agents/skills/ui-ux-pro-max/data/stacks/nextjs.csv
- .agents/skills/ui-ux-pro-max/data/stacks/nuxt-ui.csv
- .agents/skills/ui-ux-pro-max/data/stacks/nuxtjs.csv
- .agents/skills/ui-ux-pro-max/data/stacks/pyside6-qss.csv
- .agents/skills/ui-ux-pro-max/data/stacks/react-native.csv
- .agents/skills/ui-ux-pro-max/data/stacks/react.csv
- .agents/skills/ui-ux-pro-max/data/stacks/shadcn.csv
- .agents/skills/ui-ux-pro-max/data/stacks/svelte.csv
- .agents/skills/ui-ux-pro-max/data/stacks/swiftui.csv
- .agents/skills/ui-ux-pro-max/data/stacks/threejs.csv
- .agents/skills/ui-ux-pro-max/data/stacks/uno.csv
- .agents/skills/ui-ux-pro-max/data/stacks/uwp.csv
- .agents/skills/ui-ux-pro-max/data/stacks/vue.csv
- .agents/skills/ui-ux-pro-max/data/stacks/winui.csv
- .agents/skills/ui-ux-pro-max/data/stacks/wpf.csv
- .agents/skills/ui-ux-pro-max/data/styles.csv
- .agents/skills/ui-ux-pro-max/data/typography.csv
- .agents/skills/ui-ux-pro-max/data/ui-reasoning.csv
- .agents/skills/ui-ux-pro-max/data/ux-guidelines.csv
- .agents/skills/ui-ux-pro-max/references/pro-rules.md
- .agents/skills/ui-ux-pro-max/references/quick-reference.md
- .agents/skills/ui-ux-pro-max/scripts/core.py
- .agents/skills/ui-ux-pro-max/scripts/design_system.py
- .agents/skills/ui-ux-pro-max/scripts/preview.py
- .agents/skills/ui-ux-pro-max/scripts/reasoning_contract.py
- .agents/skills/ui-ux-pro-max/scripts/search.py
- .agents/skills/ui-ux-pro-max/scripts/validate_data.py
- ARCHITECTURE.md
- COMPANY_WORKFLOW.md
- MASTER_PLAN.md
- MILESTONES.md
- PROGRESS.md
- README.md
- UPSTREAM_MANIFEST.json
- design-system/.gitattributes
- design-system/aera/MASTER.md
- design-system/aera/README.md
- design-system/aera/aera-tokens.json
- design-system/aera/pages/desktop-workspace.md
- docs/GNUCASH_BASELINE.md
- docs/PACKED_CHECKPOINT.md
- docs/REA_REVIEW.md
- docs/UPSTREAM_REVIEW.md
- evidence/company-foundation-verification.json
- evidence/gnucash/acquisition-url-correction.json
- evidence/gnucash/baseline-preparation.json
- evidence/gnucash/build-environment-tests.txt
- evidence/gnucash/msys-extraction-progress.json
- evidence/gnucash/superseded-process-recheck.json
- evidence/integration-verification.json
- evidence/upstream/.gitattributes
- evidence/upstream/PROGRESS_FRAGMENT.md
- evidence/upstream/archive-verification.log
- evidence/upstream/completion-result.json
- evidence/upstream/design-system-generation-retry.log
- evidence/upstream/design-system-generation.log
- evidence/upstream/design-token-check.log
- evidence/upstream/design-token-contrast.json
- evidence/upstream/focused-verification.json
- evidence/upstream/index-byte-verification.json
- evidence/upstream/licenses/actualbudget--actual/LICENSE.txt
- evidence/upstream/licenses/frappe--erpnext/attributions.md
- evidence/upstream/licenses/frappe--erpnext/license.txt
- evidence/upstream/licenses/frappe--frappe/LICENSE
- evidence/upstream/licenses/frappe--frappe/attributions.md
- evidence/upstream/licenses/frappe--hrms/license.txt
- evidence/upstream/licenses/gnucash-pocket--gnucash-android/LICENSE
- evidence/upstream/licenses/intuitdeveloper--qbxml_sdk_samples/LICENSE
- evidence/upstream/licenses/intuitdeveloper--qbxml_sdk_samples/NOTICE
- evidence/upstream/licenses/intuitdeveloper--sampleapp-quickbooksv3api-python/LICENSE
- evidence/upstream/licenses/intuitdeveloper--sampleapp-quickbooksv3api-python/NOTICE
- evidence/upstream/licenses/intuitdeveloper--sampleapp-quickbooksv3api-python/NOTICE.txt
- evidence/upstream/licenses/joshuabach--gnucash-web/LICENSE
- evidence/upstream/licenses/modelcontextprotocol--python-sdk/LICENSE
- evidence/upstream/licenses/morluto--rea/LICENSE
- evidence/upstream/licenses/morluto--rea/THIRD_PARTY_NOTICES.md
- evidence/upstream/licenses/nextlevelbuilder--ui-ux-pro-max-skill/LICENSE
- evidence/upstream/licenses/ollama--ollama/LICENSE
- evidence/upstream/licenses/openclaw--openclaw/LICENSE
- evidence/upstream/licenses/openclaw--openclaw/THIRD_PARTY_NOTICES.md
- evidence/upstream/licenses/paddlepaddle--paddleocr/LICENSE
- evidence/upstream/licenses/payroll-engine--payrollengine/LICENSE
- evidence/upstream/licenses/plaid--plaid-python/LICENSE
- evidence/upstream/licenses/sdementen--piecash/LICENSE
- evidence/upstream/packed-helper-tests.json
- evidence/upstream/review-result.json
- evidence/upstream/snapshot-result.json
- evidence/upstream/ui-skill-files.json
- evidence/upstream/unit-tests.log
- evidence/upstream/upstream-lock.json
- evidence/upstream/verify-result.json
- scripts/aera.ps1
- scripts/check_design_tokens.py
- scripts/gnucash-build-runner.py
- scripts/gnucash-prefetch-archives.py
- scripts/gnucash-prepare.py
- scripts/gnucash-test-build-environment.py
- scripts/install_ui_skill.py
- scripts/packed_checkpoint.py
- scripts/test-foundation.ps1
- scripts/upstream_sources.py
- src/aera/__main__.py
- src/aera/_gnucash_worker.py
- src/aera/cli.py
- src/aera/company.py
- src/aera/engine.py
- src/aera/templates.py
- tests/test_company.py
- tests/test_native.py
- tests/test_packed_checkpoint.py
- tests/test_upstream_sources.py

## 2026-12-17 Linux verification session

Scope: re-run the foundation suite in this Linux container and fix test-setup defects. No product gate is newly accepted.

- Fixed two `tests/test_company.py` tests that assumed the gitignored `.runtime/` directory exists in a fresh checkout; they now create it first, as `CompanyWorkflowTests.setUp` already does.
- Run command: `PYTHONPATH=src python3 -m pytest -q -rs` -> 84 passed, 1 skipped (115 subtests passed). The skip is `tests/test_native.py`, the native GnuCash gate, which is not enabled (`AERA_RUN_NATIVE` unset) and is not a passing integration test.
- Native status unchanged: the `gnucash` Python bindings are not installed in this container and no GnuCash build was attempted here. M00 build, M01 native round trip and the first end-to-end fixture remain open.
- Still open from FOUNDATION_PLAN: closing independent reviewer findings, full on-disk storage suite, crash/power-loss injection, encryption (M04), and all feature milestones M02-M23 beyond the foundation slice.

## 2026-12-17 milestone build loop (in progress)

Program index: docs/superpowers/plans/2026-12-17-milestone-program.md. No milestone gate is accepted yet; native posting (M01) remains unverified.

- M06 import inbox (partial): CSV, OFX/QFX, QIF, IIF parsers in src/aera/imports.py with source row/line and content hashes; duplicate and in-file conflict classification. Tests: tests/test_import_csv.py, test_import_ofx.py, test_import_qif.py, test_import_iif.py, test_import_duplicates.py. Not built: Excel, PDF, clipboard, automatic format recognition, saved mappings, statement completeness, reversible batch posting (native-blocked).
- M13 loans (partial): fixed-rate level-payment schedule in src/aera/loans.py, exact decimals, final-period rounding absorption. Tests: tests/test_loan_schedule.py. Not built: variable rates, escrow, fees, extra principal, lender reconciliation.
- M17 tax (partial, user-supplied data only): base state sales-tax rate lookup in src/aera/state_rates.py from the user-supplied 51-row table. Values are NOT verified against an official source; footnotes (a)(b)(c) are not represented. Tests: tests/test_state_rates.py (arithmetic consistency), tests/test_state_rate_lookup.py. Note: the lookup tests were written alongside the module rather than failing first.
- Full suite at this point: 115 passed, 1 skipped (native gate, not enabled).
- M15 vehicles (partial): trip model and business-use percentage in src/aera/mileage.py; enforces purpose set and odometer reconciliation. Tests: tests/test_mileage.py. Not built: trip logs with odometer chains, actual-expense comparison, double-count prevention across methods, annual reports with evidence.
- M14 assets (partial): straight-line book depreciation in src/aera/depreciation.py (exact decimals, final-year rounding true-up, disposal stop, salvage guard). Tests: tests/test_depreciation.py. Not built: tax depreciation by jurisdiction/year, improvements, business-use scaling, disposal gain/loss, native depreciation postings (native-blocked), leases.
- M06 clipboard input (added): tab- or comma-separated paste parsed with source row numbers in src/aera/imports.py. Tests: tests/test_import_clipboard.py.
- M06 saved column mappings (added): ColumnMapping with to_dict/from_dict and apply_mapping in src/aera/imports.py; rejects mappings to missing source columns. Tests: tests/test_import_mapping.py.
- M06 statement completeness (added): check_statement_completeness in src/aera/imports.py flags transactions outside the statement period and repeated FITIDs. Tests: tests/test_statement_completeness.py. Not checked: missing-day gaps and balance continuity (no opening balance is provided by the source).
- M06 format recognition (added): recognize_format in src/aera/imports.py returns format and confidence (OFX/QFX/QBO, QIF, IIF at 0.95, CSV at 0.7, else unknown at 0.0). Tests: tests/test_import_recognition.py. Excel and PDF are not recognized or parsed yet.
- M07 reconciliation (partial): reconcile and find_discrepancies in src/aera/reconciliation.py; the difference is reported, never forced to zero; changed/removed/late items are flagged. Tests: tests/test_reconciliation.py. Not built: SimpleFIN/Plaid adapters, consent/token isolation, idempotent repeat sync, persisted reconciliation history and reports, matching against native splits (native-blocked).
- M08 AR/AP (partial): Invoice and apply_payment in src/aera/receivables.py; partial/multiple payments with lineage, duplicate payment ID and overpayment rejected. Tests: tests/test_receivables.py. Not built: credits, refunds, deposits, merchant fees, customer/vendor centers, estimates/POs (nonposting), W-9/1099 tracking, credit/collection workflow, native postings (native-blocked).
- M08 credit memos (added): apply_credit and credit lineage on Invoice in src/aera/receivables.py; credit-only settlement counts as paid. Tests: tests/test_receivable_credits.py. Refunds, deposits and merchant fees are still not built.
- M08 merchant fees (added): settle_with_fee in src/aera/receivables.py settles at the gross amount, keeps the fee separate and derives the net deposit; fee above gross is rejected. Tests: tests/test_merchant_fees.py. Refunds and deposits are still not built.
- M08 refunds (added): refund_payment in src/aera/receivables.py reverses part or all of one payment and cannot exceed its unrefunded amount. Tests: tests/test_refunds.py.
- M08 nonposting documents (added): Estimate in src/aera/documents.py never posts; convert_to_invoice needs explicit approval and works once, keeping the source document ID. Tests: tests/test_nonposting_documents.py. Purchase orders are not modelled separately yet.
- M08 vendor W-9/1099 tracking (added): src/aera/vendors.py flags eligible vendors with no W-9 whose paid total exceeds a caller-supplied threshold, which must state its source. Tests: tests/test_vendor_1099.py. CAUTION: the comparison is strictly "more than" the threshold; whether the real reporting rule is "at least" or "more than" has NOT been verified, so no tax compliance is claimed.
- M08 still not built: customer/vendor centers, deposits, credit/collection workflow, native postings (native-blocked). M08 gate is not accepted.
- M09 reclassification (partial): plan_reclassification in src/aera/controls.py builds an approved reversal plus replacement entry pair (original untouched, both balanced), rejects locked-period dates and unknown accounts. Tests: tests/test_reclassification.py.
- M09 closing checklist (partial): ClosingChecklist in src/aera/controls.py; closing needs every item completed by a named actor. Tests: tests/test_close_checklist.py.
- M09 prepaid schedules (partial): prepaid_schedule and release_for_period in src/aera/schedules.py; releases sum exactly, cross year boundaries, and a repeated period release is rejected. Tests: tests/test_prepaid_schedule.py. Accrual reversal schedules are not built.
- M09 still not built: batch entry, review notes/workpapers, reconciled-record consequences, versioned dimension changes, accrual schedules, and every native posting (native-blocked). M09 gate is not accepted.
- M10 core reports (partial, accrual-style over supplied splits): src/aera/reports.py has trial_balance, profit_and_loss and balance_sheet. Each figure keeps its source split IDs; reports record source revision and date range; unbalanced transactions and untyped accounts are rejected. Tests: tests/test_trial_balance.py, test_profit_loss.py, test_balance_sheet.py. These read caller-supplied splits, not the native book (native-blocked), so no figure is yet reconciled to GnuCash.
- M10 not built: general ledger detail, cash-flow statement, true cash-basis recognition from settlement lineage, tax basis, drilldown to attachments. M10 gate is not accepted.
- M10 general ledger (added): general_ledger in src/aera/reports.py gives opening balance, dated lines with running balance and source split/transaction IDs. Tests: tests/test_general_ledger.py.
- M10 cash-basis revenue (partial): src/aera/cashbasis.py recognizes revenue from dated payment/refund settlement events by settlement date; bank clearing dates are carried but never change recognition; cross-year partial payments split correctly. Tests: tests/test_cash_basis.py. Credits, merchant fees, prepayments and inventory are rejected as unsupported, not guessed; expense-side cash basis and tax basis are not built. M10 gate is not accepted (no native reconciliation).
- M11 formula engine (partial): evaluate in src/aera/formulas.py supports numbers, named rows, + - * / and parentheses over exact Decimals; function calls, attributes, strings, lists and imports are rejected; division by zero is an error. Tests: tests/test_formula.py.
- M11 annual columns (partial): annual_profit_and_loss in src/aera/reports.py gives one P&L column per requested year (e.g. 2022, 2023) over the union of rows; empty years are zero columns. Tests: tests/test_annual_columns.py. Not built: month/quarter/custom periods, grouping/filtering by customer/vendor/project/location/department/class/fund, saved templates/definitions. M11 gate is not accepted.
- M11 dimension grouping (partial): profit_and_loss_by_dimension in src/aera/reports.py groups by any split-level dimension; splits without a value form an explicit "(unassigned)" group; groups sum to the ungrouped total. Splits gained an optional `dimensions` field. Tests: tests/test_dimension_grouping.py.
- M12 exports (partial, P&L only): src/aera/export.py writes CSV, HTML, XLSX and PDF from the same report object. CSV/HTML are stdlib. Tests check CSV quoting/Unicode round trip, HTML escaping, XLSX read-back with openpyxl, and PDF text extraction with pdftotext (tests: test_report_export.py, test_export_xlsx.py, test_export_pdf.py). XLSX/PDF use openpyxl and reportlab, imported lazily and failing closed with ExportDependencyError; these are NOT declared project dependencies, and the license/compatibility audit AGENTS.md requires has NOT been done. XLSX amounts are written as floats (exact to the cent, not for 16+ digit values).
- M12 not built: cover pages, notes/footnotes, full packages, saved report snapshots, budgets/forecasts, benchmarks, exports for balance sheet/GL/TB. M12 gate is not accepted.
- M13 extra principal (added): schedule_with_extra in src/aera/loans.py applies one-time extra principal by period, capped at the balance, ending the loan early. Tests: tests/test_loan_extra_principal.py.
- M13 payment allocation (added): allocate_payment in src/aera/loans.py suggests interest, fees, escrow, then principal; flags shortfalls; remainder goes to principal; manual allocations must add up to the payment. Tests: tests/test_loan_allocation.py. "Suggested" allocations still need human approval before any posting.
- M13 not built: variable rates, compound-interest variants and day-count conventions, payment frequencies other than monthly, reconciliation to lender statements, retained assumption-change history, native postings. M13 gate is not accepted.
- M13 variable rates (added): variable_rate_schedule in src/aera/loans.py recomputes the level payment at each reset period from the remaining balance and periods, records the rate on every row, and retires principal exactly. Tests: tests/test_loan_variable_rate.py.
- M14 disposal (added): dispose_asset in src/aera/depreciation.py computes net book value, gain/loss and a balanced proposed entry (book basis). Tests: tests/test_asset_disposal.py. The entry is a proposal; it must still pass the common posting boundary.
- M14 asset register (added): Asset and add_improvement in src/aera/assets.py: acquisition and placed-in-service dates, depreciable flag with mandatory reason, cost basis plus improvements, business-use percentage and business basis. Tests: tests/test_asset_register.py.
- M14 not built: tax depreciation attributes by jurisdiction and year (needs sourced rules; none are invented here), lease policy fixtures, depreciation reconciliation to native entries, annual tax-ready reports. M14 gate is not accepted.
- M15 deduction method guard (added): claim_deduction in src/aera/mileage.py allows the mileage OR actual-expense method per vehicle-year; the mileage rate is an input that must state its source (no rate is built in). Tests: tests/test_vehicle_deduction.py. LIMIT: the guard depends on the caller passing the claimed VehicleYear forward; durable enforcement needs persisted records.
- M15 odometer chain (added): check_odometer_chain flags gaps, overlaps and distance/readings mismatches per vehicle, independent of input order. Tests: tests/test_odometer_chain.py.
- M15 not built: persisted vehicle/trip records with stable IDs and evidence, annual business-use reports with source evidence, reconciliation of actual expenses to the ledger. M15 gate is not accepted.
- M16 payroll arithmetic (partial): src/aera/payroll.py has compute_paycheck (regular/overtime pay with supplied threshold and multiplier, supplied withholdings and deductions, half-up cents), payroll_journal (balanced proposed entry), PayrollRun (draft -> approved -> paid; preparer cannot approve) and reverse_paycheck (correction by full reversal with reason). Tests: tests/test_paycheck.py, tests/test_payroll_run.py.
- NO withholding, employer-tax, benefit or jurisdiction rule is built in or invented; withholdings are caller-supplied amounts. Not built: employee records, effective-dated rules, employer taxes, payroll checks/direct deposit, liability payments, native postings. M16 gate is not accepted.
- M17 sales tax (partial, base state only): calculate_sales_tax in src/aera/salestax.py uses the user-supplied base state rate table, rounds half-up to cents, requires a stated reason for any exemption, rejects unknown jurisdictions, and marks every result local_tax_applied=False / "base state rate only". Tests: tests/test_sales_tax.py (all 51 jurisdictions exercised). Rates are NOT verified against an authority; local rates, nexus, product taxability, returns and payments are NOT built. No nationwide coverage is claimed.
- M17 payee record validation (partial): validate_payee_record in src/aera/forms.py checks required fields, TIN shape, state/ZIP shape, tax year and amounts. Structural only: no IRS acceptance, form-version, correction or filing claim. Tests: tests/test_form_1099.py.
- M17 not built: W-2/W-3/W-4/W-9/1096/940/941/944 forms, state unemployment reports, withholding rules, jurisdiction/form/version matrix. M17 gate is not accepted.
- M18 attachments (partial): AttachmentSet in src/aera/attachments.py keeps multiple attachments per transaction with SHA-256, size and file name; verify detects altered bytes; identical content or reused IDs are rejected; unsafe file names are rejected. Tests: tests/test_attachments.py. Access rules and backup/export behavior are NOT built.
- M18 checks (partial): CheckRegister in src/aera/checks.py gives sequential numbering that never reuses a voided number, reprint history with reason and actor, and void with reason; positive_pay_csv writes a GENERIC file with control totals (no bank format is certified). Tests: tests/test_check_register.py, tests/test_positive_pay.py.
- M18 not built: check/voucher/payroll-check designer, alignment and printing, bank-specific positive-pay layouts, access rules. M18 gate is not accepted.
- M19 nonprofit funds (partial): FundLedger in src/aera/funds.py tracks per-fund balances with restriction class; restricted funds need a stated restriction; releases only move restricted to unrestricted, need purpose and approver, and cannot exceed the restricted balance; full movement history with source. Tests: tests/test_funds.py. Donor reporting and GAAP net-asset presentation are NOT built.
- M19 HOA (partial): OwnerLedger in src/aera/hoa.py: assessments (one per unit and period), payments, explicit credit balances, statements with running balance. Tests: tests/test_hoa.py. Reserves and fund accounting are NOT built.
- M19 intercompany and consolidation (partial): match_intercompany and consolidate in src/aera/intercompany.py detect unmatched, mismatched and timing differences; eliminations must be approved and balanced; entity books are never modified. Tests: tests/test_intercompany.py, tests/test_consolidation.py. Currency policy and elimination generation are NOT built.
- M19 not built: governmental fund and government-wide treatments, ordinary inventory and job costing fixtures. M19 gate is not accepted.
- M06/M07 import-to-posting bridge (added): build_commands in src/aera/import_posting.py turns reviewed import rows into PostingCommand objects: deposits debit the bank, withdrawals credit it; duplicates are skipped; unresolved conflicts and rows with no reviewed category are rejected (no suspense account is invented); command IDs are UUIDv5 from batch ID and row content hash, so rebuilding the same batch yields identical IDs (idempotent retry). Tests: tests/test_import_posting.py, which run every command through the real validate_posting against a synthetic BookView.
- SCOPE OF THAT EVIDENCE: pure validator only. These commands have NOT been posted through CompanyService.post or a native GnuCash book, a leading "+" on amounts is now normalized (tested).
- M06 batch reversal (added): reverse_batch in src/aera/import_posting.py builds a reversing PostingCommand per original (every split negated, chosen date, reason required) with a deterministic UUIDv5 ID derived from the original ID, so a repeated reversal yields the same IDs; descriptions link to the original command ID. Tests: tests/test_batch_reversal.py (reversals pass the real validate_posting). Not exercised: actually posting a batch and its reversal through CompanyService/native, and period-lock behavior for the reversal date. M06 gate is not accepted (Excel/PDF parsers, native posting and incomplete-statement UX remain).
- M06 service-level import test (added): tests/test_import_service.py posts a parsed, mapped, reviewed CSV batch through the real CompanyService.post and CompanyStore using the test-only WorkflowOnlyEngine. Verified: one audit event per row, generation advances, re-posting the same batch (even with a stale generation) returns the existing receipts and changes nothing, reversals post as separate traceable transactions, and a reversal dated inside a closed period is refused with state unchanged. Mutation check: replacing the deterministic IDs with random UUIDs makes the idempotency test fail.
- EVIDENCE CLASS: controlled test engine ("TEST-ONLY" opaque bytes), NOT native GnuCash. It proves service/store orchestration only; the M06 native posting criterion stays open.
- M06 Excel import (added): parse_xlsx in src/aera/imports.py reads the first or a named sheet into the same ImportRow shape as CSV (same content hashes for the same data), dates as ISO strings, numbers in shortest decimal form without binary float noise, blank rows skipped with source row numbers kept. openpyxl is imported lazily and the parser fails closed when it is missing (not a declared dependency; license audit still open). Cached formula results are read; formulas are never evaluated. recognize_format now identifies .xlsx/.xlsm by ZIP signature plus extension (0.9); a ZIP without a spreadsheet extension stays unknown. Tests: tests/test_import_xlsx.py, tests/test_import_recognition.py.
- M06 remaining: PDF/OCR extraction, native posting through GnuCash, QBO-specific handling beyond OFX, incomplete-statement UX. M06 gate is not accepted.
- M07 bank-feed boundary (partial): src/aera/feeds.py defines Consent, Credential, FeedTransaction and sync_feed. Sync is refused unless a consent matches the credential's provider and the required scope (adapter is never called otherwise); a repeated sync returns the same known set with everything as duplicates; a provider record whose content changed is returned as "changed" and the original fingerprint is kept until reviewed; duplicate IDs in one response are rejected. Credential repr/str hide the secret and errors never include it. Tests: tests/test_bank_feed.py, against a test-only FakeAdapter.
- LIMITS: credential protection is accidental-leak prevention only (the secret is still an attribute in process memory); real isolation needs a separate process or OS secret store. NO SimpleFIN or Plaid adapter exists and no network call is made; their protocols, tokens and consent flows are unimplemented. Feed transactions are not yet connected to the import bridge or to reconciliation. M07 gate is not accepted.
- M06/M07 feed-to-import path (added): src/aera/feed_import.py converts FeedTransaction objects to ImportRow (content hash = feed fingerprint, provider ID kept in the row) so feed data uses the same classify_against_existing and build_commands path as file imports; the resulting commands pass the real validate_posting. find_cross_source_duplicates pairs rows from two sources with the same date and numerically equal amount (+125.250 matches 125.25) for human resolution; nothing is merged or dropped automatically. Tests: tests/test_feed_import.py.
- LIMITS: the cross-source check needs an exact date match (banks often post a file and a feed on different days) and ignores the payee, so it can both miss late-posted matches and flag unrelated same-day, same-amount items. It is a review aid, not proof. Competing-match resolution against invoices/bills is NOT built.
- M10 cash flow (added): cash_flow_statement in src/aera/reports.py (direct method) attributes each cash-touching transaction to operating/investing/financing by the categories supplied for the other accounts; cash-to-cash transfers contribute nothing; uncategorized or unknown-category accounts are rejected; opening cash plus net change equals closing cash, and closing cash is tested to tie to the independently built trial balance. Each activity keeps its contributing transaction IDs. Tests: tests/test_cash_flow.py.
- LIMITS: categories are caller-supplied (no automatic classification); a transaction mixing categories (e.g. loan proceeds and a purchase in one entry) assigns each non-cash split separately but does not net them; indirect method, non-cash disclosures and multi-currency are NOT built. M10 gate is not accepted (no native reconciliation, no tax basis, no expense-side cash basis).
- M11 report periods (added): src/aera/periods.py generates monthly and quarterly periods for a calendar or fiscal year (fiscal start month 1-12; fiscal quarters labelled "FY<year> Q<n>" and spanning calendar years; leap-year February handled) and validates custom periods (non-empty label, start not after end). period_profit_and_loss in src/aera/reports.py renders one P&L column per period in the requested order; periods may overlap (month vs YTD); empty lists and duplicate labels are rejected; monthly columns are tested to sum to the whole year. Tests: tests/test_period_columns.py.
- M11 still not built: saved report definitions/templates with stable IDs, comparisons and ratios across columns, per-column dimension filtering, balance-sheet and cash-flow period columns. M11 gate is not accepted.
- M11 saved report definitions (added): src/aera/definitions.py has ReportDefinition and an immutable DefinitionStore. A definition gets a stable UUID and numbered immutable versions; saving identical content returns the existing version instead of creating a new one; the canonical SHA-256 content hash excludes the ID and version and survives a JSON round trip. Formulas are validated at save time with the safe evaluator (unsafe constructs, unknown rows and syntax errors are rejected; duplicate labels are rejected). Tests: tests/test_report_definitions.py.
- BUG FOUND AND FIXED while writing this: save-time validation evaluated formulas with every row set to 1, so a valid formula such as revenue / (cogs - revenue) was wrongly rejected for dividing by zero. Added FormulaDivisionError (a FormulaError subclass) in src/aera/formulas.py; validation treats it as well-formed. Regression test added and seen failing first.
- NOT built: persisting definitions in the .aera envelope (the store is in-memory), running a definition against ledger data end to end, snapshots of rendered results, sharing/permissions. M11 gate is not accepted.
- M12 saved report snapshots (partial): src/aera/snapshots.py make_snapshot/ReportSnapshot record definition ID, version and content hash, the ledger source revision and the exact rendered rows (immutable tuples) with a SHA-256 snapshot hash. The same inputs reproduce the same hash; any changed figure, definition hash or version changes it; verify() detects edited rows; is_stale() reports when the ledger revision has moved. Tests: tests/test_report_snapshots.py.
- LIMITS: tamper-evidence only holds if the hash is stored separately from the rows (someone who rewrites both is not detected); snapshots are in-memory and not yet persisted in the .aera envelope or audit log; they carry rows only, not cover pages, notes or footnotes. M12 is still missing cover pages, notes/footnotes, full packages, budgets/forecasts, benchmarks and exports of the other reports. M12 gate is not accepted.
- M12 financial package (added, partial): src/aera/package.py gives a cover page plus one table with footnotes; footnote references are validated both ways (undefined and unreferenced footnotes are rejected); HTML and PDF output (cover on its own page). Limits: one table per package, no multi-report packages, not persisted. Not accepted.
- M12 budgets (added, partial): src/aera/budgets.py has immutable budget versions (a revision needs a reason; identical resave makes no new version) and budget-versus-actual variance (actual minus budget, unbudgeted actuals shown, percent None when budget is zero, version recorded). Limits: in memory only, monthly periods only, no forecasts or benchmarks yet. Not accepted.

## 2026-12-17 milestone build status (M06–M19 slices, merged to claude/adoring-johnson-3328wm)

Suite on merged main: `PYTHONPATH=src python3 -m pytest -q` → 680 passed, 1 skipped (native GnuCash test, AERA_RUN_NATIVE unset), 286 subtests passed.

Evidence classes: pure logic (unit tests), controlled test engine ("TEST-ONLY" WorkflowOnlyEngine, not native), and native (none). Nothing below is native-verified. Pending native = any posting path, until M01 passes on the Windows toolchain. **No gate is accepted.**

Paused by owner decision: M00, M05, M20–M23. Deferred by owner decision: M03/M04 encryption; M06 PDF/OCR parsing (to be AI-assisted later); AI features; benchmarks.

Per milestone (new this round, on top of earlier slices above):
- M06 imports: PDF text-layer one-line statement parsing (pypdf, lazy, fails closed; scanned PDFs rejected, no OCR) and PDF recognition at 0.6 (always manual review); UTF-8 BOM tolerance in format detection. Not done: table-layout PDF parsing, native posting. Gate not accepted.
- M07 reconciliation: tie-out checks (beginning vs prior reconciled ending; ending vs cleared items), discrepancies as report rows, append-only history with JSON round trip, competing-match detection (matching.py), bank adapter interface with a FAKE adapter and an idempotent sync ledger. SimpleFIN and Plaid are STUBS: fetch raises NotImplementedError, no network calls. Not done: live sync, token storage, native reconciliation reports. Gate not accepted.
- M08 receivables/vendors: deposit allocation (oldest first, merchant fee, unapplied credit), customer/vendor centers with aging, collections workflow as data (forward-only states, caller-supplied reminder thresholds, nothing sent), W-9 tracking (requested/received/missing; received needs ISO date and SHA-256; masked last-four only, no full tax ID stored), purchase orders (nonposting, approval required, convert once). Not done: native invoice/bill/credit posting. Gate not accepted.
- M09 close: batch validation, lock enforcement (check_postable rejects dates on or before the lock), append-only workpaper review notes, versioned dimension changes, accrual/prepaid schedules, reclassification planning, closing checklist. Not done: native adjusting entries, native reversal of approved entries. Gate not accepted.
- M10 reports: expense-side cash basis (bills recognized on payment, capped, split across years), cash-flow statement (direct method, caller-supplied categories, ties to trial balance), statement tie-out from report rows, draft tax-basis presentation with caller-supplied adjustments only (no tax rules applied). Not done: indirect method, real tax-basis rules, native reconciliation. Gate not accepted.
- M11 formulas and periods: safe formula evaluator with ratio, pct_change, variance and net_income-by-dimension references; division by zero is an explicit error; monthly/quarterly/fiscal periods; period P&L columns; saved versioned report definitions. Not done: persistence in the .aera envelope, sharing. Gate not accepted.
- M12 packages: cover page plus footnoted table (HTML/PDF), snapshots with hash and staleness, budgets with versioned variance, package provenance tied to a verified snapshot, CSV and XLSX output (XLSX fails closed without openpyxl), forecasts from caller-supplied months. Benchmarks exist as caller-supplied records only (no values invented, not wired into output, deferred). Not done: multi-report packages, persisted snapshots. Gate not accepted.
- M13 loans: level-payment schedule, frequency, compound accrual, extra principal, variable-rate schedule, fee and escrow allocation, lender-statement reconciliation, caller-supplied day-count interest, immutable rate-assumption history. Gate not accepted.
- M14 assets/leases: straight-line depreciation, disposal, improvements (existing); lease classification from caller-supplied thresholds with a rule reference. NO tax depreciation (needs sourced rules). Gate not accepted.
- M15 vehicles: vehicle and trip records with JSON round trip; annual mileage report; caller-supplied mileage rate with required source; odometer chain check. Gate not accepted.
- M16 payroll: draft federal payroll-tax table keyed by year (see M17 sourcing), payroll cost view (management cost vs tax view side by side), approvals (preparer cannot approve), reversals, direct-deposit split validation, liability payments. Not done: employee master records, state payroll tax rules. Gate not accepted.
- M17 tax: sales tax from the user-supplied 51-row base state table only (footnotes (a)(b)(c) not applied; local tax not applied). Draft federal table in tax_rules.py: SS 6.2% employee and employer, Medicare 1.45% each, Additional Medicare 0.9% employee-only, SS wage base 2026 $184,500, FUTA gross 6.0% on $7,000. Sourced from web search excerpts only (IRS Topic 751, a Journal of Accountancy article, a Paychex PDF), read 2026-12-17; primary pages NOT yet opened and must be checked before any figure leaves draft status. MISSING (left blank, not guessed): 2026 FUTA net rate after state credit, 2026 income-tax percentage-method tables, per-form field specs for W-2/W-3/W-4/W-9/940/941/944/1096. Form validation is generic presence/type only. Gate not accepted.
- M18 checks: check register with sequential numbers, void/reprint with reasons, JSON backup with strict reader; check layout data model; positive pay rendered from a caller-supplied spec (no bank layout assumed); attachments with several per transaction, SHA-256 verify. Not done: printing/alignment, bank-certified layouts, access rules. Gate not accepted.
- M19 funds and jobs: fund balances and restriction totals, reserve sufficiency checks, modified-accrual tie-out with caller fund IDs (difference reported, never plugged), donor/restricted report from caller gifts, job-cost ledger with labelled FIFO and weighted-average methods, HOA owner ledger, intercompany matching and consolidation with approved eliminations. Not done: GASB governmental treatment, inventory methods beyond FIFO/weighted average. Gate not accepted.

Known limits carried across all slices:
- Credential protection is accidental-leak prevention only.
- Nothing persists in the .aera envelope yet; all new records are in memory.
- Most evidence is synthetic fixtures; native GnuCash behavior is unverified.
- License audit for openpyxl and reportlab, and for pypdf, is still open.
- A stdlib name collision (collections.py) was caught and fixed; no module in src/aera may share a stdlib name.

## 2026-12-17 GnuCash source added (M00 input, not yet built)

- GnuCash upstream source is now present as a git submodule at `third_party/gnucash`, pinned to commit `6811e035562548a708ab5624b1c6bc99c015b304` (committed 2026-12-16, "fix incorrect report UUID in multicol-pnl tests"). Its license file is `third_party/gnucash/LICENSE` (GPL family, mutually compatible licenses per that file).
- Clone: `git submodule update --init third_party/gnucash` after cloning this repo.
- NOT done: configure/compile, the upstream test run, the Python bindings import, and the native round trip. M00 and M01 are still not accepted. Project license for the combined application is still undecided (M23).
- Exact source archive hash is not yet recorded; the pinned commit is the reference until an archive is taken and hashed.

## Decision 2026-12-17: GnuCash stays the base; SlowBooks Pro 2026 is a reference

- Base: GnuCash (native ledger, GPL source pinned at third_party/gnucash). Not switching to SlowBooks, whose ledger and source-available license (no sale, rental, paid hosting or bundling in a paid product) conflict with our architecture and possible commercial use.
- Reference: https://github.com/VonHoltenCodes/SlowBooks-Pro-2026 (read-only review clone at /home/user/vonholtencodes/slowbooks-pro-2026). Use its docs/features.md, docs/data-model.md and behaviour as inspiration for features and workflows.
- Clean-room rule: implement our own code and tests from the behaviour described, not by copying or translating SlowBooks source, tests, schema text or UI copy. Record in each commit message that the feature was inspired by a named SlowBooks feature area, not derived from its code.
- Feature areas to consider from SlowBooks (no status claimed here): invoicing and payments, accounts payable, payroll and HR, banking rules, reports and tax, classes, nonprofit mode, construction/job costing, dashboard, activity log on documents, online payments, import/export, inventory and drill-down, sub-customers and jobs, analytics.

## Decision 2026-12-17: build only unfinished items; SlowBooks is an audit baseline

- Development now covers only items marked not-finished in this file and in MILESTONES.md. Finished slices are not rebuilt.
- SlowBooks Pro 2026 is NOT used during development. It will be used during the audit phase to compare how a working version should behave. Findings from that comparison go into the audit record, not into copied code.

## 2026-12-17 Native GnuCash gate passing on Linux (pinned 5.17)

- Build: GnuCash 5.17 release (0e302675) at third_party/gnucash, built on Ubuntu 24.04 with SWIG 4.2.0, WITH_GNUCASH=OFF, WITH_PYTHON=ON, AqBanking and OFX off. The build directory is .runtime/gnucash-build (not committed).
- Root cause of the earlier binding failure: the generated gnucash_core_c.py was an empty file written by a SWIG step that reported success. Deleting it and regenerating with the gnucash-core-c-py target fixed it.
- Run the gate: scripts/run-native-gate.sh .runtime/gnucash-build. Result: 813 passed, 0 skipped (AERA_RUN_NATIVE=1). The native test (tests/test_native.py, 13 tests) creates a book, posts a balanced entry, saves, reopens in a separate process, checks balances, and checks that an invalid post leaves the native book unchanged.
- Engine change: AERA_GNUCASH_BUILD_DIR passes GNC_UNINSTALLED and GNC_BUILDDIR to the worker only when set.
- Evidence class: NATIVE, Linux, one build. M01 is not accepted until the criteria in MILESTONES.md are reviewed against this evidence (multicurrency and lots are out of scope for that gate). Windows is not verified.

## 2026-12-17 UI round 3 (branch ui-round3, based on d4326250)

- Built, connected to services: company open, new and switch dialogs (real Qt file dialogs; new refuses with a message when no native engine is set; recent companies kept in the user config folder); settings screen (theme, accent, default company folder, recent list) saved to the config folder only.
- Built, reading saved company records: dashboard task card (draft pay runs, receivables over 30 days from the saved aging) and reconciliation card (latest saved reconciliation, or "not reconciled yet"). Unmatched bank lines are not saved in the company file, so they show "not available".
- Built on the controlled test engine and saved postings: reports screens (Profit and Loss, Balance Sheet, General Ledger, Trial Balance, Cash Flow) with date range, account filter and CSV/HTML/XLSX/PDF export. Balance Sheet, P&L and Cash Flow need account types, which the company file does not provide yet, so they show their reason for real companies. Demo types exist only for the labelled demo file.
- Not built: chart of accounts create and edit. The native worker has no account operation (create, inspect and post only), so both stay refused. No native operation was invented.
- Native gate was not run in this round. Tests are offline with the controlled DemoEngine.
- Test count: full suite 930 passed, 1 skipped (baseline 880 passed, 1 skipped before this round).

## 2026-12-17 banking round (branch v1-banking, based on e5df1b28)

- Built, saved in the company file: bank-feed lines in the bank_lines records group (versioned, deterministic encoding; each line's hash is re-derived on load and a mismatch is refused). Sync through the feed boundary saves new lines in one write; re-running with the same lines adds nothing; changed content under a known ID is counted for review and not applied.
- Built, dashboard card: "Unmatched bank lines" reads the saved lines (status unmatched). Not synced shows "not available"; a synced feed with no unmatched lines shows 0.
- Built, banking review screen: lines with status (unmatched, categorised, matched, posted); categorise (chart of accounts only); match to a saved entry (same bank split, date and amount; creates no posting); post through aera.import_posting.build_commands and aera.postings.post_and_record. Refusals show a message and write nothing.
- Built, controlled-engine reconciliation: cleared lines are posted or matched lines not already cleared; saved to the existing ReconciliationHistory only when the difference is zero. The native GnuCash reconcile flag is NOT written: the native worker only reads it. The screen says so.
- Not built: a live SimpleFIN/Plaid sync in the UI (adapters are still stubs); OFX/QIF/CSV import into the review screen; a native reconcile operation.
- Tests: full suite 1017 passed, 3 skipped (baseline 992 passed, 3 skipped). Synthetic fixtures and the test-only FakeAdapter; the DemoEngine stands in for the native engine. No native gate run.
## 2026-12-17 Customers, vendors, invoices, bills and payments (branch v1-ar-ap, records only)

- Built, records only and labelled "not posted to ledger" on every document, payment and deposit: customer and vendor contacts (name, type, address, email, phone, default terms) saved in the company file's "parties" group; create, edit and list screens; a per-party history with open balance; invoices (customers) and bills (vendors); payments on a selected document; customer deposits applied oldest-first with the merchant fee shown separately and any excess shown as unapplied.
- Balances come only from the existing ReceivablesBook and receivables.py settlement rules. The book now keeps payment and deposit dates (older saved files still load).
- Refused with a visible message: missing or unknown party, party of the wrong type, zero, negative, non-numeric or missing amount, missing or non-ISO date, payment over open balance, fee above gross deposit, kind change on edit. Tests: tests/test_party_book.py, tests/ui/test_receivables_pages.py.
- Not built: native posting of invoices, bills, payments and deposits (see docs/architecture/hard-items-reference.md section C). No demo receivables were added.
## 2026-12-17 v1 accounts (branch v1-accounts, based on e5df1b28)

- Built, account types for real companies: the chart is saved in the company file's records group "chart" (root id, accounts with name, code, type, parent and placeholder, and cash accounts) when a native company is created and after every account change. Reports, the dashboard, the General Ledger picker and the chart screen read it back. A company file without a saved chart still shows the reason. Demo types stay labelled [DEMO]. Not built: importing a chart from another file (no chart import path exists).
- Built, chart create and edit through the native engine: the worker has create_account and update_account operations with read-back checks; the service is idempotent by command id (request hash covers the full request, reused id with other content is a conflict), refuses stale generations, and leaves other accounts unchanged. Editable: name, code, description, type (type only while the account has no splits). Not built: moving an account to another parent, placeholder changes, deletion. Those stay refused.
- Built, UI: New account and Edit account open a dialog that calls the service. Demo and engine-less companies are refused with the reason.
- Evidence, native (GnuCash 5.17, Linux, uninstalled build): tests/test_native_accounts.py, 7 tests, pass with scripts/run-native-gate.sh. Full native gate: 1016 passed.
- Evidence, controlled: tests/test_chart_accounts_controlled.py (labelled in-memory double, not a ledger) and tests/ui/test_account_changes.py. These cover rules, idempotency, the saved chart and P&L from the saved chart. The read-back check of the real adapter is tested with a mismatched worker response.
- Test count, non-native: 1006 passed, 10 skipped (native tests skipped without the gate).

## 2026-12-18 v1 closeout (branch v1-closeout, worktree /home/user/Aera-close, local only)

- Reports on a real company, native: tests/test_native_reports_real_company.py creates a synthetic company through the native engine, posts through CompanyService with saved postings, and checks trial balance, P&L, balance sheet, general ledger and cash flow through the same run_report path the screens use. Figures are hand-computed in the test docstring. Evidence class NATIVE, Linux. Cash flow is refused (not zero) when a cash movement touches an equity account.
- Defect found and fixed: the balance sheet dropped BANK, CASH, RECEIVABLE, CREDIT and PAYABLE accounts, which real companies save, so totals were wrong. Each type now maps to a section, and an unknown type is refused. Covered by tests/test_balance_sheet.py (2 new tests, controlled and synthetic).
- Deferral notice: the Company page always shows that file encryption and multi-user access are not in this version; Help has "What is not in this version" with the same text. Covered by tests/ui/test_shell.py (3 new tests, offscreen Qt).
- Status doc: docs/architecture/v1-missing.md rewritten with a status for each item (built, native-verified, controlled-only, partly built, blocked, open). Five unconfirmed no-wage-tax states (AK, NH, TN, WA, WY) are under "Parked by decision". Stale entries corrected: native reconcile flags, payroll posting, invoice and bill payment posting, and the P&L sign check are native-verified.
- Verified counts (exit codes read directly):
  - Default suite: `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q` gives 1127 passed, 24 skipped, 306 subtests passed, exit 0. Before this session: 1122 passed, 23 skipped, exit 0.
  - Native gate: `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build` gives 1151 passed, 306 subtests passed, exit 0. Before this session: 1145 passed, exit 0.
- Still open for v1: customer deposit posting; SimpleFIN live sync in the UI; OFX, QIF and CSV import into the review screen; desktop backup and restore screen; chart-of-accounts moves, placeholders, deletion and chart import; M01 acceptance review; real company file migration; dependency license audit. The 2026 federal table records conflict (v1-scope vs PROGRESS M17) and need one reconciled source reading.
- Blocked: Windows native verification, the installer and the release build (no Windows machine). License decision (owner). SS wage base 2026 SSA confirmation (SSA HTTP 403).
- Not verified: anything on Windows. The native gate has been run on Linux only.

## 2026-12-18 customer deposits native posting (branch deposits-native, worktree /home/user/Aera-dep, local only)

- Built: a customer deposit posts to the GnuCash ledger as one balanced journal (Dr Bank gross less fee, Dr Fee expense when a fee is given, Cr Accounts Receivable for gross). Applied and unapplied amounts come from receivables.py through ReceivablesBook; no new allocation logic. The deposit record now keeps gross and unapplied (older saved deposits still load and show as pending).
- Built: "Post deposit to ledger" on the party history page; each deposit shows "posted native <id>" or "pending native: <reason>". Service `ui.services.post_deposit` refuses demo companies.
- Account choice: first non-placeholder RECEIVABLE, BANK and (only with a fee) EXPENSE account, the same automatic rule as arap_posting. A missing type is refused by name. No account is created.
- Open decision: with a fee, the book applies only the net amount, so the book leaves the fee open on the invoice while the ledger clears the gross. Documented in docs/architecture/v1-missing.md.
- Evidence, native (GnuCash 5.17, Linux): tests/test_native_arap.py::test_deposit_with_fee_and_excess_posts_natively_once (synthetic; retry adds nothing; balances 14700 / 300 / -15000 cents).
- Evidence, controlled: tests/test_deposit_posting.py (18 tests: exact builder amounts, refusals, facts, service double, demo refusal).


## 2026-12-18 v1-final (branch v1-final, worktree /home/user/Aera-final, local only)

- Fresh companies: a new company saves an empty audit group. A file with no audit group is "no changes" only when its event history shows no transaction edit or delete; otherwise reconciliation is refused with a message. Tests: tests/test_fresh_company_reconciliation.py. Evidence class: controlled (DemoEngine) and synthetic storage.
- Linked-document override: the arap_links row is marked broken (broken_by = change command ID, never deleted) in the same write as the audit entry; the refusal without override is unchanged. No owner or role model added. Tests: tests/test_linked_document_edits.py.
- Register: Edit and Delete on a posted row, required reason, refusals shown with the service message, [DEMO] refusal for demo companies. Saved postings follow the native change in the same write. Tests: tests/ui/test_register_changes.py (controlled double, offscreen Qt).
- Native gate: `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build`: 1336 passed, 337 subtests passed, exit 0 (Linux, uninstalled build).
- Default suite: `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q`: 1277 passed, 59 skipped, 332 subtests passed, exit 0.
## 2026-12-18 deposit fee decision (branch deposit-fee, worktree /home/user/Aera-fee, local only)

- Decided: a merchant fee is an expense. Invoices are cleared by the GROSS deposit amount, not the net. `receivables.allocate_deposit` applies gross oldest-first; the fee stays on the deposit record and posts as Dr Fee expense. The receivables book and the ledger now agree (Dr Bank net, Dr Fee expense, Cr AR gross).
- Built: deposits saved from this rule carry `basis: gross`. Older deposits with a fee are detected (`ReceivablesBook.legacy_net_deposits`), left unchanged, shown as "needs review: <reason>" and refused for posting (`DepositNeedsReview`). Nothing is rewritten silently; the owner must decide the correction.
- Evidence, controlled: tests/test_deposit_gross_clearing.py (7 tests: 125.20 / 150.00 / 3.00 example, book balance 0.00, legacy detection and unchanged round trip, needs-review label and refusal with no native call, gross check in builder). Updated old net-rule assertions in tests/test_deposits_and_centers.py, tests/test_ar_ap_lifecycle.py, tests/test_party_book.py, tests/test_user_flows.py, tests/test_deposit_posting.py.
- Evidence, native: tests/test_native_arap.py deposit round trip now also asserts the invoice balance is 0.00 and status paid. Native gate: `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build` (GnuCash build on Linux) gave 1327 passed, 0 skipped, 337 subtests passed, exit 0. Default suite: 1268 passed, 59 skipped (native-only), exit 0.
- Owner to confirm: the correction path for old net-basis deposits (reverse and re-record, or accept and rewrite with an audit entry).
## 2026-12-18 payroll accounts (branch payroll-accounts, worktree /home/user/Aera-pacc, local only)

- Built: payroll journal account roles (`payroll_roles.py`, seven roles matching the journal keys); set-up on the payroll page with two paths, create missing accounts or map existing accounts with a role table and status; mapping saved in records group `payroll_accounts` with type checks, reasons for changes, and history; unset roles block posting and the message names the role.
- Evidence, controlled: tests/test_payroll_accounts.py, tests/test_payroll_account_mapping.py (labelled controlled ledger double, not GnuCash), tests/ui/test_payroll_accounts_page.py (offscreen Qt).
- Not run on the real book: auto-create was not run against any real native company. Demo payroll accounts are labelled `[DEMO]` records only.
- Owner decision carried in: set-up is one of two choices, the user picks. Nothing already in the chart is renamed.
- Native gate: `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build`: 1365 passed, 0 skipped, 355 subtests passed, exit 0 (Linux, uninstalled build).
- Default suite: `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q`: 1306 passed, 59 skipped, 350 subtests passed, exit 0.

## 2026-12-18 linked bank-line changes (branch linked-delete-warn, worktree /home/user/Aera-ldw, local only)

- Owner decision applied: changing or deleting a posting that a saved bank line points to is allowed, not refused. The service reports those lines (`CompanyService.bank_lines_for_transaction`), records them in the audit entry as `linked_bank_lines`, and keeps the audit entry.
- Reconciliation: a cleared bank line whose posting was changed or removed by a recorded change is listed as a change, stays a cleared item, and gets no native flag. Its effect on a reconciled posting enters the adjusted beginning balance through the existing change mechanism. A line with no posting and no recorded change is still refused ("not linked to a native transaction").
- Register: Edit and Delete show the linked bank lines and need an explicit tick before saving. Banking review states when the beginning balance differs because of user changes and lists each change.
- Commits on linked-delete-warn: 36f486dc (service), 1e479200 (reconciliation), ee0d18ad (UI). Not pushed.
- Evidence, default suite (`PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q`): 1299 passed, 61 skipped, 332 subtests passed, exit 0. Baseline before this work: 1284 passed, 59 skipped, exit 0.
- Evidence, native gate (`scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build`, final code): 1360 passed, 337 subtests passed, exit 0, including tests/test_native_linked_bank_lines.py (unreconciled delete listed with the statement tying; unexplained line refused).
- Not verified: a reconciled posting changed on the real GnuCash engine; the register warning on the real engine (UI tests use the controlled double); the UI UX Pro Max design-system review for the new dialog text.

## 2026-12-18 net-basis deposit correction (branch deposit-correct, worktree /home/user/Aera-dc, local only)

- Owner decision applied: an old net-basis deposit flagged "needs review" is corrected by reverse and re-record. The saved deposit row is never rewritten; the new deposit links back with `replaces_deposit_id`. Refused with the reason when the reversal would take an invoice below zero; a retry with the same command ID adds nothing.
- Built: `src/aera/deposit_correction.py` (`correct_legacy_deposit`, `preview`); party history shows "reversed and replaced by <id>" and offers "Correct to gross basis" (required reason, confirmation that lists the reversal and the new deposit; demo refused with [DEMO]).
- Not as the owner specified: the reversal is a counter-journal posted under the correction command ID, and the audit record lives in the `deposit_corrections` group. The hash-chained audit log only accepts transaction edit and delete, so it cannot carry a deposit correction without a format change. Not built: a reviewer-facing audit view for these records.
- Evidence, controlled: tests/test_deposit_correction.py (9 tests: reversal and new deposit, old record unchanged, retry, negative-balance refusal with no change, legacy-only, approval and reason, native journal reversal with reason and command, journal without service refused, history marking).
- Evidence, offscreen UI: tests/test_deposit_correction_ui.py (cancel changes nothing, reason required, confirmed correction, demo refusal with [DEMO]).
- Evidence, native: tests/test_native_deposit_correction.py on the real GnuCash book (synthetic journal stand-in): balances bank 147.00, expense 3.00, receivable -24.80, every journal balances, retry adds no native transaction.
- Gate counts: native `scripts/run-native-gate.sh /home/user/Aera/.runtime/gnucash-build`: 1396 passed, 0 skipped, 355 subtests passed, exit 0. Default `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q`: 1334 passed, 62 skipped, 350 subtests passed, exit 0.
- Not verified: the correction on a real legacy file with a real native journal created by the old code (the native test uses a synthetic stand-in); the UI on the real engine; the Qt dialog text against the UI UX Pro Max review.

## 2026-12-21 Phase A: Windows engine, bundle, native gate and exe self-check

All four Phase A items were built and verified on GitHub's windows-latest runner (GitHub Actions, image win25-vs2026) on draft PRs stacked one on another. Each branch carries its evidence JSON with runner, counts, exit codes and log tails; full build output stays in workflow artifacts, not in git.

- Item 2, GnuCash 5.17 engine (branch `phase-a/windows-engine-build`, draft PR #5): run 50820961354, exit 0, 6/6 stages (`01-packages` through `06-import-probe`). Artifact `gnucash-engine-5.17-windows` (95,282,689 bytes). Import probe: GnuCash 5.17, revision 0e30267, build id `git 0e30267(2026-09-26)`, XML book round trip OK (`ENGINE_IMPORT_AND_BOOK_ROUNDTRIP_OK 571`). Evidence: `evidence/windows-gnucash-build.json`. Earlier failing runs and their fixes are logged there too: inner-shell env passing, pacman DB sync, CMake Guile paths without semicolons, `msys/git`, GCC 16 warnings kept non-fatal for the pinned source, MSYS `pod2man` path, and Python `.pyd` copies of the MinGW binding modules.
- Item 3, bundled exe build (branch `phase-a/windows-bundle`, draft PR #6): run 50824727852, exit 0, 5/5 stages. Default suite on windows-latest: 1343 passed, 69 skipped, 350 subtests passed. Artifact `aera-windows-bundled` (159,328,698 bytes). Layout check passed (exe, engine `bin/python.exe`, site-packages with `.pyd` bindings, packaged worker sources) and the bundled probe reported `BUNDLED_ENGINE_AND_PACKAGED_WORKER_OK 571`. Evidence: `evidence/windows-bundled-build.json`.
- Item 4, native gate on Windows (branch `phase-a/windows-native-gate`, draft PR #7): run 50825728248, exit 0, 1412 passed, 0 failed, 0 skipped, 362 subtests passed in 327.10s with `AERA_RUN_NATIVE=1` against the built engine. Artifact `windows-native-gate-result`. Evidence: `evidence/windows-native-gate.json`.
- Item 5, packaged exe self-check (branch `phase-a/windows-exe-selfcheck`, draft PR #8): run 50830024824, exit 0, 2/2 stages. Bundle default suite: 1346 passed, 69 skipped, 350 subtests passed. `dist/Aera/Aera.exe --native-selfcheck` ran with placeholder `AERA_GNUCASH_*` variables removed and passed 9/9 checks with exe exit 0: bundled engine found, synthetic company created (45,056 bytes), initial generation 0, balanced 125.25 USD transaction posted, generation 1 saved, reopened with a fresh engine and store, saved posting, native transaction and native balance read back. Artifact `windows-exe-selfcheck-result`. Evidence: `evidence/windows-exe-selfcheck.json`.
- Not verified: the desktop window rendered on a real display (UI tests run offscreen), the Windows installer, code signing and a release build. A GUI smoke run of the exe on a Windows desktop is still needed.
- Release: v1.0.0-pre2 (pre-release) from main with the Phase A Windows results; notes in `docs/release/v1-pre2-notes.md`. Phase A PRs #5–#9 and the release-notes PR merged into main before the tag.
- Next: Phase B (tax sources, native banking-screen tests, chart management), then Phase C owner decisions, Phase E v1.1+.

## 2026-12-21 Phase B item 1: 2026 tax sources re-read from primary sources (branch phase-b/tax-sources-2026)

- Sources read on 2026-12-21, with URLs in `src/aera/tax_rules.py` SOURCES and `evidence/tax-sources-2026.json`:
  - SSA 2026 COLA Fact Sheet (`https://www.ssa.gov/cola/factsheets/2026.html`, published 2025-10-24; direct curl returned HTTP 403, read through the browser fetch tool): Social Security taxable maximum $184,500 for 2026; OASDI 6.2%; Medicare 1.45% with no limit; additional 0.9% over $200,000.
  - SSA Federal Register notice 2025-19763 (published 2025-11-03): OASDI contribution and benefit base $184,500 for 2026.
  - IRS Publication 15 (2026) (`https://www.irs.gov/pub/irs-prior/p15--2026.pdf`, For use in 2026, dated 15-Dec-2025): "The social security wage base limit is $184,500."; FUTA 6.0% on the first $7,000; credit up to 5.4%; net rate after credit 0.6%.
  - IRS Publication 15-T (2026) (`https://www.irs.gov/pub/irs-prior/p15t--2026.pdf`, For use in 2026, dated 3-Dec-2025): all 48 annual percentage-method bracket rows in `PERCENTAGE_ANNUAL_2026` and `CHECKBOX_ANNUAL_2026` matched the PDF; standard withholding $12,900 married filing jointly, $8,600 otherwise.
  - Instructions for Form 940 (2026) and Schedule A (Form 940) 2026: California is the only 2026 credit reduction state, rate 0.015 (1.5%).
- Code and docs: SOURCES gains the 2026-12-21 reread keys; the secondary Paychex FUTA excerpt is removed; every 2026 mapping resolves to primary IRS, SSA or Federal Register sources only; `docs/architecture/v1-missing.md` drops the blocked SS wage base and the open 2026 table conflict and removes the TEMPORARY placeholder note for 2026. The table keeps its draft status because the product is not filing-verified.
- Verification: `evidence/tax-sources-2026.json` result passed (48/48 bracket rows found, 6 source groups, every quote found). Focused local run (Linux container, Python 3.12.3, pytest 9.1.1): `PYTHONPATH=src python -m pytest -q tests/test_tax_rules.py tests/test_round6_tax_and_store.py tests/test_payroll_v1.py tests/test_payroll_cost_view.py` gave 37 passed, 5 subtests passed, exit 0. Full suite with native gate on windows-latest, workflow `phase-b-tests` run 50833365004: 1416 passed, 0 skipped, 362 subtests, exit 0 (in `evidence/phase-b-tests.json`). PR #11 merged.

## 2026-12-21 Phase B item 2: native tests for the banking review screen (branch phase-b/banking-native-tests)

- New `tests/ui/test_banking_page_native.py` drives `BankingPage` in `MainWindow` against a real `GnuCashEngine` company (synthetic data only, `.runtime` temp folder, `AERA_RUN_NATIVE=1` gate like the other native tests):
  - categorise, post and reconcile through the screen: native transaction and generation, GnuCash reconcile flag `n` -> `y`, one saved reconciliation record, no extra posting;
  - match a feed line to an existing native posting through `match_candidates` and `do_match`: status matched, no new native transaction or posting, generation unchanged;
  - unbalanced statement through `do_reconcile`: refusal shown in the notice line, no reconcile flag written, no reconciliation record saved.
- `docs/architecture/v1-missing.md`: replaced the "banking review screen is controlled-only" item with the native UI test note.
- Verification: `.github/workflows/phase-b-tests.yml` on windows-latest (default + native suite, full log in artifact), workflow run 50841200269: 1419 passed, 0 skipped, 362 subtests, exit 0 (`evidence/phase-b-tests.json`). PR #12 merged.

## 2026-12-21 Phase B item 3: chart-of-accounts moves, placeholders, deletion and chart import (branch phase-b/chart-management)

- Rules built and covered by tests: a move goes only under a placeholder (group) account or the top level, never under itself or a descendant; an account with postings cannot become a placeholder, change type or be deleted; deletion needs no child accounts; the root account is never edited, moved or deleted. A chart import reads CSV (`name,type` required; `code,parent_code,placeholder` optional), validates all rows and parents before any native call, creates all new accounts in one native operation with one receipt and one generation step, never changes existing accounts, and is idempotent by command ID. Parent codes refer to an existing placeholder account or an earlier placeholder row in the file; codes are unique and names are unique under one parent.
- Code: new `src/aera/chart_import.py`; `account_changes.import_rows` / `validate_import_specs`; extended `update_changes` (parent, placeholder); `CompanyService.delete_account`, `import_chart` and extended `_account_change`; `GnuCashEngine.delete_account`, `import_accounts`; worker operations `delete_account`, `import_accounts` and extended `update_account`; `CompanyStore.publish_chart_import` and `account.deleted` action; `services.delete_account`, `services.import_chart`; accounts page Delete account and Import chart... buttons; edit dialog parent and placeholder fields.
- Tests: native in `tests/test_native_accounts.py` (move, refused moves, top-level move, placeholder change and refusal with postings, delete with refusals and retry, chart import with parent read-back, idempotency and bad-row refusals); controlled in `tests/test_chart_accounts_controlled.py` (same rules plus CSV parser cases); offscreen UI in `tests/ui/test_account_changes.py` and `tests/ui/test_accounts_page.py` (edit dialog shows parent/placeholder and excludes self/children; delete and import actions on a controlled engine double; demo and no-company refusals).
- Verification: local run (Linux container, Python 3.12.3, pytest 9.1.1): `PYTHONPATH=src python -m pytest -q tests/test_chart_accounts_controlled.py tests/test_payroll_account_mapping.py tests/test_payroll_accounts.py` gave 39 passed, 18 subtests passed, exit 0. Full suite with native gate on windows-latest, workflow run 50841332485: 1433 passed, 0 skipped, 362 subtests, exit 0 (`evidence/phase-b-tests.json`; the merged commit has the identical tree). PR #13 merged.

## 2026-12-21 UI pass: modern theme from the reviewed design tokens (branch phase-b/ui-theme)

- Built: `src/aera/ui/theme.py` (Qt-free palette and style-sheet builder; holds a copy of `design-system/aera/aera-tokens.json`, checked equal to the JSON file by `tests/test_ui_theme.py`). `MainWindow.apply_appearance()` now applies Fusion style, Segoe UI 16 px body / 14 px data scale, the token palette roles and one application style sheet. Accent replaces primary and focus with contrast-safe text and focus-ring colours. New `system` theme (default) follows the operating-system colour scheme; Settings offers System, Light and Dark. Edit menu gains "Use system theme".
- Look: surface cards and tables with 6 px radius and 1 px border, 4 px controls, underline tabs with monochrome close icons (`src/aera/ui/assets`, packaged as `aera-ui-assets` in `packaging/aera-windows.spec`), styled navigation rail, buttons (primary action via the `primary` property on Save settings and Run report), inputs, header views, scrollbars, status bar and dialogs. Banking warning and account notice use theme colours instead of hardcoded hex.
- Layout fixes found while viewing offscreen renders: navigation keeps its width with many tabs open and hides its horizontal scrollbar; register filter row split into filters and dates with minimum widths; payroll table columns size to content (headers and role combo were clipped); default window size 1280 x 800.
- Evidence, offscreen renders (synthetic demo company, PySide6 6.12.1, QT_QPA_PLATFORM=offscreen): `evidence/ui-theme/dashboard-light.png`, `dashboard-dark.png`, `register-light.png`, `payroll-light.png`, `settings-light.png`, `settings-dark.png`, `dialog-account-light.png`.
- Verification, local (Linux container Ubuntu 24.04, Python 3.12, pytest 9.1.1, PySide6 6.12.1 offscreen with fontconfig/Qt runtime libraries unpacked under /tmp): `PYTHONPATH=src:tests python -m pytest -q` (pytest-qt UI tests included) gave 1369 passed, 82 skipped (native-gated tests; AERA_RUN_NATIVE not set here), 400 subtests passed, exit 0. Theme-only run `tests/test_ui_theme.py` gave 11 passed, 50 subtests passed, exit 0. UI suite `tests/ui` gave 197 passed, 3 skipped, exit 0.
- Verification, Windows (GitHub Actions windows-latest, image win25-vs2026, workflow `phase-b-tests` run 50855105781, commit 702676b, tree a9d6f67): 1451 passed, 0 failed, 0 skipped, 412 subtests passed, exit 0 (`evidence/phase-b-tests.json`). Windows ran the same default suite plus the native gate with the bundled GnuCash 5.17 engine, including the new theme and UI tests offscreen. PR #15 merged.
- Not verified: the desktop window on a real Windows display and with Segoe UI itself (renders used DejaVu Sans), 200 percent text scaling, screen readers, and the full M05 UI review (configurable columns, saved workspaces, keyboard entry in real flows). This is a theme pass, not an accepted UI milestone.

## 2026-12-21 Phase C item 5: five parked no-wage-tax states confirmed (branch phase-c/parked-states)

- Each of the five parked states was read on 2026-12-21 from a state primary source (URL, publisher, read date and exact quote in `src/aera/tax_rules.py` SOURCES and `evidence/no-wage-state-sources-2026.json`): Alaska Department of Revenue Personal Income page ("The State of Alaska currently does not have an individual income tax, therefore no employee withholding for state income tax is required."); NH Department of Revenue Administration Interest & Dividends Tax page ("The State of New Hampshire does not have an income tax on an individual's reported W-2 wages."; the I&D tax was repealed for periods beginning after 2024-12-31); Tennessee Department of Revenue GEN-34 ("Tennessee has no state income tax on earned income and therefore has no withholding requirements."); Washington Department of Revenue Income tax page ("Washington does not currently have an individual income tax."; the same page states a new 9.9% income tax begins Jan. 1, 2028 over $1 million of adjusted gross income, so the source needs review before tax year 2028, and the capital gains tax is not on wages); Wyoming Legislature LSO, Wyoming Statutory Tax Structure: Title 39 (Individual Income Tax 0%). Wyoming's source is the official Legislature, not the Department of Revenue.
- Code: `NO_WAGE_TAX_CONFIRMED_SOURCES` now covers all nine v1 no-wage-tax states (AK, FL, NH, NV, SD, TN, TX, WA, WY); `NO_WAGE_TAX_UNCONFIRMED` is empty. Pay runs for these five states no longer refuse; their state withholding is 0.00. No tax rate or rule other than zero state withholding was added.
- Tests: `tests/test_tax_rules.py` checks all nine states resolve to primary sources and the five new ones were read on 2026-12-21; `tests/test_payroll_v1.py` checks no v1 no-wage-tax state is left unconfirmed and the five previously parked states run with zero state withholding. States with a wage income tax still refuse the run.
- Verification, local (Linux container Ubuntu 24.04.5, Python 3.12.3, pytest 9.1.1, PySide6 offscreen): focused run `tests/test_tax_rules.py tests/test_payroll_v1.py tests/test_paycheck.py tests/test_payroll_cost_view.py tests/test_round6_tax_and_store.py tests/test_payroll_flow.py tests/test_payroll_deposits.py tests/test_pay_stub_pdf.py tests/test_payroll_run.py` gave 78 passed, 23 subtests passed, exit 0. Full default suite `PYTHONPATH=src:tests python -m pytest -q -p no:cacheprovider` gave 1371 passed, 82 skipped (native-gated, AERA_RUN_NATIVE unset), 418 subtests passed, exit 0. No native code changed; the Windows native-gate run was not repeated for this data-only change.
- Docs: `docs/architecture/v1-missing.md` (no states parked; all nine confirmed, WA 2028 note), `docs/architecture/future-work.md`, `docs/ROADMAP.md` v1.1 item 9 marked done. Merged via PR #19.

## 2026-12-21 Phase C owner decisions (branch phase-c/owner-decisions)

- The owner answered all six Phase C questions on 2026-12-21. Full record: `docs/architecture/phase-c-decisions.md`; machine-readable record: `evidence/phase-c-decisions.json`.
- M01 strict native journals: accepted for one CURRENCY/USD company with commodity fraction 100 and effective account SCU 100 including ROOT, one user, one process at a time, on Linux (Ubuntu 24.04, GnuCash 5.17 uninstalled build) and Windows (windows-latest, bundled GnuCash 5.17 engine). Multicurrency and lots are out of scope. Evidence runs: `windows-native-gate` 50825728248 (1412 passed, 0 skipped, 362 subtests, exit 0), `windows-exe-selfcheck` 50830024824 (9/9 checks, exit 0), `phase-b-tests` 50857489925 (1451 passed, 0 skipped, 412 subtests, exit 0). Acceptance fixture: `tests/test_native.py`. `MILESTONES.md` and `docs/architecture/v1-missing.md` now mark M01 accepted; no other milestone is accepted.
- Old-deposit correction: stays a counter-journal with its own `deposit_corrections` record; not added to the hash-chained audit log.
- Audit back-dating: keeps the real save clock; no back-dating by transaction date. Code change: `ReconciliationPreview.last_reconciled_at` in `src/aera/bank_review.py`; `review_text` now states that a later same-day change is not listed when the last reconciliation was saved without a time (older records only). New test: `tests/test_reconciliation_confirm.py`.
- Check printer layout: confirmed; net pay stays one voucher line and the stub carries the full earnings and deductions breakdown.
- Five parked states: confirmed from state primary sources (PR #19).
- Sales-tax footnotes (a), (b), (c): left unapplied; results keep the "base state rate only" notice.
- Verification, local (Linux container Ubuntu 24.04.5, Python 3.12.3, pytest 9.1.1, PySide6 6.12.1 offscreen): focused run `tests/test_reconciliation_confirm.py tests/test_reconciliation_changes.py tests/test_beginning_balance.py tests/test_bank_review.py tests/test_reconciliation_history.py tests/test_fresh_company_reconciliation.py tests/test_linked_bank_lines.py tests/ui` gave 281 passed, 3 skipped, 13 subtests passed, exit 0. Full default suite `PYTHONPATH=src:tests python -m pytest -q -p no:cacheprovider` gave 1372 passed, 82 skipped (native-gated, AERA_RUN_NATIVE unset), 418 subtests passed, exit 0. No native code changed; the Windows native gate was not repeated for this change.

## 2026-12-21 Phase D: release v1.0 Windows (branch phase-d/release-v1)

- Phase D finalises the v1.0 Windows release. It adds release notes for v1.0.0-pre4 (`docs/release/v1-pre4-notes.md`) that fold in the Phase C work (five no-wage-tax states confirmed, M01 accepted, old-deposit format, audit back-dating note, check layout, sales-tax footnotes) on top of the Phase B/A Windows results.
- Triggered a fresh bundled build on `main` (head commit ff96fa1) via `windows-bundled-build` run 50881938365 (queued at time of writing) so the packaged exe carries the Phase C source changes; evidence will be committed back to `main` by the workflow.
- Local default suite re-run on the Phase D branch (Linux container, Python 3.12.3, pytest 9.1.1, PySide6 offscreen): `PYTHONPATH=src:tests python -m pytest -q -p no:cacheprovider` gave 1372 passed, 82 skipped (native-gated, AERA_RUN_NATIVE unset), 418 subtests passed, exit 0, 92.44 s.
- GitHub release v1.0.0-pre4 to be created as a pre-release once the bundled build run completes and its artifact id is known.

## 2026-12-21 audit follow-up: web and Android foundations
- Audit improvements: `AssetsLoansPage` now reads through `ui/services.py`; fixed assets and loan records both persist in the company file (`assets`/`loans` record groups); added `ui/services.py` helpers and updated the offscreen UI test.
- Web: `src/aera/web.py` grew from a company list to a read-only web client with JSON endpoints (dashboard, accounts, reports, assets, loans, Taxora export) and a tabbed HTML page.
- Android: created a Gradle + Kotlin + Jetpack Compose project under `android/` that loads companies from the web API. No Android SDK is available here, so the APK was not built.
- Not done: the records-store group registration is still manual; encryption and multi-user roles remain deferred.
- Test run: PYTHONPATH=src:tests pytest test_taxora_export test_bank_categorization test_asset_register test_company ui/test_assets_page -> 40 passed, exit 0.

## 2026-12-21 reconciled-posting native test
- Added `tests/test_native_reconciled_posting_changes.py`: gated native test that posts a bank line, reconciles it on the real GnuCash engine, deletes the posting with an explicit reconciled override, and checks the next reconciliation lists it as a reconciled change that moves the beginning balance.
- Confirmed `company.py` `_change_transaction` computes `reconciled_touched` from native reconcile flags (`"y"`) and records it in the audit entry.

## 2026-12-21 Atlas/Taxora integration foundation

- Added `src/aera/taxora_export.py`: builds a Taxora-compatible export payload (schema_version `aera-taxora/1.0`) from Aera postings, account types/names, assets, vehicles, payroll and ownership. Includes a balanced trial balance with exact debit/credit decimal strings and source split ids, plus Aera's own profit-and-loss, balance-sheet and depreciation-schedule views. Missing records stay explicit (empty lists, never invented zeros). Verified against Taxora's `prepare_import` (status `review_required`, posted false) via `tests/test_taxora_export.py` (6 tests) and the Taxora CLI.
- Added `src/aera/bank_categorization.py`: LLM-assisted bank-statement categorisation foundation. Produces a reviewable `CategorizationProposal` (suggested account + confidence + optional question per line) using a pluggable LLM callable, with a deterministic keyword fallback and human-approval gate (`apply_decisions`). Nothing is posted. Tests: `tests/test_bank_categorization.py` (5 tests).
- Test run: `PYTHONPATH=src:tests pytest tests/test_taxora_export.py tests/test_bank_categorization.py` -> 11 passed, exit 0.
- Atlas/Atlantis full integration (bank feed handling, bookkeeper assistant, Ollama wiring) remains a larger follow-up; this slice delivers the deterministic, testable foundation and the Taxora export contract.

## 2026-12-21 Atlas/Taxora audit follow-up: full web and Android client, security, registry

- Records store: `src/aera/records_store.py` now registers each record group once in `GROUP_CODECS` (encoder + decoder); `_KEYS` is derived from it. Added groups `users` and `tax_mapping`. Round-trip, deterministic-encoding, unknown-key and schema tests pass unchanged.
- Encryption: `src/aera/encryption.py` implements RFC 8439 ChaCha20-Poly1305 (standard library only; verified against the RFC test vector) with PBKDF2-HMAC-SHA256 password keys. `CompanyStore.create(..., password=...)` and `CompanyService.create(..., password=...)` store an encrypted company: the native payload, the records document and draft payloads are encrypted inside the `.aera` file; metadata stays readable so the file can be unlocked. `encryption.unlock_company(path, password)` checks the password and keeps the key in process memory only. Wrong password or tampered bytes are refused. Plaintext files work unchanged. Scope limit: audit_events and receipts tables stay plaintext; this is not a full-file SQLite encryption product.
- Users and roles: `src/aera/security.py` saves users in records group `users` (PBKDF2 password hashes with per-user salt; plaintext passwords are never saved). Roles: admin (all permissions, including user management and overrides), manager (post, edit, delete, accounts, records, reconcile, payroll, export), user (view, post, records, export). `require_permission` is called by every web write path. The last active admin cannot be demoted or deactivated.
- Web client (`src/aera/web.py`): sign in, first-admin setup, logout, role-checked JSON API and single-page UI. Read endpoints: dashboard, accounts, company, postings, reports, assets, loans, Taxora export (now includes saved assets and saved tax mapping), users. Write endpoints: post journal, edit and delete transactions, create/edit/delete accounts, save/delete assets, save/delete loans, save tax mapping, add users and change role/active. Without a native engine all write endpoints refuse with 503 and change nothing.
- Desktop: asset and loan screen now has New/Edit/Delete dialogs (asset and loan records) backed by services; opening an encrypted company asks for its company password. Company/Help scope notice updated to match the new security scope.
- Android: `android/` now has a full Compose client over the same web API (`Api.kt`, `MainActivity.kt`): sign in or first-admin setup, Dashboard, Accounts, Journal list and post, Reports, Assets list/add, Loans list/add, Taxora, Users list/add. NOT built: no Android SDK or Gradle in this environment, so the APK was not compiled or run. See `docs/android/README.md`.
- Taxora: `services.build_taxora_export` now includes saved assets and the saved tax account mapping by default; `save_tax_mapping`/`read_tax_mapping` added.
- Tests added: `tests/test_encryption_security.py` (RFC vector, tamper/wrong key, encrypted company on disk, wrong password, users/roles/last-admin), `tests/test_web.py` (auth, role denial, posting, assets/loans/taxora, setup, encrypted login, no-engine refusal), extended `tests/ui/test_assets_page.py` (dialogs, save, delete) and `tests/ui/test_shell.py` (scope notice).
- Verification, local default suite (Ubuntu 24.04, Python 3.12.3, pytest 9.1.1, PySide6 offscreen): `PYTHONPATH=src:tests QT_QPA_PLATFORM=offscreen python -m pytest -q -p no:cacheprovider` -> 1403 passed, 83 skipped (native-gated tests; `AERA_RUN_NATIVE` not set), 418 subtests passed, exit 0.
- Not verified: native gate was NOT run in this environment (no built GnuCash 5.17 here; `.runtime` has no gnucash-build and `AERA_GNUCASH_PYTHON` is unset). `tests/test_native_reconciled_posting_changes.py` remains unrun; the Android APK was not built; the desktop window was not viewed on a real display.

## 2026-12-21 second batch: attachments, benchmarks, backups, AI, Taxora import, web/Android parity extensions

- Attachments saved in the company file: `src/aera/attachment_store.py` stores file bytes (base64), SHA-256, size, uploader and time in records group `attachments` (10 MiB per file, 50 MiB total, duplicate content and unsafe names refused; hash verified on every read; `verify_all`). Desktop `attachments_page.py` now has Add / Save / Delete over the selected transaction. Web: `GET/POST /api/attachments`, `GET /api/attachments/content`, `POST /api/attachments/delete` and an Attachments panel. Android: `attachments()`, `addAttachment()`, `deleteAttachment()` and an Attachments tab/form.
- Benchmarks: `src/aera/benchmark_store.py` stores caller-supplied benchmarks (metric, value, unit, source, as_of, limits) in records group `benchmarks`; `compare_metric` returns differences; web `/api/benchmarks` + `/api/benchmarks/delete` and panel; Android list/save + tab.
- Scheduled external backups with rotation: `src/aera/backup_schedule.py` saves external folder, keep count and interval in records group `backup_schedule`; refuses a folder equal to or inside the company folder; `run_due_backup` skips when not due and rotates old backup folders via `backup.rotate_backups`. `backup.backup_company` now copies encrypted companies (key remembered in memory only for the verification copy) and `verify_backup`/`restore_backup` accept `password=`. Web: `/api/backup/schedule`, `/api/backup/run`, `/api/backups`; Android: schedule/save/run/backups + tab. No OS-level background scheduler is installed; a run happens when triggered from the app, web, or `run_due_backup`.
- AI features (optional, local-first, nothing posted): `src/aera/ai_service.py` adds `categorize_bank_lines` (reviewable proposal, deterministic keyword fallback, `posts_nothing`) and `ask_bookkeeper` (deterministic fallback; optional Ollama chat via `ollama_client.make_chat_llm` with `AERA_OLLAMA_URL`/`AERA_OLLAMA_MODEL`). Web `/api/ai/ask`, `/api/ai/categorize` + AI panel; Android `askAi()`, `categorizeAi()` + tab. Web/Android default to the deterministic path (`use_llm=false`).
- Taxora round trip (import side): `src/aera/taxora_import.py` accepts adjustment proposals matching `schemas/taxora-adjustment-v1.schema.json`, refuses `tax_only`, requires explicit `approved is True`, checks company id and current book SHA-256, posts financial-book adjustments through `post_and_record` with idempotency by `journal.command_id`. Web `POST /api/taxora/import` (permission `post`, native engine required).
- Security: added permissions `backup` and `ai` (admin/manager backup; all roles ai); `CompanyStore.rekey(new_password)` re-encrypts an encrypted company to a new password; web `POST /api/company/password` (admin).
- Web parity additions: parties list/save, documents list/create/payment/deposit, post document/payment/deposit (native engine required), budgets list/save, plus panels for Parties, Documents, Budgets, Attachments, Backups, AI, Benchmarks. Android additions match these API calls (tabs/forms for parties, documents, budgets, attachments, backups, AI, benchmarks). Android APK still NOT built (no Android SDK/Gradle here).
- Tests: `tests/test_full_scope_batch.py` (attachments round trip/tamper/refusals, benchmarks, backup rotation/encrypted verify/schedule, AI fallback and LLM path, Taxora import post/idempotency/refusals, rekey), updated `tests/ui/test_attachments_page.py`, extended `tests/test_web.py`.
- Verification, local default suite (Ubuntu 24.04, Python 3.12.3, pytest 9.1.1, PySide6 offscreen): `PYTHONPATH=src:tests QT_QPA_PLATFORM=offscreen python -m pytest -q -p no:cacheprovider` -> 1419 passed, 83 skipped, 418 subtests passed, exit 0.
- Not done / blocked: tax forms (W-2/W-3/W-4/W-9/940/941/944/1096/1099), state withholding payroll taxes, real company file migration, live bank feeds, tax-basis and tax depreciation rules, sales tax depth, check printing/positive pay layouts, multi-currency, Windows installer/final release, UI review items (configurable columns, saved workspaces, keyboard flows, 200% scaling, screen readers) and full desktop parity for banking review/reconcile, payroll runs, checks, reports tables on web/Android. These need official form specs/state data, real sample files, feed credentials, printer/bank specs, a Windows runner or an Android SDK, or are large separate efforts. Native gate still not run here (no GnuCash 5.17 build; `AERA_GNUCASH_PYTHON` unset).

## 2026-12-21 web and Android parity pass; GitHub APK build workflow

- GitHub APK build: added `.github/workflows/android-apk.yml`. It runs on pushes to `main` and `integration/atlas-taxora` that touch `android/` and on manual dispatch. It installs JDK 17, Android SDK platform 34 / build-tools 34.0.0 and Gradle 8.7, runs `gradle :app:assembleDebug` in `android/`, and uploads the artifact `aera-android-debug-apk` (30-day retention). Manifest theme fixed to the platform theme (`@android:style/Theme.Material.Light.NoActionBar`) so no missing Material XML dependency breaks resource linking. The Android build was NOT run locally (no Android SDK/Gradle in this environment); its result comes from the GitHub Actions run.
- Web API and UI parity additions in `src/aera/web.py`: tasks, reconciliation summary, payroll runs/roles, approve pay run, post pay run to ledger (native engine), payroll accounts set/clear/create, employer payroll tax estimate, budget variance, backup create/list under an explicit root folder.
- Banking on the web: `GET /api/banking` (saved bank lines and reconciliation warning), `POST /api/banking/import` (OFX/QIF/CSV with column mapping or a saved mapping), `POST /api/banking/categorise`, `POST /api/banking/match`, `POST /api/banking/post` (native engine), two-step reconciliation: `POST /api/banking/reconcile-preview` returns the review text and a server-held preview token, `POST /api/banking/reconcile` saves only with that exact confirmed preview via `reconcile_native` (GnuCash flags; native engine required). Web page panels for Banking, Payroll, Taxes, Budgets variance, account create, posting delete with reason and reconciled override, invoice/bill create and post, attachment download, user role/active controls and company password change.
- Fixed web report endpoint fields (`state`/`reason` with `status`/`message` aliases) and rendered report rows as tables in the web UI.
- Services (`src/aera/ui/services.py`): added `pay_runs_payload`, `banking_state`, `import_bank_file`, `bank_categorise`, `bank_match`, `bank_post`, `bank_reconcile_preview`, `bank_reconcile`, `budget_variance_payload`. CSV mapping dicts convert to `ColumnMapping`; the mapping is saved for the bank account after a successful import.
- Android additions: `Api.kt` data classes and calls for tasks, reconciliation, accounts create, payroll (runs, roles, approve, post, create accounts, set/clear role), tax estimate, banking (state, import with CSV mapping, categorise, post, reconcile preview/confirm), budget variance, backup list/create, user role/active and company password; `MainActivity.kt` tabs/forms for Banking, Payroll, Taxes and Add account. `docs/android/README.md` updated.
- Tests: extended `tests/test_web.py` (`test_payroll_taxes_tasks_reports_and_banking`: tasks/reconciliation/payroll reads, tax estimate, missing run refusal, report state, CSV bank import with mapping, banking state, post refusal on an unmatched line, budget save and variance).
- Verification, local default suite (Ubuntu 24.04, Python 3.12.3, pytest 9.1.1, PySide6 offscreen): `PYTHONPATH=src:tests QT_QPA_PLATFORM=offscreen python -m pytest -q -p no:cacheprovider` -> 1420 passed, 83 skipped, 418 subtests passed, exit 0.
- Not verified: Android compile/APK (by GitHub Actions only, not run yet at commit time); native GnuCash calls (payroll post, bank line post, native reconcile, document post, account create) still need a configured engine and were not run here; desktop UI not viewed.

## 2026-12-21 final web and Android parity pass (all desktop screens and actions)

- Web API: register rows (`GET /api/register`), party history (`GET /api/parties/history`), report accounts (`GET /api/reports/accounts`), report export (`GET /api/reports/export`, csv/html/xlsx/pdf as base64), chart import (`POST /api/accounts/import`), posting edit without full splits (`POST /api/postings/edit` keeps existing splits), deposit correction preview and confirm (`POST /api/documents/deposit-correction/preview` and `/api/documents/deposit-correction`), live SimpleFIN sync (`POST /api/banking/sync`, URL used once and never saved; falls back to `AERA_SIMPLEFIN_ACCESS_URL`), backup restore to a new file (`POST /api/backup/restore`, never overwrites), demo company (`POST /api/demo`) and new company (`POST /api/companies/create`, native engine required). Document create and payment responses now return objects (`{"id": ...}`, `{"payment_id": ...}`).
- Web screens: every desktop screen now has a panel: Dashboard (with tasks and reconciliation), Accounts (add/edit/delete, import chart), Register, Journal (post, edit description/date, delete with reason and reconciled override), Banking (lines, CSV/OFX/QIF import, SimpleFIN sync, categorise, match, post, reconcile preview/confirm), Parties (add/edit/history), Documents (create, post, payments, deposits, deposit correction), Reports (table, account picker, exports), Payroll (runs, approve, post, roles, create accounts), Budgets (save, variance), Taxes, Attachments (upload/download/delete), Assets and Loans (add/edit/delete), Backups (schedule, run, list, restore), AI (ask, categorise), Benchmarks, Taxora, Company (details, password change), Users (add, role, active, password change). Login screen can create a company or load a demo company; header has theme (system/light/dark) and accent colour saved in browser localStorage. JavaScript syntax checked with `node --check`; all onclick handlers resolve to defined functions.
- Services (`src/aera/ui/services.py`): `register_rows`, `edit_posting_fields`, `import_chart_csv`, `bank_sync_simplefin`, `report_export`, `create_company_file`.
- Android: `Api.kt` and `MainActivity.kt` extended with screens/forms for the same actions: Register, report export to app storage, account edit/delete/import chart, posting edit/delete, party edit/history, payments/deposits/deposit correction, budget create, backup list/restore, SimpleFIN sync, bank match, reconcile preview/confirm, benchmark delete, AI categorise, user role/active, company details and password change, new company and demo company on the sign-in screen. Android Java/Kotlin was not compiled locally.
- GitHub Android workflow fix: `android-actions/setup-android@v3` does not exist (run 50907915150 failed at that step). The workflow now uses `actions/checkout@v5`, `actions/setup-java@v5` and `android-actions/setup-android@v4` (all tags verified to exist).
- Tests: extended `tests/test_web.py` (`test_register_parties_documents_backups_and_new_company`: register, party edit/history, document + payment + deposit, deposit correction refusal, report export format refusal, chart import refusal, backup create + restore to new file + overwrite refusal, demo company, new encrypted company, SimpleFIN refusal without URL).
- Verification, local default suite (Ubuntu 24.04, Python 3.12.3, pytest 9.1.1, PySide6 offscreen): `PYTHONPATH=src:tests QT_QPA_PLATFORM=offscreen python -m pytest -q -p no:cacheprovider` -> 1421 passed, 83 skipped, 418 subtests passed, exit 0.
- Not verified here: the Android APK build (runs on GitHub Actions only), native-engine writes (account/import chart, payroll post, document/payment/deposit post, bank line post, native reconcile, SimpleFIN network sync) and the desktop UI on a display.

## 2026-12-21 Android APK build verified on GitHub Actions

- Fixed two build blockers found from the GitHub run annotations: the workflow actions (`checkout@v5`, `setup-java@v5`, `setup-android@4`; `setup-android@v3` does not exist) and missing `android/gradle.properties` with `android.useAndroidX=true`. Added error-annotation output to the build step so Gradle errors are visible from the run annotations.
- GitHub Actions run 50911730291 on commit `5f39938` (branch `integration/atlas-taxora`, workflow `android-apk`): Build debug APK success, Upload APK success. Artifact `aera-android-debug-apk` published (30-day retention). This is the first verified compile of the full Android client (all tabs and forms added up to commit `d754b12`).
- The debug APK is for testing; it is not signed for release.

## 2026-12-22 report columns, register columns, licence notices (branch claude/cool-ritchie-p3kff8)

Chosen to stay clear of open PR #23 (encryption, roles, web, Android, asset and loan screens, attachments).

- Reports: a Columns choice (Total only, Years, Quarters, Months) for P&L, balance sheet, trial balance and cash flow. Years and quarters follow the company fiscal-year start month; partial periods are marked "(part)"; flows have a Total column; accounts are merged by ID; more than 60 columns is refused. XLSX writes every amount column as a number; PDF splits wide tables.
- Register: "Columns..." dialog and header drag; order and visibility saved in the user settings file. Date, Description, Deposit and Withdrawal cannot be hidden. An older Aera reading a settings file with these new keys falls back to default settings.
- Packaging: `scripts/collect_licenses.py` puts licence texts and notices into the packaged app and fails the build if one is missing. Inventory limits are stated in the notices file. No distribution licence is chosen.
- Status correction: SimpleFIN sync was already built; the v1 record that called it a stub is updated.
- Verification, local (Linux container, Python 3.13.18, pytest 9.1.1, PySide6 6.12.1 offscreen): `PYTHONPATH=src:tests python -m pytest -q -p no:cacheprovider` gave 1408 passed, 77 skipped (native-gated, AERA_RUN_NATIVE unset), 418 subtests passed, exit 0. PyInstaller 6.22.3 built the spec on Linux with the `licenses` folder present.
- Not run: the native GnuCash gate, any Windows run, a real display.

## 2026-12-22 merge of PR #23 and PR #24, web server fixes

- Combined `integration/atlas-taxora` (PR #23) with this branch and reviewed its web server before merging. Fixed: script injection through names in page handlers; cross-site and DNS-rebinding requests; first-admin setup, company creation and demo open to remote clients; no company-folder limit (`--dir` now works); sessions keeping old roles after deactivation or demotion; negative Content-Length. Tests: `tests/test_web_security.py`.
- Fixed: the licence collector left out the LGPL text on Windows, where the Qt wheels carry only a commercial licence file.
- Verification, Windows (GitHub Actions `phase-b-tests` run 51114943159, commit cdb3359, default suite plus native gate with the bundled GnuCash 5.17 engine): 1545 passed, 0 failed, 1 skipped, 430 subtests passed, exit 0 (`evidence/phase-b-tests.json`). The run is marked failed only because the log artifact upload step failed.
- Closed as out of date: PRs #1, #3 and #4; their branches are kept.
- Still open in the web and encryption work: no login rate limit; traffic is plain HTTP; encryption is the project's own ChaCha20-Poly1305 code and has had no outside review; native staging files are written unencrypted; accounts created on the web are not asked for by the desktop app.

## 2026-12-22 security, installer, ports from PR #1, desktop polish (branch claude/cool-ritchie-p3kff8)

- Security: web login lockout (5 failures, 15 minutes); TLS with --cert/--key, plain HTTP beyond this computer only with --allow-plain-http; `cryptography` ChaCha20-Poly1305 with the same file format; desktop sign-in and role checks for companies with users; stale plain-text staging folders removed.
- Packaging: unsigned Inno Setup installer, built and checked by `windows-bundled-build`.
- Ported from closed PR #1, calculators only (no screens, nothing stored): inventory costing, transaction rules, categorisation history, recurring labels. Not ported: repairs warning (needs account roles), hidden backups and ledger view (main has its own backup schedule).
- Desktop: calculated report rows with saved templates; register column widths are remembered.
- Verification, local (Linux, Python 3.13, PySide6 offscreen): `PYTHONPATH=src:tests python -m pytest -q -p no:cacheprovider` gave 1549 passed, 79 skipped (native-gated), 474 subtests passed, exit 0. Windows results are recorded in `evidence/`.
- Still open: encrypted temporary files are not possible while GnuCash needs a plain file (folders are deleted after each operation); no outside security review; distribution licence, code signing certificate, SimpleFIN token, sample company files, state tax sources and forms need the owner or official sources; most milestones other than M01 have no formal acceptance.

## 2026-12-22: test company, 2026 forms, new screens

- Built-in synthetic test company (no password), opened on first run and from File > Open test company.
- 2026 941, 940, 944, W-2, W-3, 1099-NEC and 1096 filled into the official IRS PDFs; a Tax forms screen.
  941, 940, W-2 and 1096 layouts were checked visually; 944, W-3 and 1099-NEC were not. W-2 Copy A, W-3
  and 1096 printouts are not fileable.
- Illinois 2026 withholding (IL-700-T example). State unemployment 2026 wage bases and rates are recorded
  as data but not used by payroll or any screen.
- Desktop: create pay runs; Inventory and Rules and recurring screens; saved workspaces; accessible names.
- Milestone assessment: docs/architecture/milestone-acceptance.md (only M01 accepted).
- Linux suite: 1598 passed, 80 skipped. Windows runs on the final head are recorded under evidence/.

## 2026-12-22 (later): more states, forms and screens

- State unemployment in pay runs at the employer's entered rate, with its own payable account.
- Withholding added for AZ, GA, KY, LA, MI, PA, UT, each from its 2026 publication (see
  src/aera/state_withholding.py).
- W-4, W-9, W-2c and corrected 1099-NEC. E-file formats not built: the SSA specification download was
  refused and the IRS IRIS templates need a filer code.
- Screens: estimates and purchase orders, mileage, funds and HOA, job costing, group companies, close
  checklist. Company rename. A process-kill test for writes.
- Fixed: the IRS PDFs had never been committed (ignored by *.pdf), so a clean checkout could not fill forms.
- Linux suite: 1621 passed, 80 skipped.

## 2026-12-22 (third pass): employees, checks and more screens

- Saved employees that fill a new pay run; check printing with a numbered register, void and positive-pay
  export; double-click from a summary report to the account ledger; financial package (cover, note, P&L,
  balance sheet, trial balance); variable-rate loan, accrual, forecast and workpaper screens.
- Check alignment is unverified on real stock. Linux suite: 1629 passed, 80 skipped.

## 2026-12-23: state withholding, full web and Android

- 2026 wage withholding for 36 states, each from that state's publication (src/aera/state_withholding.py).
  Refused: DC, DE, IN, MA, NC, NM (no usable official 2026 document obtained). Local taxes are not
  calculated, except the Maryland county rate the user enters. VA uses the formula dated April 2024;
  Montana has tables only for the pay frequencies its guide prints.
- Web: the 17 desktop-only screens (worksheets, employees, inventory, rules, checks, tax forms, payroll
  payments and reversals, credit notes and refunds) with the same calculation code and role checks.
  Screen logic moved out of the Qt files into worksheet_logic, check_service, rules_service,
  inventory_service. Checked in Chromium at phone width.
- Android: opens the web interface in the app; native screens kept as "Classic screens". Needs the server.
- Linux suite: 1685 passed, 80 skipped.

## 2026-12-23 (later): QuickBooks-style home, bank review and lists

- Home screen first on desktop, web and Android: bank lines to review, workflow steps, balances, reminders.
- Several windows: desktop tabs, tiled, cascaded or separate windows; on the web, "Open in new window" keeps
  the sign-in and other windows refresh or say the books changed.
- Bank review in place: category and Add on each line, Match, Add all, To review / In the books / All.
- Reversed signs: importing a credit card file whose charges are positive shows a warning with the reverse
  box ticked; the choice is remembered per account. Lines still to review can be reversed later.
- "+ Add new account" in account boxes. Merging moves entries, bank feed, rules and budgets, bank-linked
  accounts included. Inactive accounts, contacts and employees are not offered, and inactive accounts are
  refused for new entries. A closing entry is dated the account's last transaction.
- Customers and vendors can be merged too; the web can move an account to another group.
- 38 states: Indiana and North Carolina added. Refused: DC, DE, MA, NM.
- Workflow ideas came from QuickBooks and the SlowBooks dashboard; no code, text or schema was copied.

- Loans: eight payment frequencies, due dates, a payment schedule, and recording each payment once, split
  between principal and interest, on desktop and web.

- Upgrades: a file written by release v1.0.0-pre4 is a test fixture and opens with its records. Before a version
  with a different file layout first opens a company, Aera makes a verified backup (desktop: its backups folder;
  web: "Aera backups" beside the company). The older release refuses a newer file without changing it.

- Payroll fix: 401(k) deferrals now stay in Social Security, Medicare, FUTA and state unemployment wages (IRS Pub. 15);
  before, any pre-tax deduction lowered them. Cafeteria plan deductions still lower them. PA taxes 401(k) deferrals
  and NJ taxes cafeteria plan deductions. Employer match, W-2 box 12 code D and box 13, W-3 box 12a.
- Web: a New pay run screen (the web could approve and post runs but not start one).
- Direct deposit: a NACHA (PPD credit) bank file from an approved pay run, desktop and web, refused a second time
  unless asked for. Layout checked against East West Bank's published specification; no bank has checked a file yet.
  Bank account numbers are stored in the company file, protected only if the file is encrypted.
- Web fixes: Delete on a journal entry could never succeed (it reused the entry's spent command ID; Android's classic
  screens too); editing a contact erased its address, phone and terms; an edit or delete made from an old copy of an
  entry or contact is now refused instead of overwriting someone else's change.
- Web and Android without a connection: while the page stays open, journal entries can still be written, wait on the
  device, are announced on Home and post once when sent. The page itself cannot be opened without a connection.
- Phase-b runs on a0c130e1, ab2448f2, e5c66a84 and b38826a0 failed. The run on b38826a0 failed two native bank-page
  tests that looked for posted and matched lines under the new "To review" default; the tests now show all lines.
  (Fixed test re-run here on GnuCash 5.5 only; Windows result pending.)

- 2026-12-23: all three builds passed on 88e06e2e (phase-b run 51427496207). Work paused at the owner's request.

- Worksheet screens read the books: fund amounts, owner entries, forecast history, group balances; accrual tie-out.
- Fixed: invoices, bills and card fees posted to whichever account had the lowest internal ID (a fee could land in
  payroll wages). Accounts are now chosen by code, can be set by the user, and reversals use the original's accounts.
- Payroll: 403(b), SIMPLE IRA, HSA; employee change history; state unemployment by quarter. Purchases by vendor.
- Linux suite passes. Not yet checked: these changes on a real screen or with the GnuCash engine (CI pending).

- 2026-12-24 (Claude Duet, loans and assets): MACRS tax depreciation by jurisdiction from IRS Pub 946 (Tables
  A-1 to A-7a, the 40% mid-quarter test, disposal-year fractions) with a tax-ready report that cites its sources;
  ASC 842 operating and short-term lease schedules, journals posted once and a ledger tie-out; loan rate changes,
  actual-day interest, lender statement tie-out and approved automatic import splits with fees and escrow; land and
  building split, repairs-as-capital review and recorded market values. Fixed: saving a second asset failed. Tests use
  Pub 946's worked examples and hand-worked figures. Linux suite: no new failures (the six that fail here need the
  UI wheels, which this machine can't load). Not checked: screens for these, or the GnuCash engine run (CI).
- 2026-12-24 later (Claude Duet, with the UI libraries installed): desktop and web screens for loans (statement
  check, automatic splits), leases, tax depreciation, property purchase, market values, repair check, the bank import
  log and loan payments from a bank line, entry job/project/class/fund, and a protected group company's sign-in.
  Check designer (positions saved per company, sample page); HSA limit counts months of coverage and amounts paid
  outside payroll; bank suggestions show how sure they are; desktop AI page checks the model server; the web page
  opens offline from the device's copy for journal entries. Full suite with the UI libraries, offscreen: no
  failures. Not checked: a real screen, a real printer, Windows, or the GnuCash engine run.

### Next work

See [docs/WHAT_IS_LEFT.md](docs/WHAT_IS_LEFT.md).

## 2026-12-24 browser edition (branch claude/cool-ritchie-p3kff8)

- PR #26 merged; pre-release not published (the session may not create releases).
- Added aera.xml_engine, aera.browser, browser/, scripts/build_pages.py, pages workflow. See docs/BROWSER.md.
- Verified locally: Linux suite; agreement with GnuCash 5.5; Chromium run of 48 screens, download and reopen.

## 2026-12-25 audit remediation pass (Freebuff, version 1.0.0-pre6 / Android 0.3.0)

- Source: `Aera_Comprehensive_Audit_2026-12-24.md`. Full mapping in `docs/audit/2026-12-25-remediation.md`.
- Browser P0: `src/aera/browser.py` no longer deletes existing work files; unique non-colliding names; uploads
  validate a temp file before a move and leave the open company intact on refusal; dirty flag tracked; `snapshot()`
  for autosave; `_opened()` reports encryption. `browser/boot.js` adds Download / Discard / Cancel guard, IndexedDB
  recovery copy with Resume, File System Access save when supported, visible save-state chip and beforeunload warning.
  `scripts/build_pages.py` styles the new header/status controls.
- Browser XML subset: `src/aera/xml_engine.py` fails closed on business subledgers, lots, split slots, unknown
  book/transaction/split elements, non-USD commodity declarations and non-USD prices. `docs/BROWSER.md` documents
  the supported subset and recovery-copy limits.
- Web: login and `/api/company` report `encrypted`; company page shows file encryption and Aera version; header shows
  "Encrypted file" or "Plaintext file"; service worker cache version bumped to v2; pages workflow runs browser/web tests.
- Desktop UI: asset/loan text summaries replaced with sortable searchable tables and grouped tools; settings page
  grouped and filterable with live company security state; inventory shows a danger-styled nonposting banner and
  result notice; Company page shows file encryption and version. `src/aera/__init__.py` version `1.0.0-pre6`.
- Android: WebView text zoom follows device font scale; WebView state and server URL restore after recreation;
  lifecycle pause/resume/destroy; renderer-crash recovery; file/content access and mixed content disabled; offline
  queue guidance. `versionCode` 3, `versionName` 0.3.0.
- Verified locally (Linux VM, Qt offscreen with PySide6 6.12.1): 145 passed, 2 skipped (native GnuCash XML tests,
  `AERA_RUN_NATIVE` unset), 50 subtests passed across browser, XML engine, web, settings, assets, inventory, shell,
  asset tools, theme and web conflict tests; a further 26 passed in theme/workspace/posted-books/more-features/
  web-AI-settings/package-bundle checks. `scripts/build_pages.py .runtime/site-check` built index, boot.js,
  worker.js, app.zip and .nojekyll. `node --check` passed for boot.js and worker.js.
- Real Chromium run of the built pages site (Pyodide 0.28.3): example opened, header showed `Plaintext file`,
  autosave recovery copy written to IndexedDB, Unsaved changes dialog worked (Cancel kept the company), Discard made
  the open-file panel available and Back returned safely, a fresh tab offered Resume and restored the company, and
  Download a copy cleared the unsaved state. This run caught and fixed three boot.js/worker.js defects.
- Not verified: native GnuCash round trip, Windows bundle/installer build, Android Gradle/APK build and emulator
  smoke, real Windows/Android device visual review. No Windows installer or APK was produced in this session.

## 2026-12-25 second audit remediation pass (Freebuff, version 1.0.0-pre7 / Android 0.4.0)

- Full mapping and limits: `docs/audit/2026-12-25-remediation.md`; security review record:
  `docs/security/2026-12-25-independent-review.md`.
- Inventory posting: `src/aera/inventory_posting.py` and the desktop Inventory page post receipts, issues and
  adjustments through the ledger, with item costing and a ledger reconciliation view. Desktop only; no
  void/reversal; no invoice/COGS link.
- Itemized documents: `src/aera/itemized_documents.py` and `src/aera/ui/document_editor.py` add desktop itemized
  invoice and bill editors (line grid, tax, discount, terms, drafts, approval, edit, void, preview/print). The
  item reference is now labeled `Item ref. (no inventory post)` and printed as not inventory; it does not post
  inventory or COGS. Desktop only.
- SimpleFIN: `simplefin.py` adds setup-token claim, retries, redirects and redacted errors; `simplefin_store.py`
  stores credentials per company file (`for_company`) with `0600` permissions; desktop Banking has Link SimpleFIN
  and saved-credential sync; web has `GET /api/banking/simplefin`, connect/revoke and sync rules. Linking,
  revoking and typed-URL sync need `reconcile`; saved-credential or server-environment sync needs `records`.
  Live provider acceptance was NOT run (no token); the test skips unless a token is set.
- OCR: Windows packaging wiring for Tesseract + pypdfium2, licence files and notices, Bank review Statement page
  button, and a review-only statement viewer. The Windows build and Tesseract were NOT run here; per-line
  date/amount edit is not built.
- Loan auto-split: `src/aera/loan_review.py` and the desktop banking review dialog approve, post (idempotent) and
  undo loan split payments. Approver and actor are bound to the signed-in user; boundaries check `records` and
  `post`. No dual-control second approver.
- Lease/tax/property: desktop lease wizard, lease accounting views, book-vs-tax, property preview, repair review
  and market values. Not in web/Android.
- Texas Form C-3 and Mississippi UI quarterly payroll worksheets (`state_returns.py`, desktop Taxes page).
  Worksheets only; no e-file; no SSN storage. Mississippi line labels partly rely on indexed instruction text
  because the MDES PDF was offline.
- Roles: permission matrix in `security.py` / `services.py` / `web.py` / `mcp_server.py`; payroll GET routes now
  require `payroll` at route and service level; SimpleFIN permissions tightened; desktop AI settings now call
  `services.save_ai_settings`.
- Independent review: the `freebuff-auditor` AI agent in the same workspace (not an outside human or firm)
  returned PASS WITH FINDINGS. The High finding (payroll GET routes readable by a viewer) and the Medium
  credential-scope, explicit-URL, loan approver-binding, itemized item-link labeling and AI-settings findings
  were fixed or mitigated. Residual risks: browser edition has no accounts; some pure domain helpers rely on
  screen/route checks; credential file is plaintext with `0600`; no real outside review.
- Version: `src/aera/__init__.py` `1.0.0-pre7`; Android `versionCode` 4, `versionName` 0.4.0 (no APK built here).
- Verified on the final tree (Linux VM, Python 3.12.3, PySide6 6.12.1 offscreen, synthetic fixtures):
  - Full non-UI suite (`pytest -q tests --ignore=tests/ui`): 1767 passed, 87 skipped, 773 subtests passed in
    634.68 s. Skips include native GnuCash tests and live SimpleFIN acceptance.
  - Full Qt UI suite (all 53 files under `tests/ui`, three parallel shards): 359 passed, 3 skipped (135 passed
    in 511.55 s; 126 passed in 396.73 s; 98 passed, 3 skipped in 226.91 s). The 3 skips are native GnuCash UI
    tests in `test_banking_page_native.py`.
  - Focused post-review batch (role enforcement, web/desktop SimpleFIN, SimpleFIN acceptance, loan review,
    loan payment dialog, banking sync button, document editor, itemized documents): 155 passed, 1 skipped
    (live SimpleFIN), 184 subtests passed in 97.25 s.
- Not verified: live SimpleFIN token run, Windows build with OCR, Android APK/emulator, real-device checks,
  native GnuCash posting round trip, web/Android parity for the new desktop screens, itemized inventory/COGS
  posting, outside human security review, signed release artifacts/SBOM/feature registry.

## 2026-12-25 third-pass follow-up (Freebuff, version 1.0.0-pre7 / Android 0.4.0)

- Full mapping: `docs/audit/2026-12-25-remediation.md` (third-pass section); review record:
  `docs/security/2026-12-25-independent-review.md` (follow-up AI review); feature status: `docs/feature-registry.json`.
- Itemized to inventory/COGS: an itemized invoice or bill line whose item matches a saved inventory item now
  creates a stock movement and COGS/inventory splits (invoice) or stock-in at the line cost (bill) in the same
  posting command on desktop and web. Blank item references stay free text. Credit notes on item-linked documents
  are refused; posted item-linked documents have no automatic reversal yet (message says to reverse with a manual
  journal entry and adjust stock separately). Posting needs a known costing method and earlier movements.
- Inventory void: `inventory_posting.void_movement` / `inventory_service.void_movement`, desktop and web
  Inventory pages void the latest posted manual movement for an item with a reversing entry dated `void_on`.
  Document movements, earlier movements, unposted movements and repeated voids are refused.
- Bank line edit: `BankLineBook.edit_line` / `bank_review.edit_line`, desktop `Edit line...` dialog and web
  Banking panel `Edit a bank line` change date, amount or description of an unmatched or categorised line.
  Matched/posted lines are refused; the ledger is unchanged and no separate edit history is kept.
- Web screens (the Android WebView app opens them): inventory posting/void/reconcile, itemized documents,
  loan tools (statement, rule, review, post, history), leases (new, pay, modify, terminate, classify, book vs
  tax, post journal, tie out), tax depreciation (save, delete, report, book vs tax), asset/property tools
  (preview, property split, repair, market), state returns and `/api/banking/edit`. Route tests in
  `tests/test_web_screens.py` and `tests/test_web_flows.py` cover all listed actions with a controlled engine,
  including loan review/post success, lease commencement/payment/cost/postjournal/tieout, tax delete and
  market values.
- Permissions: `security.request_scope` wraps authenticated web API dispatch; `bank_review` write helpers,
  `inventory_posting.publish_document_links` and the main record-level domain helpers check `security.permit`.
  `bank_review.sync_simplefin` checks `reconcile` for an explicit access URL and `records` for the stored or
  environment URL. Loan approvers bind to the desktop session or web request user. The local SimpleFIN
  credential helpers still rely on callers; owner-mode local scripts remain treated as the local owner.
- Browser accounts: once users exist the local token stops working and sign-in is required; company list on
  the sign-in screen fixed, password cleared, workspace path resolved absolute. Tested in Python request paths;
  `boot.js` passed `node --check` and static tests, not a real Chromium/Pyodide click-through.
- Android: debug APK `0.4.0` (versionCode 4) rebuilt from the final tree with Temurin 17.0.21.1+2, Gradle 8.7 and
  Android SDK 34 (build 3m23s; 8,103,445 bytes; SHA-256
  `1c4c2428070c501faed9276909d1e8fcc2cfa6cb43c7e51983418c6cfe4b02e1`), then smoke-run on a fresh API 34 x86_64
  emulator: address, sign-in, home, menu, journal, Back passed. The rerun home screen was checked and shows no
  server absolute path (`3-home.png` replaced). Evidence: `evidence/android-0.4.0-2026-12-25.md`. Debug-signed
  only; toolchain deleted; emulator path only.
- Release tooling: `scripts/make_sbom.py` (31-component CycloneDX 1.6 `docs/release/sbom.cdx.json`),
  `scripts/feature_registry.py` and `docs/feature-registry.json` (22 features), `scripts/release_manifest.py`,
  `scripts/verify_release.py`, `.github/workflows/release.yml`, `docs/release/SIGNING.md`,
  `docs/release/RELEASE_CHECKLIST.md`, `docs/security/external-review-package.md`, `tests/test_release_metadata.py`.
  SBOM and registry checks pass; the release workflow has not been run; no signed artifact exists.
- Second same-workspace AI review (`freebuff-auditor`, not an outside human or firm): confirmed and fixed the
  desktop typed-URL SimpleFIN permission bypass, loan approver binding under request scope, web lease
  modification meaning/term extension, misleading credit-note/void message, unguarded `publish_document_links`,
  and stale/overstated registry claims; release workflow fast tests now include the follow-up tests. After the
  review, route tests were added in `tests/test_web_flows.py` for the remaining web actions and the Android
  debug build and emulator smoke were rerun on the final tree with the path-redaction check.
- Verified on the final tree (Linux VM, Python 3.12.3, PySide6 6.12.1 offscreen, synthetic fixtures and
  controlled engine doubles; native GnuCash not installed):
  - Full non-UI suite (`pytest -q tests --ignore=tests/ui`): **1848 passed, 87 skipped, 835 subtests passed** in
    440.98 s after adding `tests/test_web_flows.py` (4 route tests). Skips include native GnuCash tests and the
    live SimpleFIN acceptance test (no token).
  - Full Qt UI suite (all 53 files under `tests/ui`, three parallel shards): **364 passed, 3 skipped**
    (135 passed in 574.23 s; 131 passed in 439.21 s; 98 passed, 3 skipped in 292.77 s). The 3 skips are native
    GnuCash UI tests in `test_banking_page_native.py`.
  - Focused follow-up batch after the review fixes (`test_web_screens`, `test_lease_accounting`, `test_loan_review`,
    `test_domain_permissions`, `test_itemized_inventory`, `test_bank_review`, `test_role_enforcement`,
    `test_web_simplefin`, `test_simplefin_acceptance`): 189 passed, 1 skipped, 220 subtests passed in 108.41 s.
  - `scripts/feature_registry.py --check` and `scripts/make_sbom.py --check` pass; `node --check` passes for
    `browser/boot.js` and `browser/worker.js`; `scripts/build_pages.py .runtime/site-check` builds.
- Not verified or blocked: live SimpleFIN provider acceptance (set `AERA_SIMPLEFIN_ACCESS_URL` or
  `AERA_SIMPLEFIN_SETUP_TOKEN` and run the live test); Windows build with Tesseract + pypdfium2 and OCR on
  Windows; native GnuCash 5.17 posting round trip; signed Windows installer and release-signed Android APK (no
  certificate or release keystore); real Windows/Android devices; a real Chromium/Pyodide click-through of the
  new browser sign-in; an outside human or firm security review; stock return / automatic reversal for posted
  item-linked documents.

## 2026-12-25 release version bump (Freebuff, 1.0.0-pre8 / Android 0.5.0)

- Version labels for the release: `src/aera/__init__.py` `1.0.0-pre8`; Android `versionCode` 5, `versionName`
  `0.5.0`; `docs/feature-registry.json` updated; CycloneDX SBOM regenerated (`docs/release/sbom.cdx.json`).
- Docs and tests updated to match: `tests/ui/test_settings_page.py`, `tests/test_release_metadata.py`, `README.md`,
  `docs/WHAT_IS_LEFT.md`, `docs/security/external-review-package.md`, `docs/release/SIGNING.md`,
  `docs/release/SBOM.md`, `docs/android/README.md`.
- Verified after the bump: `scripts/make_sbom.py --check` and `scripts/feature_registry.py --check` pass;
  `pytest -q tests/test_release_metadata.py tests/ui/test_settings_page.py`: 30 passed.
- Full suites on the `1.0.0-pre7` tree just before the version-only bump: non-UI 1848 passed, 87 skipped,
  835 subtests passed; Qt UI 364 passed, 3 skipped. Only version labels, registry, SBOM and docs changed after
  those runs.
- The local Android `0.4.0` build and emulator evidence remains in `evidence/android-0.4.0-2026-12-25.md`.
  Android `0.5.0` and the Windows/web builds are started through GitHub Actions for this release.

## 2026-12-27 implementation manual, first slice

Source: `docs/reference/` (user-supplied manual, 53-row review sheet and standalone reference code).

- Fixed: pay runs refused the `mfj`/`mfs`/`hoh` filing statuses the screens ask for, and `married` employees
  were withheld on single state tables.
- Nevada 2026 wage base $43,700 (was the 2027 $45,400). Runs figured with the old base are not restated.
- Pay runs record prior wages and unemployment wages. Returns and Form 941 use them, so opening balances survive.
  Annual forms still refuse when pre-conversion wages change the tax.
- Mississippi training contribution accrues on pay runs. Delaware UC-8/UC-8A worksheet and confirmed zero reports.
- Massachusetts and New Mexico withholding; Indiana WH-4 lines 6 and 7 entered separately; W-2 prints up to two
  state rows; an unhandled state now raises instead of computing Arizona; Form 940 line 4 includes HSA.
- MA, NM, DE UC-8 and Indiana grouping follow the manual; the official publications were not re-read.
- Open: Delaware minimum UI rate (sheet says 0.3%, repo and secondary sources say 0.4%).
- Native GnuCash tests were not run in this session (no engine on Linux). Six licence/SBOM tests fail both with
  and without this change in this container.
- Second pass: state disability, paid leave and employee unemployment deductions (`state_programs.py`); Colorado
  FAMLI from secondary reports of SB 25-144; Hawaii TDI and New York DBL not figured. Federal deposit date and
  state program reports. Rates follow the manual and were not re-read on every agency site.
- Not started: linked stock returns, 1099-NEC new boxes and backup withholding, Form 941 line 1 service periods,
  DC withholding, earlier 2026 Georgia and Utah schedules, e-filing writers.
- Third pass (docs/WORK_PLAN.md): manual worked examples tested; aging as of a date leaves out later payments;
  401(k)/403(b)/SIMPLE limits; exempt and reimbursing unemployment status; optional state withholding and
  Medicare liability accounts; Georgia and Utah schedules for earlier 2026 pay dates; state wage detail report;
  Schedule B figures, 941 line 1 entry, more 1099-NEC boxes; customer stock returns. Full Linux run: 2239 passed,
  106 skipped, 7 failed (6 need the OCR package, 1 a test fixed afterwards and rerun alone). Native GnuCash
  tests did not run.
- Fourth pass: W-3 against the 941s, 1099-NEC box 2, New York and Hawaii disability. Full Linux run with the OCR
  package installed: 2270 passed, 85 skipped, none failed. Browser edition: 50 screens opened and reports run in
  Chromium. Status of every planned item is in docs/WORK_PLAN.md.
- Fifth pass: void a pay run; dated employer rates; Form 940 line 9; statement balance check; sales tax source
  figures; Delaware UC-8 lines checked against the 2026 form. Full Linux run: 2277 passed, 85 skipped, none failed.
- Sixth pass (2026-12-29): fixed hourly overtime splitting at 40 hours on pay periods longer than a week; fixed a
  New Mexico semimonthly table amount (10.18 to 18.10, also wrong in docs/reference); employer HSA in CA and PA;
  flat-rate bonus; NJ and RI employer charges; pay periods and worker counts; W-2 box 12 TT and box 14.
  Full Linux run: 2286 passed, 85 skipped, none failed. 2027 pay dates are still refused.
- Seventh pass (2026-12-29): opening payroll balances; backup withholding on bills; Delaware withholding frequency;
  local taxes; tips through pay, 941/944/W-2/W-3 (941, 944 and W-3 tip box positions checked by rendering); Texas
  TxUS wage file; vendor returns; returns on the web screens; part conversion of estimates and purchase orders;
  look-alike bank lines and deposit net of merchant fee; loan payoff quote; closing preview and lock; exchange gain
  or loss worksheet. Fixed: the Employer rates screen added earlier could not save. Full Linux run: 2304 passed,
  85 skipped, none failed. Native GnuCash tests did not run. 2027 pay dates are still refused.
- Eighth pass (2026-12-29): 2027 federal tables and limits; 2027 withholding for AZ, CA, CO, IL, IN, MN, NC, NY,
  SC; Form 945; social security tips on W-2c and W-3c; Delaware 2026 state holidays and paid leave wage file;
  optional second approval for loan payments; administrator reopen of a locked period; web deposit net of fee;
  receiving and billing order lines by quantity. Full Linux run: 2315 passed, 85 skipped, 1 failed (a test that
  expected 2027 to be refused; corrected and rerun alone, after which IN, NC and MN 2027 were added and covered by
  the 2027 and state withholding tests only). Native GnuCash tests did not run.
- Ninth pass (2026-12-29): 2027 withholding for IA, MA (draft Circular M), MO, NE, OR, RI; CT, DE, KS, PA, UT, WI on
  unchanged rules; other states only through the per-employee "Use 2026 state rules" choice; 2027 program rates.
  Full Linux run: 2318 passed, 85 skipped, none failed. Native GnuCash tests did not run.

## Bookkeeping reports pass (2026-12-30)
- Added reports (desktop, web, Android): AR and AP aging, open invoices, unpaid bills, customer statements,
  journal, profit and loss and balance sheet against the year before, cash-basis profit and loss.
- Cash basis counts invoices and bills when paid, in proportion per line. Invoices never posted to the ledger are
  left out and counted in the title.
- Mileage accepts two half-year rates ("0.725/0.76"). The 2026 midyear rate, the 2027 rate (0.765) and the 2027
  1099 threshold ($2,100) come from secondary reports; check them against the IRS notices.
- Added sales receipts, finance charges, a one-customer statement and section totals; released as 1.0.0-pre11.
- Audit pass 1 (see docs/AUDIT.md); released as 1.0.0-pre12.
- Pass 2: copy, memorized transactions, pay bills, write-off, item reports; released as 1.0.0-pre13.
- Pass 3: find, receive payments, company information, opening balances; released as 1.0.0-pre14.
- Pass 4: verified loan, depreciation, inventory and restore figures; terms, discounts, products, credit limits; 1.0.0-pre15.
- Pass 5: audited closed periods; nothing is saved for a date in one; 1.0.0-pre16.
- Pass 6: manager-only limits and company information; products on invoices; 1.0.0-pre17.
- Pass 7: bill discounts, packing slips, attachment deletion restricted; 1.0.0-pre18.
- Pass 8: audited bank reconciliation; added its report; 1.0.0-pre19.
- Pass 9: sent bad input to every web address (all refused, no crashes); plain messages; 1.0.0-pre20.
- Pass 10: permission check of every web address and screen; period close restricted; 1.0.0-pre21.
- Pass 11: reports tied out against each other; every export tried; 1.0.0-pre22.
- Pass 12: customer and vendor import from CSV and QuickBooks IIF; 1.0.0-pre23.
- Pass 14: price levels, sales reps, ship-to, logo, unpaid-invoice import, 1099/W-9, positive pay; requirements check; 1.0.0-pre24.
- Pass 15: bank review actions checked against the ledger; own-account category refused; 1.0.0-pre25.
- Pass 17: order conversion guards; bank feed message; 1.0.0-pre26.
- Pass 18: inventory flows checked; sales tax on estimates; 1.0.0-pre27.
- Pass 19: budget account names and comparison scope; 1.0.0-pre28.
- Pass 20: reversals carry the original entry's tags; 1.0.0-pre29.
- Pass 21: pay sales tax, make deposits, printed orders, inventory valuation, income budgets, scheduled
  backup on open; 1.0.0-pre30.
- Pass 22: post book depreciation and asset disposal to the ledger; 1.0.0-pre31.
- Pass 23: one-time postings can be redone after a void or delete; 1.0.0-pre32.
- Pass 24: bank lines released when their entry is voided or deleted; 1.0.0-pre33.
- Pass 25: year rollover defaults and the 2027 tax estimate crash; 1.0.0-pre34.
- Pass 26: Unmatch for bank lines; 1.0.0-pre35.
- Pass 27: report date periods; audited voiding/editing linked invoices, bills and payments (refused, tested). 1.0.0-pre36.
- Pass 28: sales reports vs credit notes and write-offs; 1.0.0-pre37.
- Pass 29: report export layout; positive pay formula guard; 1.0.0-pre38.
- Pass 30: payroll liability payments and pay run reversal; 1.0.0-pre39.
- Pass 31: loan payment void and re-entry verified; HTML export styling; 1.0.0-pre40.
- Pass 32: undo the latest bank reconciliation; 1.0.0-pre41.
- Pass 34: budget drafted from actuals, two budget entry bugs; 1.0.0-pre42.
- Pass 35: forecast history counts quiet months as zero; 1.0.0-pre43.
- Pass 36: vendor bill number with duplicate refusal; 1.0.0-pre44.
- Pass 37: vendor bill number on itemized bills; 1.0.0-pre45.
- Pass 38: vendor bill number printed and searchable; 1.0.0-pre46.
- Pass 39: checks post to the ledger when a bank account is given; 1.0.0-pre47.
- Pass 40: general ledger for all accounts; 1.0.0-pre48.
- Pass 41: memorized entries skip voided ones; 1.0.0-pre49.
- Pass 42: opening balances re-entry after void; no matching to voided entries; 1.0.0-pre50.
- Pass 43: account and contact list reports; 1.0.0-pre51.
- Pass 44: refund account fix; cancel a sales receipt; 1.0.0-pre52.
- Pass 45: Audit Trail report; 1.0.0-pre53.
- Pass 46: consistent amount entry; 1.0.0-pre54.
- Pass 47: lock actor and outdated messages; 1.0.0-pre55.
- Pass 48: 2027 pay runs used 2026 tables (fixed); reconciliation change window; 1.0.0-pre56.
- Pass 49: balance sheet earlier-years line; 1.0.0-pre57.
- Pass 50: 1099 totals (cards, refunds); 1.0.0-pre58.
- Pass 51: as-of-date aging; 1.0.0-pre59.
- Pass 52: check printing fixes; 1.0.0-pre60.
- Pass 53: bank file import formats; 1.0.0-pre61.
- Pass 55: decimal commas in column-picking import; 1.0.0-pre62.
- Pass 56: "$" in saved lists; 1.0.0-pre63.
- Pass 57: decimal commas refused everywhere typed or imported; 1.0.0-pre64.
- Pass 58: refunded money no longer offered for deposit; 1.0.0-pre65.
- Pass 59: search by amount; 1.0.0-pre66.
- Pass 60: scheduled backup rotation deleted other companies' backups; 1.0.0-pre67.
- Pass 62: stock return costing; 1.0.0-pre68.
- Passes 63-64: sales reports date credits by their own entry; trial balance at year rollover; 1.0.0-pre69.

## 2027-01-01 accounting, payroll and Taxora session (draft PR 88)
- Changes and findings: `docs/BASELINE_2027-01-01.md`. Sources searched: `docs/SOURCE_SEARCH_2027.md`.
- Linux suite, controlled ledger engine and synthetic companies, with pre61 merged in: 2,490 passed, 86 skipped (native engine not present).
  This includes the contract tests against Taxora's own import code.
- Native GnuCash, Ubuntu's 5.5 with a copy of Aera patched to accept it: 93 passed, then the new statement reconciliation
  test on its own. They include a credit on account used on a bill, paid out and cancelled.
- Windows with the pinned GnuCash 5.17, on commit `1964ff0d` (before pre61 was merged in): 2,566 passed, 6 skipped
  (`evidence/windows-native-gate.json`).
- Looked at on screen with synthetic data: desktop at 1366x800, web at 1366 and 820 pixels wide. No physical device.
- Pass 65: PR #88 merged, audited; 1.0.0-pre70.

## 2027-01-01 tags on single lines
- Job, project, class, department, location and fund can be set on one income or expense line of an entry, on the desktop
  register and the web. A line's value wins over the entry's. Job costs, funds, profit and loss by each, voids and
  memorized entries follow it.
- Linux suite, controlled ledger engine and synthetic companies: 2,508 passed, 86 skipped (native engine not present). The
  native engine was not run for this change; it writes no ledger entries of its own. Looked at on the desktop and at 820
  pixels wide on the web.

## 2027-01-01 pass 67: 1.0.0-pre71
- PR #103's per-line tags replace the by-account version from pass 66, which was never released.
- Percent columns; web register columns can be hidden. Fixed the random Taxora page test and the Windows native
  trial-balance expectation.

## 2027-01-01 pass 68: 1.0.0-pre72
- pre71 published. Web and Android reports got calculated rows and columns and saved templates.

## 2027-01-02 pass 69: 1.0.0-pre73
- pre72 published; Windows native gate passed. pre73 adds the free "Custom" field and its Profit and Loss report.

## 2027-01-02 pass 70: 1.0.0-pre74
- Financial package CSV and XLSX no longer let a name such as =HYPERLINK(...) run as a formula.

## 2027-01-01 kinds of tag of your own (PR #108, merged with the released Custom field on 2027-01-02)
- A company can add its own kinds of tag, such as Truck, on the desktop register and the web, beside job, project, class,
  department, location, fund and the single Custom field. Each has a profit and loss report. Renaming one or stopping
  its use leaves recorded tags as they were. Report formula columns still work with these reports.

## 2027-01-02 Claude Duet pass (branch duet/finish-aera, draft PR #115)
- Report designer (transaction detail with chosen columns, filters, sort, subtotals; saved as design:<name>).
- Mississippi UIWAGE.TXT (MDES ICESA, 02/2012) and Delaware unemployment .txt (DUI Magnetic Reporting
  Requirements: E and S records) upload files.
- Vermont 2027 withholding. Every other state gets a plain quarterly unemployment worksheet from the DOL wage base.
- One paycheck split between states: each state withholds on its own share; stub and W-2 show each state.
  Home-state credits and reciprocity are not figured.
- Backups while Aera is closed: a daily system job (Task Scheduler or crontab) runs each company's due backup.
- Web: register columns move and resize; Recent menu; Alt+D theme; forms opened once can be filled in offline and
  sent later (form copies keep no rows or values; a save sent twice is done once).
- Owners, partners and shareholders screen; the Taxora export sends owners and expenses tagged by vehicle.
- Release workflow test brought up to date. Audit of the new code: designer export column count, offline form
  copies holding data, and the windowed exe's backup output fixed.

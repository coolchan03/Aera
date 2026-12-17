# Progress

## 2026-12-17 checks, source records and inventory costs (M18.01, M18.02, M18.04, M19.01)

- M18.01/M18.02 (`checks.py`, `check_printing.py`): alignment test page, saved check layouts with revision history, vendor voucher checks with two bill stubs, print and reissue history, number gaps, and incremental positive-pay issue/void files kept with their SHA-256. Commit `1b51346`.
- M18.04 (`source_backup.py`): one encrypted company-plus-attachment bundle with role checks on both ends; restore verifies every attachment's transaction against the restored native ledger and rolls back on failure. Commit `b154174`.
- M19.01 (`cost_reconciliation.py`): job inventory relief posting at exact FIFO cost with once-only issue claims and job/cost-code tags; FIFO stock tied to ledger inventory accounts; tagged ledger rows feed the job-cost summary with materials tied to issued stock. Commit `36e3aaf`.
- Audit: reviewed all new code. Fixed during the work: voucher preparation read bill fields the wrong way, and a test helper fallback. Known limit kept as documented: a relief claim carries no ledger date, so relief posted after a reconciliation date shows as unexplained, and a claim saved before a ledger post that then fails is finished by retrying the same command.
- Full suite: 1,162 run, 21 skipped (native GnuCash tests need Windows with AERA_RUN_NATIVE=1 and AERA_GNUCASH_PYTHON).
- Outside blockers: real check stock and printer for alignment; the bank's positive-pay layout and upload; native GnuCash run for M18.04 and M19.01.

## 2026-12-17 (late night) Form 941 line 16 and Schedule B

- Added `prepare_form_941_tax_liability_2026`, which turns daily liabilities (by date wages were paid) into Form 941 line 16 or Schedule B (Form 941), using the IRS line 16 instructions (Rev. March 2026) and Schedule B instructions (Rev. June 2025).
- Covers the $50,000 lookback, the $100,000 next-day rule (measured before credits, per monthly or semiweekly deposit period), the whole-quarter Schedule B after a mid-quarter switch, the de minimis box including the prior-quarter case, and a total that must equal line 12. The gap between before-credit and reported liabilities must equal the line 11 credit.
- Evidence: tests/test_payroll_form_941_line16.py (7 pure tests, hand-worked figures in comments). Full suite: 1,121 run, 18 skipped (native GnuCash tests need Windows with AERA_RUN_NATIVE=1).
- Still open for M17.01: 1099-NEC corrections, Schedule R (aggregate filers only) and SSA/IRS e-file formats.

## 2026-12-17 (night) payroll forms, state withholding and printed payroll checks

- M17.01: Form 944-X, amended Form 940, Forms W-2/W-3, Forms W-2c/W-3c and
  Form 1099-NEC now follow dated IRS instructions retrieved 2026-12-17, with
  due dates moved to the next business day. Hand-worked fixtures include the
  944-X IRS examples (-24.80 and -5.80), W-3c columns for a missed $2,000 bonus
  (box 4 3,100.00 to 3,224.00) and 1099-NEC payees at the $2,000 threshold,
  due Monday 2027-02-01.
- M16.01: state income tax withholding from a sourced, dated table that
  refuses anything it does not cover; the amount and its source stay on the
  run (synthetic table: $72.12 biweekly; net $1,871.73 with federal).
- M16.02: printed payroll checks with two pay stubs and year-to-date totals
  as of each check's date ($1,020.00 check; $2,200.00 gross and $1,870.00 net
  for the year). Encrypted direct-deposit storage was already in place.

An audit of this work found 9 issues, all fixed with tests: a whole-dollar
net pay that could not print, malformed vouchers raising the wrong error, the
printer not checking that stub lines add up, reversed runs counted in year to
date, filing statuses that differ only by spaces, 1099-NEC state lines that
could be changed afterwards, the W-3c form count in the wrong box, no review
note for decreases on a W-2c, and Additional Medicare Tax corrections without
an administrative error.

Test layers: 1,090 pure and synthetic storage tests pass (1,105 run); the 15
native GnuCash tests are skipped here and are not counted as passing. Native
acceptance needs a Windows run with AERA_RUN_NATIVE=1 and AERA_GNUCASH_PYTHON
pointing at the GnuCash 5.17 bindings.

## 2026-12-17 (evening) accrual-to-cash reconciliation and planning review

- M10.03: accrual and cash reports for the same book, period, filters and
  grouping reconcile account by account. Hand-worked quarter (Dec 2025 to Feb
  2026): accrual profit -216.00, cash -66.00, gap -150.00, all in accrued
  supplies. Cash-basis prepaid entries now keep their asset legs so each
  period's trial balance balances.
- M12.05: benchmark review table and CSV with review id, report basis,
  generation and book hash, benchmark age, comparability and warnings
  (ages 120 and 806 days; variances 5.50 and -2.00).
- M12.06: goal dashboard (at risk, no forecast, on track, met) with reviewer
  sign-off kept durably against the exact dashboard digest.

An audit of this work found 10 issues (cent drift when a reversal is spread
over several layers, rounding before the reconciliation check, filters not
compared, a goal shown as met while its forecast misses, review status trusting
an unchecked dashboard and the latest review only, gaps in the CSV formula
guard, missing CSV columns, loose checks on stored reviews, and this note); all
are fixed with tests.

Test layers: pure and synthetic-storage suite 1071 passed, 15 skipped. The 15
skips are the native GnuCash tests, so no native integration test was run.

## 2026-12-17 (later) federal withholding, 941-X/944 fixtures, loans and assets

- M16.01: federal income tax withholding by the 2026 Pub. 15-T percentage method,
  kept with its source on the payroll run. Hand-worked: single biweekly $2,000
  taxable wages withholds $156.15.
- M17.01: Form 941-X (Rev. April 2026) and Form 944 (2026) tie to dated IRS
  fixtures. 944 with 12 x $5,000 wages: lines 4a $7,440, 4c $1,740, 5 $15,180.
  941-X: -$248 and -$58 corrections total -$306; overreported tax in the last
  90 days before the limitation date must use the claim process.
- M13 loans and M14 assets were coded with synthetic tests (daily and compound
  interest, lender statement ties, revised terms, ledger posting and reversal;
  component book depreciation, ledger tie-out, MACRS by jurisdiction) and then
  parked as non-core at the user's direction. Leases (M14.04) were not started.

An audit of the new code found 10 issues (a hidden balloon on revised daily-interest
loans, no way to reverse a posted loan payment, the 941-X 90-day claim rule,
sub-cent rounding, a withholding label that could overwrite a liability, asset
store errors escaping recovery, mid-month depreciation entries, a rate check that
counted reversed payments, a yearly tax report that failed on one asset, and this
note); all are fixed with tests.

Test layers: pure and synthetic-storage suite 1060 passed, 15 skipped. The 15
skips are the native GnuCash tests (no Windows EFS and no pinned GnuCash 5.17
here), so no native integration test was run; the affected gates stay open
until the native suite passes on Windows.

## 2026-12-17 payroll wage caps, IRS form fixtures and sales-tax filing review

Picked up `codex/aera-consolidation` at `a8dbf4d`. Two tests that failed only
off Windows were fixed (a Windows drive path in the draft-recovery test, and the
MCP tool wrapper now returns Aera's own validation messages while leaving other
library errors hidden).

- M17.02: `TaxableWageBaseRuleBook` and `reconcile_taxable_wage_bases` recompute
  capped, exclusion-adjusted wages per employee and jurisdiction from January 1.
  Only approved corrections dated inside the span replace their originals, draft
  corrections block, runs missing a jurisdiction are reported, and an exclusion
  with no breakdown is refused. The unemployment report must match the check
  for the same payroll sources. Hand-worked FUTA Q1: $7,500 x 0.6% = $45.00.
- M17.01: Form 941 and 940 drafts tie to dated IRS fixtures retrieved
  2026-12-17. 941 Q3 line 14 = $168.00; the IRS 940 example gives lines
  3/6/7/8 = $68,000/$47,000/$21,000/$126.00.
- M17.05: a second person must approve the exact filing package before a
  submission receipt is accepted; reviews persist (schema 3), dates must run in
  order, rejected packages can go back for review. Fixtures $11.55 and $12.38.

An audit of the new code found 10 issues (correction handling, missing
breakdowns, review dates, rejected packages, case-insensitive reviewer check,
receipt replay, error exposure, stale cap checks, this progress note); all are
fixed with tests. Pure and synthetic-storage suite: 1023 passed, 15 skipped.
The 15 skips are native GnuCash tests: this Linux environment has no Windows EFS
and no pinned GnuCash 5.17, so no native integration was run and the gates stay
open until the native suite passes on Windows.

## 2026-12-10 invoice-linked FIFO COGS and cash reporting

Invoice posting now optionally consumes only a dated durable inventory issue
whose source ID, item and quantity exactly match the saved invoice line. It
checks company identity and native account types, posts FIFO COGS with inventory
relief in the same balanced invoice transaction, and records a durable,
exclusive invoice/source claim tied to the validated request hash. Same-command
retry after reopening the inventory book returns the original ledger receipt;
another invoice cannot reuse the claimed issue. Independent checks: a 3-unit
FIFO issue across $3/$5 cost layers yields $11 COGS; a controlled CompanyService
invoice posts $4 COGS against a $4 issue; the cross-year $25 COGS/$40 partial
receipt fixture recognizes $10 COGS and -$10 inventory in January cash basis.
Focused related tests pass; full suite: 906 passed, 13 skipped. Native GnuCash
integration is disabled in this environment, so M10.03/M19.01 remain partial.
Implementation commit `c88ef2c`.

## 2026-12-10 cross-year cash and accrual statement fixture

Expanded the M10.03 cross-year partial settlement regression to verify both
report bases from the same exact native transactions. Independent expected
values: December accrual has $90 sales, $10 tax and $100 AR; January accrual
contains only the $1 processor fee with $39 cash / -$40 AR. January cash basis
contains $36 sales, $4 tax, $1 fee and $39 cash for the $40 receipt against the
$100 taxed invoice. Applying a noncash $5 credit leaves that cash report
unchanged. Focused test and full suite pass; full suite 903 passed, 13 skipped.
Implementation/evidence commit `782c0a3`.

## 2026-12-10 source-keyed FIFO issue costs

`InventoryBook.issue_costs_by_source()` now returns each issue's item, quantity,
movement ID and FIFO cost indexed by its immutable source ID. A durable inventory
book was reopened after two receipts (2 units at $3, 2 at $5) and a 3-unit issue;
the independently calculated FIFO cost was $11.00 under the exact invoice-line
source key. Inventory suite: 33 passed; complete suite: 903 passed, 13 skipped.
This is a COGS lineage prerequisite only: invoice matching, native COGS posting
and cash-basis recognition remain open under M10.03/M19.01. Implementation
commit `e7e751d`.

# Progress

## 2026-12-10 cash-basis credit application

Cash-basis reporting now permits noncash customer credit applications when
calculating cash recognized from actual posted receipts. A cross-year $100
invoice with $40 collected, $1 processor fee and a later $5 credit application
still independently yields January cash-basis sales of $36, tax liability $4,
fee expense $1 and net cash $39. The credit does not create a cash receipt, and
no refund or reversal behavior is inferred. Focused native-report/AR/AP checks:
66 passed; complete suite: 902 passed, 13 skipped. M10.03 remains open for
refund/reversal ledger recognition, inventory COGS and broader reconciliation.
Implementation commit `07c0d13`.

## 2026-12-10 prepaid/accrual native ledger acceptance

Prepaid asset and accrual liability schedules persist integrity-checked,
company-scoped revisions and source-linked release runs. `CompanyService` now
validates each schedule event, posts its exact journal through the approved
company boundary, then updates the schedule. Stable source-derived command IDs
recover an interruption after ledger commit without a duplicate post; in-memory
schedules and schedules bound to another company are rejected. The worker now
sets the uninstalled GnuCash module path from the configured build root. A real
GnuCash 5.17 integration posted December prepaid funding of $100 and a January
$25 release, plus December accrual of $250 and a January $100 settlement. Fresh
company and schedule-store reopen retained exact $75 prepaid asset and $150
accrual liability balances. Independent rational checks verified each of the
four balanced native entries; retry returned its original receipt and a
duplicate release run was rejected before another post. Complete Aera suite,
including native integration: **866 passed**. M09.04 accepted; implementation
and evidence commit `aa7346c`. Upstream CTest in the diagnostic build ran 81/84:
DBI and tax-module tests passed when rerun with the driver path, while the
remaining binding test exposes a Windows year-1 timezone conversion failure
and a test-runner path-separator issue. These upstream environment results are
not substituted for the passing Aera native workflow evidence.

## 2026-12-10 durable close controls and historical dimensions

Added company-keyed `SQLiteClosingControlStore` and `ClosingControlBook` for
recoverable close checklist history, source-linked JSON workpapers with SHA-256
content digests, period notes and immutable effective-dated transaction
dimensions. The book rejects stale concurrent writers and modified snapshots;
reopened dimensions reproduce the earlier and later assignments by accounting
date, while finalized checklist history and source links remain intact. Tests
independently compare the historical North/South assignments and preserve
workpaper/statement source links through restart. Full suite: **859 passed, 12
skipped**. M09.03 accepted (`3b261b8`).

## 2026-12-10 reversal previews and reconciliation impact

Added ledger-derived reversal preparation: a source transaction is located by
native identity, each exact rational split is inverted, and the resulting
journal is checked against the current chart and closed-through date. Reversal
command IDs are stable by company, source transaction and date. Reconciliation
books now report all completed or open statements that match the source, with
account, date, status and amount; the preview flags those statements for review
before posting. A synthetic service workflow independently verified the $125.25
source, opposite $125.25 reversal, $120.00 replacement and $135.25 reconciled
statement total. Reversal and replacement use the existing separate approved
posting boundary; they are not an atomic two-entry operation. Full test discovery
passes **856 tests, 12 skipped**. The real GnuCash native integration remains
unavailable and is not claimed. M09.02 is accepted based on synthetic service
workflow evidence (`5a70586`). The same commit fixes CLI staging fallback when
child processes have no user-profile variables and hardens EFS invalid-attribute
detection; the complete suite caught and verified the fallback repair.

## 2026-12-10 encrypted native worker staging

Native GnuCash worker staging now defaults under `%LOCALAPPDATA%\Aera\native`
on Windows. Each ephemeral stage directory is marked EFS-encrypted and checked
by creating a probe file and verifying its encrypted attribute. Existing company
payload and worker request are created encrypted before bytes are written; new
files in the stage inherit encryption. Unsupported platforms/filesystems stop
before the worker starts or company payload is staged. On this Windows NTFS host,
the inheritance probe confirmed the EFS bit and successful readback. Encrypted
company, attachment and backup paths were also revalidated. Focused combined
storage, attachment, backup, CLI and staging checks pass (61 tests); an initial
test invocation used the wrong import path for `test_storage`, then passed after
correcting discovery. No native ledger round-trip was performed because the
pinned GnuCash bindings remain unavailable. M04.01 is accepted with commits
`2b780f8`, `734c783` and `33ef670`; checklist acceptance is recorded separately.

## 2026-12-09 four workstreams and native baseline retry

Started four isolated Codex workstreams in this chat for core accounting,
banking/payroll/tax, management accounting, and UI/integrations/QA. Each agent
is auditing its scope and implementing the highest-priority unblocked task in
its nonoverlapping file ownership. Initial ranked P0/P1/P2 snapshots are in
`docs/agent-priorities/`; agents will refine their own list with audit findings,
blockers, acceptance criteria, and week estimates. Main agent retains integration,
native critical path and full regression responsibility.

Updated current repository, workflow and build instructions from the retired
P: location to the assigned D: checkout and D: scratch root. Remaining
P:-specific utility-script guards are assigned to their nonoverlapping owners
for migration or review. The packed-checkpoint helper now confines its
temporary files to the main Aera scratch folder; its eight focused tests pass.

Verified the dated MSYS2 bootstrap and all pinned source archive receipts. Kept
the pre-existing `upstream/gnucash` checkout untouched and extracted the exact
GnuCash 5.17 release into `upstream/gnucash-5.17-baseline`; the runner verifies
all 2,387 archive entries byte-for-byte. MSYS2 package provisioning and package
inventory completed, and the package/toolchain lock was recorded. The initial
CMake configure failed in upstream Guile prefix discovery. Replaced spaceful
project paths with a temporary `subst` drive alias and added five passing
environment-boundary checks, but the retry still fails at the same Guile
lookup. Direct UCRT Guile execution exits with Windows status `0xC0000409`;
the native build, upstream tests, installation, binding import and Aera native
round trip are not accepted. Investigation of the Guile runtime/ABI is the
current P0.

Main-checkout regression: **817 passed, 1 skipped**; the skipped check is the
real native GnuCash integration. CLI `--help` and starter-chart output work;
there is no interactive desktop preview. The machine-readable register still
has 109 open checks and 0 accepted.

Verification: focused build-environment checks pass (5); full unittest
discovery passes (817 tests, 1 native skip); full release/source archive
comparison passes (2,387 entries); Python AST parsing and `git diff --check`
pass. No native ledger or customer data was created.

## 2026-12-09 foundation status and multi-location sales tax scope

Resolved the engineering direction for this checkout: keep GnuCash as Aera's
single ledger engine and use the pinned SlowBooks project for feature/workflow
parity only. The separate SlowBooks candidate is not merged. Its source-available
license restricts inclusion in paid products according to the project review;
this is not a legal opinion, and Aera's whole-product distribution review,
including GnuCash and bundled components, remains open. Updated README and
SlowBooks reference documentation to remove the conflicting “foundation
unresolved” statement.

The pinned native-clean Python starts as Python 3.14.10, but `import gnucash`
fails with `ModuleNotFoundError`; native binding acceptance therefore remains
blocked. The saved native build diagnostic also records the Guile runtime
mismatch and binding-suite issues. Do not count controlled adapter tests or
the skipped native test as a real GnuCash company/post/save/reopen pass.

Added the user's multi-location sales-tax reporting requirement to TAX-001,
M17, and the master requirements: for a selected period, report total sales,
taxable sales and estimated tax by assigned sale location and jurisdiction,
including mobile/travel sales; drill to source transactions and flag missing
locations or unsupported tax rules.

Scope accounting: `FEATURE_ACCEPTANCE.json` contains 109 gate checks; 0 are
accepted and 109 remain open. This is the strict verified-acceptance count, not
a measure of how much source code exists. Approximate implementation estimates
for planning only: backend/core 25–35%, other functional code 25–35%, UI under
5–10%, and release/foundation/verification work 15–25%. The UI estimate reflects
that no production UI implementation was found in the integrated `src` tree;
design references are not a working UI. These estimates are not additive or a
test result; overall scope is roughly 25–30% implemented, with most acceptance
gates still open.

Verification for this documentation/status update: `FEATURE_ACCEPTANCE.json`
parses; all 109 statuses are `open`; `git diff --check` reports no whitespace
errors. No feature implementation or native integration test was performed.
## 2026-12-09 reviewed sales-tax remittance posting

`CompanyService.post_sales_tax_payment` now validates that the filing package is current, a submission receipt exists, and cumulative remittances do not exceed the package liability, then posts a balanced sales-tax-payable/bank journal after explicit approval. A deterministic command ID makes retries return the same company receipt; the tax filing record retains the associated command and native transaction IDs, including recovery after an interrupted tax-book receipt write. Sales-tax/company suites pass **65 tests**; full regression passes **817 tests with one native GnuCash acceptance test skipped**. This orchestration is covered by a test engine, not native GnuCash acceptance; the tax book is not yet durable, and complete return maps, durable recovery, reconciliation and e-filing remain open.

## 2026-12-09 renewable bank-feed worker leases

The SQLite bank-feed scheduler now renews a live worker claim every five minutes while a provider sync runs; renewal is fenced by worker token and refuses expired or replaced claims. This prevents normal long syncs from becoming claimable by a second worker during execution, while abandoned workers remain recoverable after lease expiry. Scheduler-focused tests pass **11 tests**; full regression passes **816 tests with one native GnuCash acceptance test skipped**. Persistent service supervision, provider-specific recovery, and end-to-end server operation remain open.

## 2026-12-09 inventory catalog sales-tax assignments

Inventory items now retain sourced, effective-dated tax-code assignments in the integrity-checked SQLite catalog, with active-date lookup and duplicate-source/date rejection. `SalesTaxBook.assign_item_tax_code` can validate and save the same assignment into an `InventoryBook`; taxed invoices can require the catalog entry to match before creating invoice or filing activity. Focused inventory, sales-tax and AR/AP suites pass **124 tests**; full regression passes **815 tests with one native GnuCash acceptance test skipped**. Invoice enforcement remains opt-in pending workflow adoption; tax-code/jurisdiction validation from authoritative setup, jurisdiction return maps, tax persistence, native ledger tie-out and e-filing remain open.

## 2026-12-09 durable AP approval reminder queue

Added an in-app reminder queue for submitted or pending approval requests for bills and POs. Due dates follow a configurable day interval; reminder cycles have deterministic IDs, recipient lists follow the configured approvers, and recording a presented reminder retains its actor/date/source and prevents early or conflicting repeats. Reminder state survives AR/AP SQLite reopen, and the `CompanyService` reminder endpoints enforce company-scoped payables permissions. Full regression passes **812 tests with one native GnuCash acceptance test skipped**. Automated scheduling and outbound notification delivery are not implemented; the queue is ready for later UI integration.

## 2026-12-09 company-scoped AP approval roles

Connected payables approval administration, submission, approval and rejection to company-scoped `UserPermissions` through `CompanyService`. Bookkeepers can submit/manage AP records; only accountants and admins can approve, with company scope checked against the selected company. Configured approvers are resolved through `PermissionBook`, approval-policy revisions retain the configuring user, and bill posting requires role permissions whose user matches the posting actor. Durable policy and approval history reopen correctly. Full regression passes **811 tests with one native GnuCash acceptance test skipped**. Reminder delivery and native ledger acceptance remain open.

## 2026-12-09 inventory receipt and bill ledger journals

Added approved inventory receipt posting through `CompanyService`: a deterministic command debits inventory and credits goods-received clearing, with its native receipt retained in the durable receipt coordinator. Receipt-linked bills must verify against completed receipt-to-bill allocations; their posting debits clearing and credits payables, avoiding a second inventory expense. Retry after a simulated company post but before coordinator receipt persistence returns the original ledger command without a duplicate post. Synthetic ledger-chain and focused receipt/AP/company suites pass; full regression passes **810 tests with one native GnuCash acceptance test skipped**. These workflow doubles verify command construction and coordination, not real GnuCash transaction persistence/reopen; native accounting acceptance, tax, variances, returns and wider inventory accounting remain open.

## 2026-12-09 receipt-linked vendor bills

Extended receipt coordination to create itemized vendor bills from one or more completed PO receipts. Durable receipt-to-bill reservations prevent the same shipment from appearing on multiple bills; bills contain only received quantities, use PO prices and dimensions, and retain receipt IDs and PO line numbers. A crash after the AR/AP bill save but before coordinator finalization resumes against the exact existing bill and does not create a duplicate. Focused receipt and AR/AP tests pass **63 tests**; full regression passes **809 tests with one native GnuCash acceptance test skipped**. This matching workflow does not yet create the inventory/GRNI/AP journal or establish native post/reopen accounting evidence.

## 2026-12-09 approved PO receipts into durable inventory

Added a separate `SQLitePurchaseReceiptStore` and `PurchaseReceiptService` that requires durable AR/AP and inventory books plus an approved, itemized PO. Receipt intents are hash-verified and reserve quantities transactionally before stock changes; partial receipts use the PO's agreed unit costs, preserve PO/job/lot/serial lineage, and cannot exceed ordered quantities. Replaying a completed receipt is idempotent. A simulated interruption after the inventory commit but before receipt finalization recovered on retry without duplicate stock. Focused receipt, inventory and AR/AP suites pass **92 tests**; full regression passes **807 tests with one native GnuCash acceptance test skipped**. The coordinator is a third SQLite store, not a cross-database atomic transaction; pending intents require retry, and matching received quantities to vendor bills, inventory asset/COGS ledger journals, tax treatment and native post/reopen evidence remain open.

## 2026-12-09 itemized purchase orders

Added source-linked purchase-order line items with ordered quantity and agreed unit cost. Approved PO-to-bill conversion now carries item lines and dimensions into the bill, assigns fresh line source IDs for the converted document, and retains each originating PO line source ID. Durable reopen and atomic invalid-line tests pass; all line totals reconcile to the PO amount. Full suite passes **802 tests with one native GnuCash acceptance test skipped**. Partial item receipts, received-quantity limits, inventory movements and receipt-to-ledger posting remain open.

## 2026-12-09 durable inventory snapshots

Added optional `SQLiteInventoryStore` persistence with content-hash verification and optimistic revision checks. Inventory catalogs, receipts and issues, lot/serial movement lineage, physical-count state, vendors, reorder policies, categories and price rules/quotes survive reopening; FIFO valuation and job-cost summaries rebuild from ordered movement history. Restart, catalog replay and stale-writer tests pass. Full suite passes **800 tests with one native GnuCash acceptance test skipped**. Inventory remains separate from AP and the company ledger; purchase-order receipt matching, accounting postings and native post/reopen acceptance remain open.

## 2026-12-09 vendor bill and purchase-order approvals

Added durable, sourced approval policies for bills and purchase orders, with configurable authorized reviewers and approval counts. Document submitters cannot approve or reject their own records; duplicate reviews are prevented, partial approvals remain pending, and rejected documents can be resubmitted without erasing prior history. `CompanyService` refuses to post an unapproved bill, and PO-to-bill conversion requires the PO approval. Full discovery passes **797 tests with one native GnuCash acceptance test skipped**. Approval reminders, role-based company permission integration, and release acceptance remain open.

## 2026-12-09 estimate and purchase-order conversion

Added one-time conversion of estimates to invoices and purchase orders to bills. Conversion lineage is retained and validated in durable AR/AP snapshots; conversion preserves counterparty, amount, inherited or supplied due date, and purchase-order job/cost dimensions. Source estimates and purchase orders remain nonposting. Full discovery passes **790 tests with one native GnuCash acceptance test skipped**. Line-item conversions, approvals, partial receipts and broader order lifecycle behavior remain open.

## 2026-12-09 recoverable AR/AP posting intents

Before posting an invoice, bill, customer payment or vendor payment, the durable AR/AP book now binds the business event to the exact company journal command and request hash. A simulated interruption after native company publication but before AR/AP receipt persistence was recovered by retrying the same command; a different command was rejected and did not increment the company generation. Full discovery passes **792 tests with one native GnuCash acceptance test skipped**. Company ledger and AR/AP remain separate databases, but the posting boundary now has durable retry/recovery evidence for this failure window.

## 2026-12-09 itemized vendor bills

Added source-linked vendor bill lines with quantity, unit cost and exact extended totals. Lines survive durable-book restart and the posting builder requires an exact item-to-expense account mapping, groups line costs by account, and credits payables for the total. Company workflow tests route those splits through common approval and ledger validation. Full discovery passes **794 tests with one native GnuCash acceptance test skipped**. Purchase receipts, inventory updates, purchase-tax treatment and bill approvals remain open.

## 2026-12-09 durable AR/AP book snapshots

Added optional `SQLiteArApStore` persistence for AR/AP documents, itemized tax invoices, settlement and fee history, customer-payment allocation receipts, review notes, reversals, and source reservations. Canonical snapshots carry a content hash, are semantically checked on reopen, and use a revision compare-and-swap so stale writers cannot overwrite newer balances. Store-backed transactional APIs save document creation, single/customer payments, credit applications, reversals, taxed invoices, and review notes; stale commits roll the attempted in-memory change back and require reopening. Focused AR/AP/payment-link tests pass **48 tests**; full discovery passes **778 tests with one native GnuCash acceptance test skipped**. This is optional AR/AP state persistence, not the authoritative company ledger; invoice journal commands still need native post/save/reopen acceptance.

## 2026-12-09 AR/AP common-ledger posting integration

Added `CompanyService.post_invoice` for balanced receivable/revenue/tax-liability journals and `post_customer_payment` for net bank cash, receivable reduction, and processor fees. Both route through standard approval, permission, validation, generation, native posting, and company receipt handling. The durable AR/AP book retains the matching command and native transaction receipt, and the receipt record survives reopening; same-command invoice retry returns the original receipt. Reversed settlement balances now also reopen correctly. Full discovery passes **784 tests with one native GnuCash acceptance test skipped**. This remains two coordinated stores, not crash-atomic across the company and AR/AP databases; native GnuCash execution remains gated by the documented environment failure.

Extended the same posting route to vendor bills: a saved bill now produces an expense debit/payables credit and the native company receipt is retained in durable AR/AP lineage. Vendor payments debit payables, credit cash for the settlement plus paid processor fees, and debit fee expense; their receipts also survive restart. Bill-line expense allocation remains open. Full discovery passes **788 tests with one native GnuCash acceptance test skipped**.

## 2026-12-09 taxed-invoice journal preparation

Added `ArApBook.posting_command` to build an exactly balanced receivable, item-revenue, and sales-tax-liability journal from a saved sourced invoice. It requires exact item-to-revenue account mappings, distinct accounts, canonical posting dates, and a tax-payable account when tax is due; the command passes the shared posting validator. AR/AP tests pass **37 tests** and full discovery passes **773 tests with one native GnuCash acceptance test skipped**. This prepares a validated command; committing it to the native ledger and proving save/reopen remain open.

## 2026-12-09 item-taxed AR invoices

Added `ArApBook.add_taxed_invoice` to create invoices from item lines using the effective item-to-tax-code assignment, sourced rate, and optional customer exemption certificate. Invoice subtotal, per-line tax, and gross due are retained on the document, and corresponding tax activities are recorded as an atomic batch; failures roll back both the invoice and any partial tax rows. AR/AP and sales-tax suites pass **68 tests**; full regression passes **771 tests with one native GnuCash acceptance test skipped**. This does not yet post the invoice and tax liability to the native ledger or connect tax-code assignment to the inventory catalog.

## 2026-12-09 item-level sales-tax code assignments

Added effective-dated item-to-tax-code assignments with unique source evidence. Item calculations now resolve the assignment active on the transaction date, then compose with the sourced rate and optional customer exemption certificate; assignment lineage survives the activity and filing-package paths. Assignment now feeds the item-taxed AR invoice workflow; inventory catalog integration and M17 remain open.

## 2026-12-09 sourced sales-tax codes and customer exemptions

Added versioned, effective-dated sales/use tax codes with required source evidence and taxability treatment, plus customer exemption certificates scoped to jurisdiction, tax codes, and validity dates. `calculate_with_code` resolves the active code and certificate; activity recording rejects mismatched customer/certificate/rule evidence. Code and certificate IDs and sources flow into summaries and filing packages, and code-based calculations require a sourced rate rule. Tax-code assignment to the inventory catalog, jurisdiction-specific return maps, persistence, ledger tie-out, and e-filing remain open; M17 is not accepted.

## 2026-12-09 evidence-backed payroll filing and withholding reports

`PayrollFilingBook` now requires a matching sourced statutory coverage record effective throughout the full filing period before marking a return prepared. Added a state/local withholding workpaper that reconciles reported jurisdiction amounts to payroll withholding totals, validates period-wide effective-rule provenance and payroll source references, and hashes its export. It reports withholding already computed by payroll and does not apply generic flat rates to state tax. The payroll suite passes **60 tests**; full regression passes **763 tests with one native GnuCash acceptance test skipped**. Official state return line calculations, filings/remittances and broader jurisdiction coverage remain open.

## 2026-12-09 fail-closed statutory filing coverage

Closed a fail-open path in `PayrollFilingBook`: a filing can be marked prepared only when a `StatutoryCoverageBook` contains the matching sourced form, jurisdiction, and version on both the first and last day of the return period. A coverage revision effective inside the filing window now requires separate handling; caller-supplied rule labels alone cannot imply support. Unavailable filings still require an explicit reason. Payroll tests pass **57 tests**; full discovery passes **760 tests with one native GnuCash acceptance test skipped**. Form-level statutory coverage remains incomplete and M17 stays open.

## 2026-12-09 declared searchable-PDF import dependency

Declared `pypdf>=5.7` as a runtime dependency because the PDF inbox already uses `PdfReader` and `extract_text` but clean installations previously had no guarantee that the parser was available. Project metadata parses and includes the dependency; the focused PDF page-retention fixture passes, and full discovery passes **756 tests with one native GnuCash acceptance check skipped**. Scanned-page OCR, PDF robustness limits and full M06 acceptance remain open.

## 2026-12-09 nearby-date transaction conflict review

Import matching now surfaces equal-amount ledger entries posted within three calendar days as possible date-shift conflicts, while preserving same-day exact-match behavior. A nearby candidate is always `manual_review` and requires an explicit candidate selection, even when it is the only candidate. Matching tests pass **18 tests**, import tests pass **58 tests**, and full discovery passes **756 tests with one native GnuCash acceptance check skipped**. Payee-aware and broader duplicate/conflict evidence remains open; M06 is not accepted.

## 2026-12-09 content-based import recognition evidence

Format recognition now inspects PDF/XLSX/OFX/QBO/QFX/QIF/IIF signatures and delimited text rather than trusting supported filename extensions alone. It returns a confidence score, reason and explicit manual-review flag; `import_content` retains that evidence on the batch, detects clipboard tabular input, and routes detected CSV delimiters (including semicolon) to the matching parser. The import suite passes **57 tests** and full discovery passes **752 tests with one native GnuCash acceptance check skipped**. Recognition remains heuristic and every batch remains review-only; full source-format acceptance and M06 remain open.

## 2026-12-09 source-linked statement completeness

Statement checks can now reference an imported statement source, account ID and inclusive period. Only activity rows in that period are summed; the check retains source/row hashes and exact balances in the optional SQLite import store, rejects changed results under the same check identity, and revalidates the arithmetic and period on restart. The import suite passes **51 tests** and full discovery passes **746 tests with one native GnuCash acceptance check skipped**. This advances M06.03 partially; statement-document extraction, full native reconciliation and M06 acceptance remain open.

## 2026-12-09 cross-instance import duplicate and conflict checks

`SQLiteImportBatchStore` now classifies a stale inbox's attempted write inside a SQLite `BEGIN IMMEDIATE` transaction. Separate open inboxes importing the same source resolve to one review batch plus a duplicate result; changed content under the same source identity resolves to conflict, with neither duplicate nor conflict persisted as a second review batch. Focused import tests pass **50 tests** and full discovery passes **745 tests with one native GnuCash acceptance check skipped**. This is shared-store transaction protection, not the authenticated server and multiuser acceptance gate.

## 2026-12-09 durable import reversal recovery

The optional import store now retains reversal identity, actor, date, accepted row hashes, and each native reversal receipt. If a multirow reversal stops after some postings, a restarted inbox restores the completed receipts, blocks a competing reversal, and resumes with the same stable journal command IDs; load checks that reversal rows were accepted and originally posted. The import suite passes **49 tests** and full discovery passes **744 tests with one native GnuCash acceptance check skipped**. This improves M06.04 recovery evidence but does not establish the full import gate or native-engine acceptance.

## 2026-12-09 durable import posting receipts

The optional import store now records each accepted row's source-stable `PostingCommand` and native `Receipt` after the owning company service commits it. Restart verifies the stored hashes, row reference, deterministic command ID and receipt identity, restores posting history, and permits an idempotent retry through the service without duplicating the ledger entry. The import suite passes **49 tests** and full discovery passes **744 tests with one native GnuCash acceptance check skipped**. Reversal receipts and multi-process import coordination remain open; M06 is not accepted.

## 2026-12-09 durable import match selections

The optional import SQLite store now persists reviewed ledger-match selections and their candidate list, reviewer, source and row provenance. Restart validates each review against its stored hash and imported row, and a unique selected-ID constraint plus inbox checks prevent one existing ledger entry from being assigned twice. Focused import/matching suites pass **60 tests** and full discovery passes **743 tests with one native GnuCash acceptance check skipped**. Provider-specific matching rules and full account-wide conflict workflows still require additional evidence; M06 remains open.

## 2026-12-09 durable import batches and row decisions

Added optional SQLite persistence for imported rows and accept/reject decisions across the supported inbox formats. Reload verifies canonical batch and row hashes, decision hashes and row references; repeated source imports remain detectable as duplicates, and QBO/clipboard source labels survive restart. The focused import suite passes **47 tests** and full discovery passes **742 tests with one native GnuCash acceptance check skipped**. Match selections, batch reversals/posting receipts and multi-process import coordination are not yet durable; M06 remains open.

## 2026-12-09 durable import match review

The import inbox now exposes saved column mappings after restart and records human ledger-match decisions against source and row hashes. Ambiguous candidates require an explicit selection, a ledger transaction cannot be selected by two reviewed import rows, and retries under the same review ID must reproduce the original decision. Focused import tests pass **45 tests**; full discovery passes **740 tests with one native GnuCash acceptance check skipped**; compile and whitespace checks pass. Candidate-selection history itself is still in-memory; durable review decisions and batches remain open under M06.

## 2026-12-09 time-entry-linked overhead drivers

`OverheadAllocationBook` can now derive labor-hour driver observations directly from approved `TimeEntryBook` records for a selected period. It refuses to allocate from any pending time entry, preserves reviewer and source lineage, groups hours by job, and makes repeated capture idempotent while rejecting changed source records. Planning tests pass **13 tests** and full discovery passes **738 tests with one native GnuCash acceptance check skipped**. Inventory, revenue, customer and project-usage driver capture still needs equivalent live-source adapters; posting allocations still requires approval through the common company service.

## 2026-12-09 import-to-ledger match candidates

Connected the import inbox to deterministic date-and-amount matching. Mapped rows now expose zero, one, or multiple candidate ledger IDs with `no_match`, `exact`, or `manual_review` status and confidence; the helper never selects or approves a candidate. Import and matching suites pass **55 tests combined**, and full discovery passes **736 tests with one native GnuCash acceptance check skipped**. This advances **M06.03** partially; statement completeness is checked separately, while persistent candidate selection/review, richer matching evidence and full source-level conflict handling remain open.

## 2026-12-09 imported statement completeness check

Added a review-only check that compares exact imported `amount` rows against user-supplied beginning and ending statement balances. It reports tied versus discrepant activity, the exact difference, source and row hashes, and requires a saved column mapping when the import uses another amount heading; it never auto-approves or posts rows. Focused import verification passes **42 tests** and full discovery passes **735 tests with one native GnuCash acceptance check skipped**. This advances **M06.03** partially; automatic transaction matching, duplicate/conflicting candidate workflow, and imported statement source capture remain open.

## 2026-12-09 durable import templates

Added optional `SQLiteImportMappingStore` persistence for validated import-column templates. A restarted `ImportInbox` can reuse mappings with the existing row-number, source-hash and review-only provenance intact; changed or duplicate templates do not overwrite existing names. Focused import verification passes **41 tests**, full discovery passes **734 tests with one native GnuCash acceptance check skipped**, and compile/whitespace checks pass. This advances **M06.02** only; automatic recognition confidence, statement-completeness checks, match conflict review, and durable import batches/decisions remain open.

## 2026-12-09 durable processor payment links

Added optional `SQLitePaymentLinkStore` persistence for provider checkout links, verified webhook receipts, settlement totals and native posting receipts. Restart replays verified payment events against AR source identities, so an existing settlement is validated rather than duplicated; raw Aera tokens are never stored, and persisted checkout URLs that expose the raw token are rejected. The payment-link suite passes **6 tests**; full discovery passes **733 tests with one native GnuCash acceptance check skipped**. Real Stripe/PayPal/Square SDK and signature verification, durable AR/native ledger publication in the owning company service, and cross-store crash atomicity remain open; **M08.05** is still unaccepted.

## 2026-12-09 durable bank-feed batches

Added optional `SQLiteBankFeedSyncStore` persistence for immutable provider sync batches. A restarted `BankFeedBook` reloads verified transactions and continues to expose them in the review queue; repeating the same provider/account/sync ID and content is idempotent, while changed content under that ID is rejected. Stored payload hashes are checked at load, and bank credentials or consent values are never written by this store. The focused bank-feed suite passes **36 tests** and full discovery passes **725 tests with one native GnuCash acceptance check skipped**. This advances **M07.02** but does not complete it: active consent remains an external service responsibility, classifications and reconciliation/discrepancy histories are not durable here, and server worker claiming/recovery still need acceptance.

The same store now retains immutable review decisions and subsequent native posting receipt states as ordered, hash-checked events. Restart restores reviewer/vendor/category/account assignments and prevents a reviewed row from returning to the unclassified queue; posting command, receipt, generation, payload hash and native transaction ID remain available for audit. The store rejects changed content under a previously used review ID, including writes from another book instance. Focused bank-feed verification passes **38 tests** and full discovery passes **727 tests with one native GnuCash acceptance check skipped**. Reconciliation statements and later-source discrepancies still have in-memory histories and are the next durability gap.

Reconciliation statements and source-change comparisons now persist through the same optional SQLite store. Reopening restores tied balances, statement source identities, comparison outcomes and their idempotency results; restored statements are recalculated against their saved sync and mismatches fail closed. Focused bank-feed verification passes **40 tests** and full discovery passes **729 tests with one native GnuCash acceptance check skipped**. This improves **M07.03/M07.04** durability but does not close bank-feed acceptance: server workers/claiming, end-to-end provider recovery, permanent report exports and full native ledger tie-out remain open.

## 2026-12-09 atomic bank-feed worker claims

The durable scheduler now atomically claims each due schedule in SQLite before resolving credentials or contacting a provider. Concurrent scheduler instances cannot start the same due run; abandoned claims become available after the 15-minute lease, and a completed run releases its claim in the same transaction that updates schedule state and history. Ten focused scheduler tests pass; full discovery passes **731 tests with one native GnuCash acceptance check skipped**. This is partial server-job recovery/coordination, not a supervised worker service: leases are not renewed during long provider calls, process health/restart orchestration is absent, and provider-to-ledger acceptance remains open.

## 2026-12-09 native GnuCash diagnostic build

GnuCash 5.17 configuration generated successfully. In a scratch build, the native engine, XML/SQL backends, and Python binding DLLs compiled and linked after quoting the generated spaced linker path, downgrading two GCC 16 warning classes for this diagnostic build, and correcting generated Guile path handling. Full build remains blocked because MSYS Guile could not load the UCRT-built `libgnucash-guile.dll`. The upstream Python binding suite ran 87 tests with 85 passing; a new-file session failed to discover its XML backend and a year-one timezone conversion failed on Windows. The suite required scratch `.pyd` aliases and a Windows-correct `PYTHONPATH`; this is diagnostic evidence only, not the unchanged build or Aera native posting acceptance. See `evidence/gnucash/native-build-diagnostic-20261209.json`.

## 2026-12-09 durable bank-feed schedule ledger

Added an optional SQLite store for bank-sync schedules and run history. Schedules, next-run cadence, bounded retry state, cancellation, and outcomes survive scheduler reconstruction; only a consent fingerprint is persisted, and missing/revoked consent prevents credential resolution. Eight focused scheduler tests pass; full discovery verification passes **724 tests with one native GnuCash acceptance check skipped**. This does not persist synced feed rows or provider cursors and does not provide a supervised or multi-process worker/claim lock, so server bank-feed acceptance remains open (**BANK-002**).

## 2026-12-09 sourced sales-tax calendar closures

Sales-tax filing calendars can now record explicit, jurisdiction-specific closure dates with unique source evidence. When the configured calendar enables rollover, due dates advance over weekends and those sourced closure dates; filing packages and filing/amendment records retain the closure-source IDs used in the calculation. New closure evidence cannot retroactively rewrite a filing deadline already recorded for that jurisdiction. The calendar still requires jurisdiction-specific authoritative data and does not infer holidays. Focused sales-tax verification passes **27 tests**; full discovery verification passes **720 tests with one native GnuCash acceptance check skipped**. Official return schedules, tax-code/exemption coverage, ledger tie-out and e-file remain open (**TAX-001**).

## 2026-12-09 posted and reconciled bank-feed discrepancy links

Bank-feed comparison history now links changed/deleted rows to any already-posted transaction and identifies tied statements that relied on the superseded sync, including statements without an external source ID. This makes corrections after posting or reconciliation visible without changing the existing comparison response or mutating the ledger automatically. Focused bank-feed verification passes **35 tests**; full discovery verification passes **718 tests with one native GnuCash acceptance check skipped**. Discrepancy resolution, approved ledger reversals/replacements, and durable feed/reconciliation storage remain open (**BANK-003/BANK-004**).

## 2026-12-09 local MCP agent boundary

Added a local Aera MCP server using the official Python SDK (`mcp>=2,<3`). It binds to one configured company and `UserPermissions` identity, exposes company overview and fresh source-backed report reads, and can validate balanced journal proposals against the current native view and period lock. The only proposal result is a source-hash/generation-stamped `requires_human_approval` object; the server exposes no posting, filing, or payment tool. Three focused in-memory MCP tests pass; full suite passes **690 tests with one native GnuCash acceptance check skipped**. This is a partial **INT-006** tool boundary: Ollama model invocation, OpenClaw/Atlas host configuration, authenticated persistent user loading, remote-server authorization, and production GnuCash/report-provider wiring remain open. The official SDK's stable 2.0 release supports the 2026-07-28 MCP protocol and earlier client revisions: [SDK release](https://github.com/modelcontextprotocol/python-sdk/releases).

## 2026-12-09 nonprofit gifts and fund workpapers

Added restricted/unrestricted fund records, cash and in-kind gift entries, dated donor acknowledgments, fund-purpose and as-of cash-balance controls on expenses, donor year-end statements, and functional expense summaries by fund and function. Gift, expense, fund, and acknowledgment identities retain source evidence; future gifts cannot authorize earlier spending. Added pledges that remain separate from gifts and available fund cash until source-backed partial or full receipts are recorded, with retry protection and outstanding-balance checks. Grant awards track source-backed periods and balances, and grant-coded expenses must match the fund/period and remain within the award. In-kind gifts can be partially used with remaining donated value tracked separately from fund cash and the used value included in functional-expense reports. Nine focused tests pass; full suite passes **687 tests with one native GnuCash acceptance check skipped**. This is a partial **JOB-005** backend workpaper, not a complete nonprofit ledger workflow: grant reporting and compliance, in-kind valuation and ledger accounting, donor-tax receipt rules, functional-expense ledger mapping, and durable posting remain open.

## 2026-12-09 reviewed job time-entry workpaper

Added a review-gated time-entry book for employee/subcontractor job hours, billable status, cost code, and source ID. Job-period summaries separate approved and pending hours, expose pending source evidence, and calculate a loaded labor-cost estimate only from approved time; approval records reviewer and date and is idempotent for the same approval. Two focused tests pass; full suite passes **678 tests with one native GnuCash acceptance check skipped**. This is a **JOB-003/PAY-006** backend workpaper slice, not a payroll or ledger actual: employee onboarding, time-clock/mobile evidence, overtime rules, payroll synchronization, and approved posting remain open.

## 2026-12-09 job estimate versus actual cost workpaper

Added a source-backed job summary that compares estimated revenue and costs with project-tagged ledger actuals for an explicit period and accounting basis. It reports revenue/cost variances, actual profit, cost totals by contractor cost code (including uncoded costs), and unique source IDs; duplicate sources and mixed-basis inputs fail closed. Added reviewed cost-code budgets with per-code actual and projected variances, plus purchase commitments by job/cost code with dated partial bill matching, overbilling protection, idempotent bill-source retries, and period-end projected costs that avoid counting billed amounts twice. A/P purchase orders retain job/cost-code assignments through snapshots and batch entry, and the job-costing book creates commitments from sourced purchase orders; matched vendor bills reduce those commitments only when vendor, job, cost code, amount, and source evidence validate. Focused A/P and job-cost suites pass **46 tests**; full suite passes **676 tests with one native GnuCash acceptance check skipped**. These are backend workpaper slices of **JOB-001/JOB-002**, not full workflow acceptance: estimate revisions, change orders, progress billing, retainage, WIP, time entry, approved ledger integration, and durable job records remain open.

## 2026-12-09 reviewed operational overhead drivers

Overhead allocation weights can now be derived from reviewed, dated source observations for labor hours, units, revenue, or project usage instead of requiring all driver totals to be typed directly. The version retains individual evidence source IDs, aggregates only observations inside the requested period, and restricts the allocation run to that evidence period; source references also flow into the deterministic journal memo. Focused planning verification passes **11 tests**; full suite verification is pending. Automatic capture from time tracking, inventory, sales, and job-cost systems remains open.

## 2026-12-09 sourced unemployment period report

Added a source-hashed unemployment-contribution workpaper by jurisdiction and period. It requires an effective `unemployment` rule with source evidence, calculates contribution from explicitly supplied taxable wage bases, and verifies each amount agrees with both payroll-calculated and recorded liabilities. It rejects unsupported rules and incomplete payroll coverage. This is filing assistance, not state-specific wage-cap/exemption or experience-rate determination, official return preparation, e-filing, or payment. Focused payroll verification passes **53 tests**; full suite verification is pending.

## 2026-12-09 2026 Form 940 FUTA draft workpaper

Added a source-hashed 2026 Form 940 workpaper that totals employee payments/exemptions, calculates each employee's amount above the $7,000 annual FUTA wage base, taxable FUTA wages, 0.6% baseline tax, balance due and overpayment, and reconciles Part 5 quarterly liabilities when line 12 exceeds $500. State-credit adjustments and Schedule A reductions require separate cited source IDs and explicit reviewed amounts; the draft does not claim state coverage or complete filing. Sources: [IRS Instructions for Form 940 (2026)](https://www.irs.gov/instructions/i940), including 2026 wage-base/rate and California credit-reduction notices. Focused payroll verification passes **51 tests**; full suite verification is pending.

## 2026-12-09 2026 Form 941 Part 1 draft workpaper

Added a source-hashed Form 941 Part 1 draft builder for exact 2026 calendar quarters. It requires reconciled approved payroll summaries, separate federal withholding, independently sourced Social Security/Medicare taxable wage bases, and explicit deposit totals; it calculates the form's 5a–5d taxes, totals/adjustments, credit, balance due and overpayment using the March 2026 form rates. Regression tests cover the arithmetic, period boundaries, source requirements and incomplete-reconciliation rejection. It deliberately returns `complete_form=false`: deposit schedule/Schedule B, EIN/entity details, other employer answers and signed attestation remain outstanding. Sources: [IRS 2026 Form 941](https://www.irs.gov/pub/irs-pdf/f941.pdf) and [Instructions for Form 941 (03/2026)](https://www.irs.gov/instructions/i941). Focused payroll verification passes **49 tests**; full suite verification is pending.

## 2026-12-09 2026 Form 944 annual tax workpaper

Added `prepare_form_944_2026` as a source-hashed annual calculation draft. It requires complete reconciled 2026 payroll, a positive confirmation of IRS written assignment to file Form 944, separately sourced taxable wage bases, sourced adjustments/credit/deposits, and exact monthly liability reconciliation for non-semiweekly filers with line 9 at or above $2,500. It computes 2026 Social Security, Medicare, Additional Medicare, withholding, adjustments, credit, line 9, balance/overpayment, and monthly totals. It deliberately remains `complete_form=false`; identity/EIN, required return questions and signature, W-2/W-3 reconciliation, payment and filing receipts, and semiweekly Form 945-A detail require additional workflows. Sources: [IRS 2026 Form 944](https://www.irs.gov/pub/irs-prior/f944--2026.pdf), [IRS Instructions for Form 944 (2026)](https://www.irs.gov/instructions/i944). Payroll verification passes **57 tests**; full regression passes **758 tests, with one native GnuCash acceptance test skipped**. The statutory-forms milestone remains open.

## 2026-12-09 cross-invoice customer payment allocation

Added an atomic customer-receipt workflow that allocates one exact payment across multiple invoices for the same customer and distributes a processor fee proportionally to invoice amounts, assigning residual cents deterministically by fractional remainder and invoice ID. The parent payment ID and per-invoice source IDs support exact retries; changed reuse, mixed customers, over-balance allocations and incomplete totals are rejected without partial settlement. Focused AR/AP verification passes **31 tests**; full discovery verification is pending.

## 2026-12-09 scheduled consent-scoped bank sync runner

Added a due-run scheduler for SimpleFIN/Plaid-style feed adapters. Schedules require active account consent, an external credential reference and a bounded interval; run-time credentials are resolved only when due, never retained in schedule or run history, and consent revocation disables future syncs. Successful runs use the existing idempotent bank-sync path; failures are redacted and remain retryable. Focused scheduler/bank tests pass **36 tests**. The host server/OS still must invoke `run_due`; durable distributed scheduling/locking, production secret-store integration and native provider adapters remain open. Full suite verification is pending.

## 2026-12-09 reviewed sales-tax filing packages

Sales-tax periods can now produce deterministic JSON filing packages with activity-level amounts and source/rule lineage plus a SHA-256 digest. The book accepts explicit user-approved external submission and payment receipts only against the current package, prevents duplicate receipt identity, requires submission before payment, and caps cumulative payments at the calculated package liability. Focused sales-tax verification passes **21 tests**; this remains a source-backed schedule/export and receipt register, not jurisdiction-complete official return calculation or e-filing. The full suite is being rerun before commit.

## 2026-12-09 provider-neutral invoice payment-link boundary

Added token-scoped USD invoice checkout links for injected Stripe, PayPal, or Square adapters, with HTTPS checkout validation, SHA-256 token storage, adapter-verified webhook events, event identity replay protection, expiry and amount limits, and idempotent AR settlement receipts. Verified callbacks now build deterministic balanced clearing/fee/AR journal commands and require an exactly matching native `Receipt` before their posting state is marked complete. Focused verification passes **4 tests**; full discovery passes **647 tests with one native GnuCash acceptance check skipped**. The native publication call remains in the caller's `CompanyService` workflow; provider SDK setup, real provider signature implementations, durable/server-side link storage, and payment event/journal atomic persistence remain open.

## 2026-12-09 posted-import ledger reversals

Posted import batches can now reverse every accepted row through balanced opposite-signed journal commands, each validated and published through the company posting service with native receipts. A batch is only marked reversed after all row reversals succeed; partial reversal receipts survive failures, the same reversal ID resumes idempotently, and a different reversal cannot overlap an in-progress one. Focused import verification passes **40 tests**; full discovery verification passes **641 tests with one native GnuCash acceptance check skipped**. Persistent reversal state and recovery after process restart remain open.

## 2026-12-09 reviewed import posting

Fully reviewed import batches can now build source-stable journal commands per accepted row, prevalidate every command, and publish each through the ordinary company posting service with current generation and normal authorization. Successful rows retain native receipts; if a later row fails, retry reuses the same command identities and prior receipts so earlier postings are not duplicated. Focused import verification passes **40 tests**; full discovery verification passes **641 tests with one native GnuCash acceptance check skipped**. Import reversal-to-ledger workflow, persistent inbox storage, and format-specific field/account mapping remain open.

## 2026-12-09 payroll period and statutory summary

Payroll calculation results now carry pay date, earning/deduction breakdowns, and calculated employer liabilities into immutable payroll runs. A period summary aggregates approved runs and recorded payments/liabilities, compares calculated to recorded liabilities numerically by run and type, retains source IDs, and reports incomplete data for undated legacy runs, unapproved runs, missing breakdowns, or pending corrections. Approved corrections replace their reversed originals in totals and retain reversal evidence so a period is not double-counted. This is source-backed filing support, not completed 940/941 or state return preparation; authoritative form rules, quarter-specific line calculations, e-file and remittance remain open. Focused payroll verification passes **47 tests**; full discovery verification passes **638 tests with one native GnuCash acceptance check skipped**.

## 2026-12-09 sales-tax filing-period summary

Sales-tax calculations can now be retained as immutable, source-linked activity only when the calculated result matches the latest registered effective rule and its date matches a monthly, quarterly, or annual filing period. Jurisdiction summaries separate taxable/exempt sales, marketplace taxable sales and assessed tax, non-marketplace sales tax due, and use-tax base/due; calculations retain transaction and rate-source lineage. This prepares a filing-period schedule but does not establish authoritative jurisdiction coverage, calculate all state return line items, or e-file/pay returns. Focused sales-tax verification passes **19 tests**; full discovery verification passes **634 tests with one native GnuCash acceptance check skipped**. The generated GnuCash evidence remains preserved and uncommitted.

## 2026-12-09 overhead allocation journal commands

Completed overhead allocation and reversal runs can now create deterministic, balanced `PostingCommand` journals from explicit pool/target account mappings. Both normal allocation and reversal commands pass Aera's posting validator in regression fixtures and retain the allocation driver and reviewed source lineage in split memos. Journal publication still requires explicit user approval through the ordinary company posting service, and allocation drivers are not yet sourced automatically from project, time, item, or customer activity. Focused planning verification passes **9 tests**; full discovery verification passes **631 tests with one native GnuCash acceptance check skipped**. The generated toolchain evidence remains preserved and uncommitted.

## 2026-12-09 reviewed bank-feed journal posting boundary

Reviewed bank feed rows can now produce a stable, balanced `PostingCommand` that maps the provider account explicitly to a local asset account and retains source, vendor, and category evidence in the journal memo. The command must still pass Aera's ordinary posting validation/publication path; the feed is marked posted only from a matching native `Receipt`, and identical receipt retries are idempotent. Reclassification or changed bank-row reposting is blocked after posting until a journal reversal path is available. Focused bank-feed verification passes **32 tests**; full discovery verification passes **631 tests with one native GnuCash acceptance check skipped**. The preserved GnuCash toolchain evidence file remains untouched and uncommitted.

## 2026-12-09 payroll check issue and payment linkage

Approved payroll runs can now be paid through a check batch that derives employee payee and exact net amount from each run, then records the corresponding payroll payment with the same source evidence. Check issuance and payroll payment recording are coordinated as one in-memory operation; if payment recording fails partway, both batch books roll back. This adds backend check-register linkage, not physical check layout/printing or native ledger journal posting. Focused payroll/check verification passes **51 tests**; full discovery verification passes **629 tests with one native GnuCash acceptance check skipped**. The preserved GnuCash toolchain evidence file remains untouched and uncommitted.

## 2026-12-09 financial goals and overhead allocation

Added versioned user-defined net-profit, minimum cash-balance, and ROI goals with source-linked evaluations. Cash goals require one dated external balance observation per configured account on the goal period end; report-period ledger movements are not misrepresented as closing bank balances. Added reviewed overhead pools and versioned labor-hour, unit, revenue, or project-usage allocation drivers; deterministic cent rounding reconciles each allocation exactly to its source pool, and reviewed reversals are one-time and source-linked. Allocation runs now generate balanced native posting commands, but user approval/publication and operational driver integrations remain open. Focused planning verification passes **9 tests**; full discovery verification passes **631 tests with one native GnuCash acceptance gate skipped**. The generated `evidence/gnucash/toolchain-bootstrap.json` remains preserved and uncommitted.

## 2026-12-09 bank-feed classification review

Synced bank transactions now have a permission-scoped review queue that keeps bank-sourced fields immutable and separate from user-assigned vendor, category and ledger account. Classification decisions retain reviewer and source-hash evidence; retries with the same review ID are idempotent, changed decisions require a new review ID, and changed bank-row content returns to `needs_review`. Classification does **not** post a journal; ledger posting integration and full feed-to-ledger acceptance remain open. Classification of previously synced data remains available after provider consent is revoked. Focused bank-feed verification passes **30 tests**; full discovery verification passes **622 tests with one existing native GnuCash acceptance check skipped**. Preserved the unrelated generated `evidence/gnucash/toolchain-bootstrap.json` file unmodified and uncommitted.

## 2026-12-08 expanded product-scope confirmation

The user reaffirmed that the tracked target includes the server edition and scheduled bank sync with uncategorized vendor/category review; Android; contractor and nonprofit workflows; payroll checks, federal forms and unemployment filing support; provider-independent Stripe/PayPal/Square invoice links that post payments back to the ledger; Ollama/OpenClaw and a Project Atlas adapter where supported; sales-tax reports and filing assistance; user-defined profit, minimum bank-balance and ROI goals; and management-accounting overhead allocation to determine costs/profitability per labor hour, item and job. `FEATURE_PARITY.md`, `MASTER_PLAN.md`, `MILESTONES.md`, and `FEATURE_ACCEPTANCE.json` state these requirements. The evidence register has 109 open workflow checks; this is requirement tracking, not implementation evidence. No additional feature is claimed complete by this scope update.

## 2026-12-08 vendor sourcing and reorder suggestions

Inventory items can retain alternate vendor SKUs, exact purchase costs, preferred status, minimum order quantities, and lead times. A reorder policy can produce immutable purchase suggestions from on-hand plus supplied on-order counts, including preferred-source estimate and MOQ handling. Suggestions fail closed when below-point stock has no preferred vendor. This advances **INV-006**; purchase-order workflow, live commitments, demand forecasting, and landed-cost allocation remain open. Focused inventory verification passes **15 tests**; full discovery verification passes **619 tests with one existing native GnuCash acceptance check skipped**. The unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact remains unmodified and uncommitted.

## 2026-12-08 nested inventory categories

Inventory categories now support parent links, immutable category listings, and inherited parent-category pricing rules. Categories can only be created under an existing parent, so parent cycles cannot be introduced through this API. This advances **INV-002** and the pricing portion of **INV-006**; warehouse/bin balances, order quantities, transfers, and the remaining inventory acceptance scope are still open. Focused inventory verification passes **14 tests**; full discovery verification passes **618 tests with one existing native GnuCash acceptance check skipped**. The unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact remains unmodified and uncommitted.

## 2026-12-08 inventory category pricing slice

Inventory items now support exact sales prices and category assignments, with effective-dated, item/category, customer/job/class/sales-representative/vendor, and quantity-scoped rules; priority/exclusive selection; manual override attribution; and immutable idempotent quote evidence. This is an initial backend slice of **INV-006**, not acceptance of the full inventory feature: sales-document integration, landed costs, alternate vendors, reorder forecasting, and the rest of the INV family remain open. Focused inventory verification passes **13 tests**; full discovery verification passes **617 tests with one existing native GnuCash acceptance check skipped**. The unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact remains unmodified and uncommitted.

## 2026-12-08 managed permission continuation

Permission controls now include an admin-authorized user lifecycle with deterministic listing, immutable change history, and a last-administrator invariant. Full verification passes **494 tests with one explicitly skipped native GnuCash acceptance gate**; the configured Guile runtime still crashes during interpreter initialization. The branch retains the unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact uncommitted.

## 2026-12-08 sourced payroll calculation continuation

Payroll now supports opt-in withholding and employer-liability calculations from explicit, effective-dated, source-backed tax rules; missing rules fail closed and results retain rule/source evidence. Full verification passes **490 tests with one explicitly skipped native GnuCash acceptance gate**; the configured Guile runtime still crashes during interpreter initialization. The branch retains the unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact uncommitted.

## 2026-12-08 statutory and attachment export continuation

Payroll filings can now be tied to an effective, versioned statutory coverage record and retain its source ID; filing corrections expose deterministic original-to-correction history. Attachment books now provide an authorized deterministic export boundary with immutable records and fail-closed content-hash verification for backup/export consumers. Full verification passes **488 tests with one explicitly skipped native GnuCash acceptance gate**; the configured Guile runtime still crashes during interpreter initialization. The branch retains the unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact uncommitted.

## 2026-12-08 authorization and statutory coverage continuation

Storage boundaries now enforce optional company-scoped authorization for company reads, audit and receipt reads, drafts, journal publication and idempotent publication retries, period closing, and rename. Scoped encrypted backups bind their context to the company identity and fail safely before audit publication when encryption preflight fails. Payroll now includes an evidence-backed, versioned statutory form/jurisdiction coverage registry that resolves only effective sourced coverage and leaves unsupported treatments unavailable. Full verification passes **485 tests with one explicitly skipped native GnuCash acceptance gate**; the configured Guile runtime still crashes during interpreter initialization. The branch retains the unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact uncommitted.

## 2026-12-08 backend controls and contract-hardening continuation

The backend now includes reviewable accountant batches routed through `CompanyService`, reviewed loan allocation suggestions/manual allocations, retained depreciation source history, chronological lease payments, competing-match prevention, signed consolidation and government balances, changed-import conflict status, and timezone-aware Taxora transfer validation. Full discovery verification passes **474 tests with one explicitly skipped native GnuCash acceptance gate**. The configured native Guile runtime still crashes during interpreter initialization; this remains the only known environment-level acceptance blocker in the current checkout. The branch also retains the unrelated generated `evidence/gnucash/toolchain-bootstrap.json` artifact uncommitted.

## 2026-12-08 income-summary export continuation

CSV, HTML, XLSX, and PDF report exports now retain the report snapshot's income and expense account summary alongside the existing trial-balance, cash-flow, balance-sheet, period, and source-detail sections. Regression coverage verifies the income section across every export format. Full verification passes 460 tests with one explicitly skipped native GnuCash acceptance gate because the configured Guile runtime still crashes during initialization.

## 2026-12-08 security, provenance, and round-trip continuation

Continued backend hardening on `dev/draft-recovery-20261201`: sensitive non-admin actions and bank-feed reads require company scope; default company backups bind their authenticated context to the company identity; backup staging writes use private permissions and durable flushing; bank consent history redacts raw tokens; attachment reads enforce bound-company scope; bank statements, checks, AR/AP documents, review notes, and Taxora packages retain stronger source/freshness evidence; import routing exposes recognition confidence and reasons; report snapshots reject stale generation/book identities. Full discovery verification passes 425 tests with one explicitly skipped native GnuCash acceptance gate because no configured native runtime/build is available. The company file remains explicitly marked `plaintext-development`; encryption-at-rest and the native acceptance gate are still open requirements.

## 2026-12-08 reconciliation statement source evidence

Reconciliation statements can now retain optional normalized statement source IDs with uniqueness enforcement, linking beginning and ending balance evidence to the workpaper while preserving compatibility for existing callers. Regression coverage verifies source retention and duplicate rejection. Full verification passes 382 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 reconciliation statement identity normalization

Reconciliation matching, finishing, completeness checks, and workpaper reads now canonicalize statement UUIDs across compact and uppercase forms. Regression coverage verifies the normalized lifecycle path. Full verification passes 381 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 approved import posting handoff

Import review now exposes a deterministic approved-export boundary containing source identity, accepted row values and hashes, row numbers, and reviewer attribution. Incomplete review remains rejected, and rejected rows are excluded from the handoff. Regression coverage verifies provenance retention. Full verification passes 380 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 mapped import review handoff

Saved import mappings now register a derived, source-linked review batch in the inbox, allowing mapped rows to proceed through the existing review and approved-row boundary. Repeated mapping of identical content returns the existing derived batch. Regression coverage verifies mapped-row review and approval. Full verification passes 379 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 canonical Taxora transfer identities

Validated Taxora transfer packages now canonicalize package, company, and client UUIDs consistently with journal identities and recompute the envelope hash for the normalized returned package. Regression coverage verifies canonicalization and post-normalization hash validity. Full verification passes 379 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 Taxora approval-history identity normalization

Taxora approval-history lookup now canonicalizes proposal UUIDs before reading retained history, so equivalent uppercase or compact identifiers resolve the same approval record. Regression coverage verifies normalized lookup. Full verification passes 378 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 canonical native transaction identities

Company publication now stores native transaction IDs in the same canonical UUID form used for validation, preventing uppercase or compact UUID inputs from producing inconsistent receipt and audit identities. Regression coverage verifies canonicalization. Full verification passes 378 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 publication draft ID length boundary

Company publication now enforces the same one-to-128-character draft-ID limit as draft saving, closing an inconsistent identifier boundary. Regression coverage verifies overlong publication IDs are rejected. Full verification passes 377 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 publication draft-argument invariant

Company publication now requires draft IDs and draft revisions to be supplied together, validating the revision before entering the write transaction. This closes a silent-argument gap in stale-draft protection. Regression coverage verifies that a standalone draft revision is rejected. Full verification passes 376 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 period-filtered report grouping

Report grouped columns now apply the requested period filter before aggregation, preventing out-of-period postings from contaminating grouped custom-period reports. Regression coverage verifies the corrected result. Full verification passes 375 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 lease identifier normalization

Lease payment, modification, termination, summary, lifecycle, and history lookups now normalize lease IDs consistently with lease creation. Regression coverage verifies whitespace-normalized payment lookup. Full verification passes 374 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 attachment read-scope validation

Attachment listing, transaction lookup, and content reads now reject blank company-scope arguments instead of silently returning empty results. Regression coverage verifies malformed scope rejection. Full verification passes 374 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 attachment scope validation

Attachment creation now rejects blank company bindings instead of silently creating an unscoped record. Regression coverage verifies the fail-closed behavior. Full verification passes 374 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 company-bound attachments

Attachments can now retain an optional owning company ID, and scoped listing, transaction lookup, and content retrieval filter or reject records outside the requested company. Existing unbound attachment callers remain compatible. Regression coverage verifies company-bound reads. Full verification passes 373 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 Taxora approval company binding

Taxora adjustment approval now binds authorization to the proposal’s embedded company identity and rejects an explicit company-scope override that does not match it. Regression coverage verifies the cross-company override is rejected while existing scoped approval behavior remains intact. Full verification passes 372 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 linked schedule reversals

Prepaid schedules now allow reversals to explicitly identify an existing release entry, require the target to be a release, and reject reversal amounts greater than the original release. Existing standalone reversal callers remain supported. Regression coverage verifies linkage and missing-target rejection. Full verification passes 371 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 positive-pay void filtering

Positive-pay output now excludes checks explicitly marked void while retaining issued and cleared checks, preventing void instruments from being sent to a payment processor. Regression coverage verifies the export boundary. Full verification passes 370 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 authorized attachment content retrieval

Attachment records now retain their original bytes behind metadata-only public records and expose an authorization-aware content-read path for backup/export workflows. Missing and malformed attachment IDs fail closed, and company scope is honored when permissions are supplied. Regression coverage verifies retrieval and lookup failure. Full verification passes 369 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 loan payment reversals

Loan payments now support explicit, source-linked reversals that restore the original principal and preserve the original payment record. Reversal identities are unique, repeat reversals are rejected, and only the latest unreversed payment may be reversed to avoid silently corrupting later allocations. Regression coverage verifies restoration and history. Full verification passes 368 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 loan payment source evidence

Loan payments can now retain optional normalized statement source IDs with uniqueness enforcement, preserving compatibility for callers without source IDs while strengthening payment-to-statement reconciliation evidence. Regression coverage verifies source retention and duplicate rejection. Full verification passes 367 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 mileage source reuse guard

Mileage trips now reject duplicate source IDs within a trip and reuse of a source across trips, closing a source-lineage and double-counting gap while preserving the existing separate actual-expense guard. Regression coverage verifies both failure paths. Full verification passes 366 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 sales-tax filing amendments

Sales-tax filings now support explicit amendments that validate the current filing source, retain the original record in filing history, and expose the correction link on the replacement filing. Regression coverage verifies preservation and linkage. Full verification passes 365 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll liabilities

Approved payroll runs can now retain separately keyed liability records with normalized kinds, exact positive amounts, and unique source IDs. Liability recording requires approval and rejects duplicate run/kind or source identities. Regression coverage verifies the liability path. Full verification passes 364 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 bank-feed consent revocation

Bank-feed consents can now be explicitly revoked with the same company-scoped management authorization used for granting consent. Revocation removes the active credential boundary while preserving prior sync history and blocks subsequent synchronization with the revoked consent. Regression coverage verifies the revocation path. Full verification passes 363 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll payments

Approved payroll runs can now retain one exact payment record linked to a source ID. Payments are rejected for missing runs, unapproved runs, mismatched amounts, duplicate runs, and reused payment sources. Regression coverage verifies the approved-run payment path. Full verification passes 362 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll run approvals

Payroll runs now begin in an explicit draft state and require a named approval before they can be treated as approved. Approval transitions retain immutable run history and reject repeat approval or missing approver identity. Regression coverage verifies the state transition and history. Full verification passes 361 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll filing source evidence

Payroll filings can now retain normalized source-record IDs with uniqueness enforcement, keeping statutory preparation evidence linked to its originating record without breaking callers that omit source IDs. Regression coverage verifies source retention and duplicate rejection. Full verification passes 360 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll run source evidence

Payroll runs can now retain normalized source-record IDs with uniqueness enforcement, extending existing rule and correction lineage without breaking callers that do not yet provide source IDs. Regression coverage verifies source retention and duplicate rejection. Full verification passes 359 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 consolidation elimination history

Group accounting now retains approved consolidation elimination records alongside reconciliation history, preserving account, amount, approval, and source identity for later review. Regression coverage verifies retained elimination history. Full verification passes 358 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 intercompany reconciliation history

Intercompany books now retain immutable reconciliation history alongside entry and unmatched views, preserving reciprocal entry IDs, source IDs, currency, and exact amount for later consolidation review. Regression coverage verifies retained history. Full verification passes 358 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scoped Taxora preparation

Taxora adjustment preparation now threads company-scoped view authorization through the service inspection boundary, preventing cross-company proposal validation reads. Regression coverage verifies preparation denial for an out-of-scope viewer. Full verification passes 358 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scoped import review summaries

Import review summaries now accept optional permission scopes, completing company-scoped authorization for review-state reads alongside row review, approved-row export, and reversal. Regression coverage verifies cross-company summary denial. Full verification passes 357 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scoped approved-import access

Approved import-row export now accepts optional permission scopes and enforces the company identity through the review-import action. Regression coverage verifies cross-company approved-row denial. Full verification passes 356 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scoped import review authorization

Import-row review and batch reversal now accept optional permission scopes and enforce the company identity through the existing review-import action. Regression coverage verifies cross-company review denial. Full verification passes 355 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scoped bank-feed authorization

Bank-feed consent, synchronization, comparison, and statement reconciliation now accept optional permission scopes with explicit view/manage actions and company identity enforcement. Regression coverage verifies cross-company consent denial. Full verification passes 354 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scoped company read boundary

Company inspection, validation, and Taxora export now share an optional company-scoped view authorization at the read boundary, preventing unauthorized company data from being loaded through service APIs. Regression coverage verifies cross-company inspection denial. Full verification passes 353 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scoped Taxora export

Taxora export now accepts optional company-scoped view permissions and checks the loaded company identity before returning financial transfer data. Regression coverage verifies a viewer scoped to another company is denied. Full verification passes 352 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 budget version comparisons

Budget books now compare two saved versions by account with exact-decimal changes, validating version identity and shared periods. Regression coverage verifies a version delta. Full verification passes 351 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scoped Taxora approval

Taxora adjustment approval now accepts optional company-scoped permissions and enforces the proposal company identity before local approval is retained. Regression coverage verifies an accountant scoped to another company is denied. Full verification passes 351 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 company-scoped attachment authorization

Attachment listing, creation, and transaction lookup now accept an optional company identity and enforce it through scoped permissions while preserving legacy permission adapters when no scope is supplied. Regression coverage verifies cross-company denial. Full verification passes 350 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 Taxora transfer structure validation

Taxora transfers now have a structural validator layered on top of the content hash, checking schema version, IDs, period, source metadata, and all required section shapes before exchange consumers trust a package. Regression coverage verifies validation of generated envelopes. Full verification passes 349 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 report package tamper coverage

Report-package verification now has regression coverage for a modified archive member, proving that a valid manifest cannot be used to accept tampered report content. Full verification passes 349 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 report package verification

Report exports now provide a fail-closed package verifier that validates the manifest and every member hash before consumers trust an exported package. Regression coverage verifies manifest validation on generated packages. Full verification passes 348 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 report package file hashes

Report package manifests now retain SHA-256 hashes for every exported CSV, HTML, XLSX, and PDF file, enabling consumers to detect package-member tampering while preserving deterministic package output. Regression coverage verifies each manifest hash against its archive member. Full verification passes 348 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 company-scoped service authorization

Company rename, ordinary journal posting, and Taxora ledger adjustments now authorize against the loaded company identity, preventing scoped non-admin users from mutating another company through a service boundary. Regression coverage verifies cross-company denial. Full verification passes 348 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 Taxora posting authorization

Taxora financial-book adjustments now accept and enforce the same permission scope as ordinary journal posting, closing a sensitive mutation path that previously bypassed role authorization. Regression coverage verifies viewer rejection. Full verification passes 347 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 lease source identity guard

Lease books now enforce source-ID uniqueness across all leases, payments, modifications, and terminations, preventing one evidence record from being reused across separate lease lifecycles. Regression coverage verifies cross-lease duplicate rejection. Full verification passes 346 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 budget index view

Budget books now expose a deterministic latest-version index by budget ID for review and downstream consumers, while full version history and forecast/variance behavior remain unchanged. Regression coverage verifies latest-version selection. Full verification passes 345 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 planning entry views

Planning books now expose deterministic retained entry records, allowing customer profitability and vendor forecasts to be traced to source-backed inputs while benchmark provenance remains available. Regression coverage verifies entry access. Full verification passes 345 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 check register view

Check books now expose a deterministic defensive register view alongside positive-pay output, allowing current check identity and status records to be consumed by review workflows without exposing mutable internals. Regression coverage verifies the retained register. Full verification passes 345 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 immutable bank-feed transactions

Bank-feed syncs now freeze retained transaction mappings after hashing normalized source data, preventing post-sync caller mutation from changing the evidence used for reconciliation or idempotency. Regression coverage verifies source and stored-record isolation. Full verification passes 345 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 AR/AP document snapshots

AR/AP now provides an explicit mutation-safe document snapshot API while preserving existing live-document behavior for settlement workflows. Regression coverage verifies snapshot isolation before and after payment activity. Full verification passes 344 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 inventory movement views

Inventory books now expose defensive item and movement collections, preserving on-hand quantities, FIFO-relevant movement details, job links, and source identities alongside job-cost summaries. Regression coverage verifies retained stock and movement views. Full verification passes 343 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 HOA movement views

HOA books now expose defensive owner, assessment, payment, and reserve-transfer collections, preserving source-backed activity behind owner balances and reserve summaries. Regression coverage verifies retained assessment and movement lineage. Full verification passes 343 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 nonprofit fund movement views

Nonprofit fund books now expose defensive donation and release collections, preserving each restricted-fund movement with donor, balance, purpose, and source lineage alongside aggregate summaries. Regression coverage verifies retained donation and release records. Full verification passes 343 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 government activity views

Government accounting now exposes defensive fund and activity collections, allowing government-wide reconciliations to be traced back to the exact source-backed fund activity records. Regression coverage verifies retained activity and fund identity. Full verification passes 343 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 sales-tax rule provenance

Sales-tax rules can now retain normalized source evidence IDs, with uniqueness enforced across rule, nexus, and filing records. Existing rule callers remain compatible while new rules can be traced to authoritative evidence. Regression coverage verifies retained provenance and duplicate-source rejection. Full verification passes 343 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 defensive company snapshots

Company storage snapshots now return defensive metadata copies, preventing caller mutation of a frozen snapshot from altering the authoritative view used by later reads or audit consumers. Regression coverage verifies mutation isolation. Full verification passes 342 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll correction history

Payroll run books now expose retained correction relationships for each original run, preserving the original run and its linked correction records for review. Regression coverage verifies correction lookup. Full verification passes 341 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 newest-backup restore

Backup rotation now provides a fail-closed restore operation that authenticates the entire retained set and returns only the newest verified company payload. Regression coverage verifies newest selection and wrong-password rejection. Full verification passes 341 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 retained match review decisions

Import matching now retains explicit reviewer decisions with candidate IDs, confidence, and selected matches, while repeated identical reviews are idempotent and changed reviewer/content data fails closed. Regression coverage verifies conflict handling and defensive access. Full verification passes 340 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scheduled release history

Prepaid/accrual schedules now expose defensive release-run history linking each accepted scheduled run to its entry, date, exact amount, and source identity while duplicate runs remain rejected. Regression coverage verifies retained history and mutation isolation. Full verification passes 339 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 backup set verification

Backup rotation now provides fail-closed verification of every retained encrypted backup, authenticating each envelope against the supplied company context before it is treated as usable. Regression coverage verifies intact and tampered backup sets. Full verification passes 339 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 Taxora approval history

Taxora adjustment inboxes now expose immutable local approval history by proposal ID, preserving the approved proposal, actor, and content hash while repeated approvals remain idempotent. Regression coverage verifies retained history. Full verification passes 338 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 W-9 evidence history

Counterparty records now retain immutable W-9 evidence history per vendor, preserving source and date lineage alongside current 1099 eligibility. Regression coverage verifies retained evidence history. Full verification passes 338 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 reconciliation statement views

Reconciliation books now expose deterministic statement records for review across open and finalized work, alongside matched rows and permanent results. Regression coverage verifies statement retention. Full verification passes 338 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 lease payment summaries

Lease workpapers now provide deterministic payment summaries with count, exact total, and source IDs. Regression coverage verifies payment aggregation. Full verification passes 338 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 lease register views

Lease books now expose deterministic read-only lease records for lifecycle review alongside existing payment, modification, and termination access. Regression coverage verifies retained lease identity. Full verification passes 338 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 mileage register views

Mileage registers now expose deterministic trip and actual-expense collections for tracing annual deduction summaries back to source-backed records. Regression coverage verifies retained trip access. Full verification passes 338 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 fixed-asset register views

Asset registers now expose deterministic read-only collections for assets, improvements, and tax attributes, supporting review and tax-reporting workflows without exposing mutable internal collections. Regression coverage verifies retained records. Full verification passes 338 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 reconciliation workpaper rows

Reconciliation books now expose defensive matched-transaction workpaper rows with transaction, amount, and source identity, including after finalization. Regression coverage verifies the view and mutation isolation. Full verification passes 338 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 canonical source identities

Provenance records now expose a stable metadata identity projection for audit and export consumers while remaining immutable internally. Regression coverage verifies the projection is defensive. Full verification passes 337 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 employee status history

Employee directory records now retain immutable active/inactive status history, preserving employment evidence after deactivation. Regression coverage verifies the status lifecycle. Full verification passes 337 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 direct-deposit history

Direct-deposit records now retain immutable consent/deactivation history per employee, preserving authorization evidence after a destination is deactivated. Regression coverage verifies the lifecycle history. Full verification passes 337 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 check status history

Check records now retain immutable status-transition history in addition to reprint history and current positive-pay state. Regression coverage verifies the issued-to-void audit trail. Full verification passes 337 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 bank-feed sync history

Bank-feed records now expose deterministic retained sync history alongside discrepancy and statement histories. Regression coverage verifies idempotent sync retention. Full verification passes 337 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 Taxora transfer hash verification

Taxora transfer packages now have a fail-closed verifier for the embedded canonical content hash, in addition to the hash builder. Regression coverage verifies valid packages and tampered-content rejection. Full verification passes 337 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 report snapshot comparisons

ReportEngine now compares snapshots by account with exact-decimal changes, requiring shared basis and period identity before comparison. Regression coverage verifies account deltas and mismatched-identity rejection. Full verification passes 337 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 safe report ratios

ReportEngine now exposes exact-decimal snapshot ratios by account, reusing finite-value and zero-denominator validation. Regression coverage verifies a valid ratio and failed missing/zero denominator handling. Full verification passes 336 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 AR/AP document center

AR/AP now exposes deterministic, defensive document-center listings filtered by counterparty and document kind, covering posting and nonposting records without exposing internal mutable objects. Regression coverage verifies filtering and defensive copies. Full verification passes 335 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 grouped report exports

CSV, HTML, XLSX, and PDF report exports now retain grouped report columns alongside the shared snapshot totals and provenance. Regression coverage verifies grouped data in every export format. Full verification passes 334 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 grouped report columns

Report snapshots now support validated grouping dimensions and retain grouped account columns alongside existing totals, periods, and filters. Regression coverage verifies department grouping. Full verification passes 333 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 dimensional report filters

Report source postings now retain validated dimensions and ReportEngine applies normalized dimensional filters during snapshot construction. Regression coverage verifies department selection and malformed-filter rejection. Full verification passes 332 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 sales-tax nexus identity guard

Sales-tax nexus evidence now rejects duplicate effective dates within a jurisdiction, preventing ambiguous active nexus records while preserving dated history. Regression coverage verifies normalized duplicate rejection. Full verification passes 330 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 approved import rows

Import inboxes now expose approved rows only after every source row has an explicit review decision, preserving the review-only boundary and row provenance. Regression coverage verifies incomplete-review rejection and accepted-row selection. Full verification passes 329 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 budget version history

Budget planning now exposes immutable version history in addition to latest-version variance and forecast calculations. Regression coverage verifies normalized historical access. Full verification passes 328 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 idempotent report snapshots

Report-definition snapshots now return the existing immutable snapshot when the definition, generation, and book hash are identical, preventing duplicate history entries during retries. Regression coverage verifies object and history idempotency. Full verification passes 328 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 Taxora transfer integrity hash

Aera–Taxora transfer envelopes now include a canonical SHA-256 hash of the complete transfer content, with a reusable verifier that excludes only the embedded hash field. Regression coverage verifies self-consistency and content-change detection. Full verification passes 327 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 matching review states

Transaction matching now exposes deterministic no-match, exact-match, and manual-review statuses with confidence values while retaining candidate IDs. Regression coverage verifies ambiguous and empty candidate results. Full verification passes 326 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 idempotent period close

Company storage now treats repeating the same period-close date as an idempotent retry, preserving generation and audit history while still rejecting attempts to reopen an earlier date. Regression coverage verifies the retry behavior. Full verification passes 325 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 authorized attachment listing

Attachment records now provide a deterministic authorization-aware listing API for review and export workflows, in addition to transaction-scoped reads. Regression coverage verifies authorized ordering. Full verification passes 324 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 company-scoped permissions

User permissions now retain normalized company scopes and enforce them during authorization, with administrators explicitly allowed to access any supplied company scope. Regression coverage verifies allowed, denied, and malformed scopes. Full verification passes 323 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll filing identity guards

Payroll filing preparation now rejects duplicate form, jurisdiction, and period identities even when a new filing ID is supplied. Regression coverage verifies semantic duplicate rejection. Full verification passes 321 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 FIFO job costing

Inventory job summaries now calculate FIFO cost of issued inventory in addition to receipt cost, including per-item issued cost and total issued cost. Regression coverage verifies consumed-cost reporting. Full verification passes 320 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 government reconciliation idempotency

Government-wide reconciliation now rejects repeated conversion of the same unchanged fund activity snapshot, preserving one authoritative reconciliation history entry per fund state. Regression coverage verifies duplicate conversion rejection. Full verification passes 320 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 HOA reserve summary

HOA accounting now exposes a deterministic reserve summary with current reserve balance and transfer count, alongside owner balances and assessment lineage. Regression coverage verifies reserve reporting. Full verification passes 319 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 fund-level summaries

Nonprofit fund records now provide deterministic fund-level summaries with name, restriction, donated, released, and remaining balances, alongside existing donor summaries. Regression coverage verifies restricted-fund reporting and unknown-fund rejection. Full verification passes 319 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 unmatched intercompany reporting

Group accounting now exposes deterministic unmatched intercompany entries, while reconciled reciprocal entries disappear from that view without altering constituent books. Regression coverage verifies both unmatched and fully reconciled states. Full verification passes 318 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 scheduled-release run guards

Prepaid schedules now accept an optional release run identity and reject duplicate recurring-release runs while retaining existing source and balance safeguards. Regression coverage verifies duplicate-run rejection and run-ID validation. Full verification passes 317 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 close checklist finalization

Close checklists now support explicit finalization after every task is complete, retain that state in history, and reject later mutation. Regression coverage verifies incomplete-finalization rejection, idempotent finalization, and the mutation lock. Full verification passes 315 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 bank statement reconciliation

Bank feeds now verify that a synced transaction set ties a supplied beginning balance to the statement ending balance, with consent and sync identity retained in statement history. Regression coverage verifies tied and untied statements. Full verification passes 314 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 explicit vehicle deduction methods

Vehicle records now expose an explicit mileage-or-actual deduction summary, requiring a mileage rate for mileage deductions and preventing an implicit combination of methods. Regression coverage verifies both methods and invalid/ambiguous requests. Full verification passes 312 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 improvement-adjusted depreciation

Fixed-asset depreciation now includes improvements placed on or before the requested calculation date, while later improvements remain excluded until available. Regression coverage verifies both sides of the date boundary. Full verification passes 311 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 projected loan schedules

Loan management now provides a non-mutating amortization projection that applies dated variable-rate assumptions, reduces interest on the projected balance, and stops at payoff. Regression coverage verifies rate transitions, month-end dates, immutability, and insufficient-payment rejection. Full verification passes 310 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 report packages

Financial reports can now be delivered as deterministic ZIP packages containing CSV, HTML, XLSX, and PDF exports plus a shared provenance manifest and review notes. Regression coverage verifies package contents, manifest identity, and note validation. Full verification passes 308 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 report period provenance

Report snapshots and CSV, HTML, XLSX, and PDF exports now retain explicit period start/end provenance when custom report bounds are supplied. Regression coverage verifies period identity in snapshots and exports. Full verification passes 306 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 report snapshot history

Report definition books now retain immutable reproducibility snapshots with generation and book-hash provenance, alongside reusable definition access. Regression coverage verifies snapshot history retention. Full verification passes 306 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 Taxora approval history

Taxora adjustment inboxes now expose defensive approval history for audit and review while retaining idempotency and immutable proposal evidence. Regression coverage verifies one approval record per proposal. Full verification passes 306 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 sales-tax rule and nexus history

Sales-tax books now expose deterministic effective-rule and nexus-evidence histories alongside filings, supporting rate and jurisdiction review without mutating internal state. Regression coverage verifies both views. Full verification passes 306 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll line-item normalization

Payroll deduction and employer-liability labels are now validated, whitespace-normalized, and protected against canonical collisions before calculation. Regression coverage verifies normalized labels and duplicate rejection. Full verification passes 306 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 asset disposal history access

Asset registers now expose immutable disposal history, making disposal date, proceeds, book basis, and gain/loss reviewable after duplicate-disposal protection is applied. Regression coverage verifies retained disposal evidence. Full verification passes 305 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 immutable loan assumptions

Loan rate assumptions are now exposed through an immutable mapping, preventing callers from rewriting recorded metadata outside validated schedule operations. Regression coverage verifies assumption mutation is rejected. Full verification passes 305 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 normalized employee lookup

Employee lookup now normalizes and validates IDs consistently with the rest of the employee lifecycle API. Regression coverage verifies whitespace-normalized retrieval. Full verification passes 305 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll directory access

Payroll employee and direct-deposit books now expose deterministic directory views for lifecycle and consent review without exposing account numbers or mutable internal state. Regression coverage verifies both accessors. Full verification passes 305 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 company-store backup rotation

CompanyStore now exposes authenticated backup key rotation through the storage boundary, preserving the encrypted company envelope and native payload across restore. Regression coverage verifies the rotated backup restores unchanged payload bytes. Full verification passes 305 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 immutable loan payment history

Loan payment history is now exposed as an immutable tuple backed by a private validated collection, preventing callers from mutating schedule records outside the allocation boundary. Regression coverage verifies the immutable API. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 payroll history access

Payroll filing and run books now expose deterministic public history views, preserving statutory filing status and payroll correction lineage for review. Regression coverage verifies both accessors. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 report definition access

Saved report definitions now expose deterministic listing and validated retrieval, supporting reusable report-designer workflows while preserving immutable filters and grouping. Regression coverage verifies retrieval and listing. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 close checklist history

Accountant close checklists now retain immutable state-transition history from creation through task completion. Regression coverage verifies open and complete transition evidence. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 sales-tax filing history access

Sales-tax filings now expose a deterministic public history view retaining jurisdiction, period, liability, payment, status, and source evidence. Regression coverage verifies filing retrieval. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 nonprofit donor summaries

Fund accounting now provides deterministic donor-level donated, released, and remaining summaries with normalized filtering. Regression coverage verifies release-aware donor reporting. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 HOA owner balances

HOA accounting now exposes deterministic owner-level outstanding assessment balances with normalized owner filtering. Regression coverage verifies aggregate and scoped balances after payments. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 government reconciliation history

Government-wide conversions now retain immutable reconciliation history with fund, basis, and source provenance. Regression coverage verifies the retained record. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 inventory job item detail

Inventory job summaries now retain per-item issued quantities and receipt costs in addition to job totals, preventing multi-SKU jobs from losing costing detail. Regression coverage verifies item separation. Full verification passes 304 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 intercompany reconciliation identity

Group accounting now records reconciled intercompany entries and rejects repeated or conflicting reconciliation attempts, preserving one-to-one reciprocal audit identity. Regression coverage verifies repeat reconciliation fails closed. Full verification passes 303 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 lease lifecycle access

Lease records now expose defensive termination and complete lifecycle summaries alongside payments and modifications, preserving reviewable source-backed lifecycle evidence. Regression coverage verifies termination access. Full verification passes 303 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-08 schedule historical balances

Prepaid schedules now calculate exact balances as of a requested date from opening balance and dated additions, releases, and reversals. Regression coverage verifies period-boundary balances. Full verification passes 303 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 import review summaries

Import batches now expose source-scoped review summaries with accepted, rejected, pending, and complete state, making undecided rows explicit before posting. Regression coverage verifies partial and complete review states. Full verification passes 303 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 bank-feed discrepancy history

Bank-feed comparisons now retain immutable, account-scoped discrepancy history with provider and prior-sync provenance while preserving the existing comparison response shape. Regression coverage verifies added/deleted/changed evidence persists. Full verification passes 302 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 reconciliation completeness finalization

Reconciliation finalization now accepts expected statement source IDs, persists missing-source evidence on the immutable result, and marks incomplete statements distinctly from balance differences. Existing callers remain compatible. Full verification passes 302 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 reconciliation statement identity

Reconciliation now rejects duplicate statement records for the same normalized account and statement date, preventing ambiguous history. Regression coverage verifies normalized duplicate detection. Full verification passes 301 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 attachment transaction access

Attachments now provide transaction-scoped, deterministically ordered listing with explicit view-attachment authorization. Regression coverage verifies scoping, empty results, and denied readers. Full verification passes 300 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 backup key rotation

Added authenticated backup key rotation that decrypts with the old password and re-encrypts under a new password while preserving company context. Regression coverage verifies wrong-key, tampered-context, and successful rotation behavior. Full verification passes 298 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 benchmark provenance

Planning benchmarks now retain source, observation date, unit, and explicit comparability limits, with deterministic filtering and duplicate identity validation. Regression coverage verifies provenance retention. Full verification passes 297 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 customer and vendor planning

Added source-backed customer profitability and vendor spending forecasts with exact-decimal amounts, period validation, duplicate source protection, and regression coverage. Full verification passes 296 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 report export period dimensions

CSV, HTML, XLSX, and PDF report exports now include the snapshot's annual, monthly, and quarterly period columns, preserving report dimensions across formats. Regression coverage verifies the exported period data. Full verification passes 293 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 asset disposal lifecycle

Asset disposal is now recorded and repeated disposal of the same asset fails closed. Regression coverage verifies disposal lifecycle identity. Full verification passes 293 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 direct-deposit source identity

Direct-deposit records now reject source-ID reuse across employees, preserving consent and destination provenance. Regression coverage verifies duplicate sources fail closed. Full verification passes 293 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 employee source identity

Employee records now reject reused source IDs and normalize IDs during deactivation. Regression coverage verifies canonical lifecycle lookup and source provenance. Full verification passes 292 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 AR/AP credit identity

Credit application now normalizes credit and target document IDs and records canonical settlement lineage. Regression coverage verifies padded IDs resolve and persist canonically. Full verification passes 291 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 backup filename collision safety

Backup rotation filenames now include a UUID suffix in addition to the timestamp, preventing same-timestamp saves from overwriting an earlier backup. Regression coverage verifies distinct names. Full verification passes 290 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 Taxora approval immutability

Taxora approval results now return defensive copies of nested proposal data, preventing callers from mutating stored approval evidence. Regression coverage verifies repeated approvals retain the original proposal. Full verification passes 289 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 Taxora approval idempotency

AdjustmentInbox now remembers approved proposal hashes, returns identical approvals idempotently, and rejects proposal-ID reuse with changed content. Regression coverage verifies both behaviors. Full verification passes 288 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 Taxora currency type safety

Taxora proposal validation now guards journal currency types before regex matching, ensuring malformed currencies raise TaxoraContractError rather than TypeError. Regression coverage verifies non-string currencies fail closed. Full verification passes 287 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 provenance hash type safety

SourceRecord now rejects non-string content hashes through its ValueError boundary instead of leaking a regex TypeError. Regression coverage verifies malformed hash types fail closed. Full verification passes 286 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 Taxora transfer timestamp

Taxora transfer envelopes now require timezone-aware ISO-8601 generation timestamps and canonicalize version/timestamp metadata. Regression coverage verifies naive and padded timestamps. Full verification passes 285 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 receipt lookup validation

Direct receipt lookup now enforces the same lowercase SHA-256 request-hash contract as publication, preventing malformed idempotency queries from crossing the storage boundary. Regression coverage verifies invalid hashes fail closed. Full verification passes 284 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 storage actor normalization

Storage rename and period-close audit actors now use canonical trimmed identities, matching publication audit behavior. Regression coverage verifies persisted audit records are normalized. Full verification passes 283 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 source posting invariants

SourcePosting now validates its calendar date and reporting basis at construction, preventing malformed typed records from bypassing the report boundary. Regression coverage verifies invalid date and basis inputs fail closed. Full verification passes 282 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 provenance record normalization

Source records now canonicalize source IDs/types and require nonblank reasons for unavailable or not-applicable evidence. Regression coverage verifies normalized identity and fail-closed reason validation. Full verification passes 281 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 AR/AP review-note identity

AR/AP review-note creation and lookup now normalize document IDs, preserving notes for canonical documents when callers provide padded identifiers. Regression coverage verifies normalized note lineage. Full verification passes 280 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 report source uniqueness

Report construction now rejects duplicate source IDs within the selected report period, preventing one ledger source from contributing more than once. Regression coverage verifies duplicate source postings fail closed. Full verification passes 279 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 matching date normalization

Imported transaction matching now trims date strings before ISO parsing, making candidate selection deterministic for whitespace-padded input. Regression coverage verifies normalized matching. Full verification passes 278 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 import mapping canonicalization

Saved import mappings now normalize target field names and reject target collisions after normalization, preventing ambiguous remapped review rows. Regression coverage verifies mapping identity safeguards. Full verification passes 277 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 import reversal idempotency

Import batch reversals now reject duplicate reversal attempts for the same source hash, preserving one authoritative reversal record. Regression coverage verifies repeated reversal fails closed. Full verification passes 277 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 backup context validation

Backup encryption and decryption now reject contexts over the envelope’s one-byte length limit with BackupError instead of leaking a struct packing exception. Regression coverage verifies oversized contexts fail closed. Full verification passes 277 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 schedule source provenance

Prepaid/accrual schedules now enforce unique source IDs across additions, releases and reversals. Regression coverage verifies reused schedule evidence fails closed. Full verification passes 276 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 sales-tax effective identity

Sales-tax rules now reject competing effective dates within a jurisdiction, and nexus/filing source IDs are protected book-wide. Regression coverage verifies insertion-order ambiguity and source reuse fail closed. Full verification passes 275 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 counterparty W-9 provenance

Vendor W-9 evidence is now immutable per vendor, source IDs cannot be reused, and 1099 eligibility lookups normalize counterparty IDs. Regression coverage verifies replacement and reuse fail closed. Full verification passes 274 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 government reconciliation provenance

Government-wide reconciliation now rejects reused conversion sources and normalized account-key collisions. Regression coverage verifies repeated conversion evidence and malformed account mappings fail closed. Full verification passes 273 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 HOA provenance

HOA assessments, payments and reserve transfers now enforce book-wide source-ID uniqueness, and reserve transfer IDs cannot be reused after normalization. Regression coverage verifies assessment and reserve identity collisions fail closed. Full verification passes 272 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 fund source provenance

Fund donations and releases now share book-wide source-ID uniqueness enforcement, preventing one source record from supporting multiple fund events. Regression coverage verifies donation/release reuse fails closed. Full verification passes 271 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 group consolidation provenance

Consolidation now rejects constituent account IDs that collide after normalization and prevents elimination source IDs from being reused across calls. Regression coverage verifies both controls. Full verification passes 270 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 Taxora journal balance

Taxora adjustment proposals now require exact-decimal journal splits to balance to zero before validation succeeds. Regression coverage verifies unbalanced proposals fail closed. Full verification passes 269 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 report definition dimensions

Report definitions now reject unsupported filter dimensions, normalize filter and grouping names, and reject post-normalization collisions. Regression coverage verifies canonical saved definitions and invalid dimensions. Full verification passes 268 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 permission fail-closed validation

Permission authorization now normalizes string action names and rejects malformed action values through PermissionDenied rather than leaking collection type errors. Regression coverage verifies malformed and whitespace-padded actions. Full verification passes 267 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 budget identity safeguards

Budget versions now reject source-ID reuse and account-name collisions after normalization instead of silently replacing amounts. Regression coverage verifies both controls. Full verification passes 266 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 check source provenance

Added unique source-record enforcement across issued checks and consistent check-number validation for status, reprint and history operations. Regression coverage verifies reused sources and malformed identifiers fail closed. Full verification passes 265 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 direct-deposit accessor

Fixed the direct-deposit accessor to return the stored consent record instead of referencing a nonexistent employee collection. IDs are normalized and repeated deactivation is rejected. Regression coverage verifies accessor and lifecycle behavior. Full verification passes 264 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 reconciliation finalization

Finished reconciliation statements are now immutable; attempts to add matches after finalization fail instead of leaving permanent history inconsistent with later state. Regression coverage verifies the control. Full verification passes 263 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 bank-feed canonical identity

Centralized bank-feed transaction normalization so trimmed IDs are stored and hashed canonically across retries and comparisons, and malformed comparison identities fail with domain errors. Regression coverage verifies whitespace-stable idempotency and input rejection. Full verification passes 262 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 asset provenance

Added validation and cross-record uniqueness for fixed-asset, improvement and tax-attribute source IDs. Regression coverage verifies malformed or reused source evidence fails closed. Full verification passes 260 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 lease lifecycle provenance

Added lease source-ID uniqueness across commencement, payments, modifications and termination, plus duplicate effective-date protection for modifications. Regression coverage verifies lifecycle provenance cannot be reused. Full verification passes 259 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 loan rate source identity

Added duplicate source-ID protection for variable loan rates so one source record cannot support multiple rate changes. Regression coverage verifies duplicate effective dates and duplicate source IDs fail closed. Full verification passes 258 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 loan rate identity

Added duplicate effective-date protection for variable loan rates so payment allocation cannot depend on insertion order when competing rates share a date. Regression coverage verifies repeated effective dates fail closed. Full verification passes 257 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 AR/AP credit and refund rollup correction

Corrected counterparty summaries so credits and refunds offset customer/vendor exposure instead of being added as positive balances. Regression coverage verifies net original and open balances for mixed invoices and credits. Full verification passes 256 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 consolidation elimination uniqueness

Added duplicate-source protection for approved consolidation eliminations so one source adjustment cannot be applied twice in a consolidated result. Regression coverage verifies whitespace-normalized reused elimination IDs fail closed. Full verification passes 255 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 report account-type validation

Added explicit `SourcePosting` account-type validation for asset, liability, equity, income, and expense categories. Unknown categories now fail at the source-record boundary instead of silently disappearing from report summaries. Full verification passes 255 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 AR/AP counterparty summaries

Added `ArApBook.counterparty_summary`, reporting original, open, and settled posting balances by canonical customer/vendor ID. Nonposting estimates and purchase orders are excluded; exact settlement lineage is reflected in the settled amount. Full verification passes 255 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 intercompany source uniqueness

Added one-to-one source-ID protection for intercompany entries so the same evidence cannot support multiple linked movements. Regression coverage verifies reused source IDs fail closed while reciprocal reconciliation remains available for distinct source records. Full verification passes 254 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 governmental source uniqueness

Added one-to-one source-ID protection for governmental fund activities so the same source evidence cannot be recorded in multiple activity rows. Regression coverage verifies reused source IDs fail closed. Full verification passes 253 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 inventory job-cost summary

Extended inventory with deterministic job summaries covering issued quantity, receipt cost, movement count, and source IDs using exact decimals. Jobs without inventory activity fail closed. Full verification passes 252 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 check lookup normalization

Normalized check-number lookup for status changes, reprints, and reprint history so all check controls use the canonical number retained at issuance. Regression coverage verifies trimmed lookup inputs. Full verification passes 251 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 governmental fund reconciliation boundary

Added `src/aera/government.py` with explicit governmental/proprietary/fiduciary fund types, modified-accrual policy for governmental funds, source-backed activities, and government-wide reconciliation checks. Unsupported fund types and unmatched conversions fail closed; this is a scoped boundary, not a claim of complete governmental accounting compliance. Full verification passes 251 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 inventory and job-cost boundary

Added `src/aera/inventory.py` with source-backed item records, receipt/issue movements, exact quantities and unit costs, job links, quantity-on-hand tracking, and negative-stock protection. Duplicate movement/source IDs and unknown items fail closed; this is a scoped inventory boundary, not a claim of complete costing or valuation policy coverage. Full verification passes 249 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 HOA assessment and reserve boundary

Added `src/aera/hoa.py` with source-backed owner records, assessments, owner balances, payment lineage, and reserve transfers. Duplicate sources, unknown owners, and overpayments fail closed; this is a scoped HOA control boundary rather than a claim of complete HOA statutory accounting. Full verification passes 247 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 nonprofit fund and donor boundary

Added `src/aera/funds.py` with source-backed restricted/unrestricted funds, donor-attributed donations, and controlled releases that preserve remaining balances and source lineage. Unknown restrictions, duplicate IDs/sources, and over-releases fail closed; this is an explicit scoped boundary, not a claim of complete nonprofit statutory accounting. Full verification passes 245 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 intercompany and consolidation boundary

Added `src/aera/group_accounting.py` with source-backed intercompany entries, reciprocal entity/currency/amount reconciliation, and consolidation of constituent account mappings with approved, source-attributed eliminations. Entity books are not mutated; unmatched or unapproved intercompany/consolidation data fails closed. Full verification passes 242 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 lease termination controls

Hardened lease lifecycle transitions so terminated leases cannot receive later payments or modifications. Regression coverage verifies post-termination mutations fail closed while termination history remains preserved. Full verification passes 239 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 payroll run identity normalization

Normalized payroll run, employee, rule, and correction IDs before duplicate detection and immutable record creation. Whitespace variants can no longer create separate payroll runs. Full verification passes 239 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 reconciliation finish idempotency

Made reconciliation completion idempotent: retrying `finish` for a statement now returns the existing result instead of appending duplicate permanent history. Regression coverage verifies stable results and one history record per statement. Full verification passes 238 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 draft identity normalization

Normalized draft IDs across save, read, and publish operations so whitespace variants cannot create separate draft lifetimes or bypass revision/retirement checks. Regression coverage verifies canonical IDs survive autosave lookup. Full verification passes 237 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 sales-tax rule identity

Added duplicate identity protection for sales-tax rules so the same jurisdiction/rule ID cannot be registered twice and create insertion-order-dependent effective selection. Regression coverage verifies normalized duplicate rule IDs fail closed. Full verification passes 236 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 matching candidate identity normalization

Normalized imported matching candidate IDs and rejected duplicate candidate identities, including whitespace variants. Ambiguous distinct matches remain available for review, while malformed or conflicting candidate identity data fails closed. Full verification passes 235 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 import decision uniqueness

Hardened review-only import decisions so each source row can receive only one explicit accept/reject decision. Repeated decisions now fail closed instead of creating contradictory review history. Full verification passes 234 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 import mapping identity normalization

Normalized saved import mapping names during lookup so trimmed and untrimmed caller input resolves the same review mapping. Regression coverage verifies remapping remains review-only and preserves row provenance under normalized names. Full verification passes 234 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 source-posting identity normalization

Normalized immutable `SourcePosting` account and source IDs at construction, ensuring report aggregation, drill-through, and exports use canonical identities from the source-record boundary. Empty identities fail closed. Full verification passes 234 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 report snapshot immutability

Hardened report snapshots by recursively freezing trial balance, income, cash-flow, balance-sheet, period-column, and general-ledger structures. Report values can no longer be mutated after generation, preserving reproducibility for exports and saved definitions. Full verification passes 233 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 sales-tax jurisdiction normalization

Normalized and validated sales-tax jurisdictions at calculation and filing boundaries so trimmed rule/nexus records are found consistently and filing duplicate detection uses one canonical key. Regression coverage verifies whitespace-normalized calculation and filing behavior. Full verification passes 232 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 loan payment integrity

Hardened loan payment allocation to reject zero-dollar payments, which previously could create no-op payment records when interest was zero. Fees, escrow, rates, and balances retain their existing exact-decimal rules. Full verification passes 231 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 permission identity normalization

Normalized validated `UserPermissions.user_id` values in the frozen authorization record so audit actors have one canonical identity. Regression coverage verifies whitespace-trimmed IDs are retained canonically. Full verification passes 230 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 close-control immutability

Hardened close checklists by normalizing checklist/task lookup keys and freezing task mappings in returned records. Completion now works consistently with trimmed identifiers, while callers cannot mutate checklist evidence outside the control book. Full verification passes 229 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 schedule entry identity normalization

Normalized prepaid/accrual schedule entry IDs before duplicate detection, preventing whitespace variants from bypassing duplicate-run protection. Regression coverage verifies canonical entry identity while preserving exact balance behavior. Full verification passes 228 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 counterparty identifier normalization

Normalized customer/vendor IDs at creation and W-9 lookup so whitespace variants share one canonical identity. Duplicate vendor creation and 1099 eligibility now behave consistently across trimmed and untrimmed inputs. Full verification passes 227 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 Taxora transfer input hardening

Hardened the Taxora transfer builder so malformed section containers and missing/blank Aera or engine version metadata fail with structured `TransferError` responses instead of leaking type errors or producing incomplete provenance. Full verification passes 226 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 report-definition immutability

Hardened saved report definitions and snapshots by recursively freezing filter mappings and sequences. Mutating either a saved definition or snapshot now fails instead of changing reproducibility inputs. Full verification passes 225 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 AR/AP identifier normalization

Normalized AR/AP document and counterparty IDs at creation so lookup, duplicate detection, settlement lineage, aging, and forecasting use one canonical identity. Regression coverage verifies whitespace-trimmed IDs can be settled and cannot be re-created under the same canonical key. Full verification passes 225 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 reconciliation duplicate-transaction control

Hardened statement reconciliation to reject duplicate transaction IDs within a statement, in addition to the existing global bank-source duplicate guard. This prevents repeated transaction rows from inflating calculated statement balances and retains explicit failure evidence. Full verification passes 224 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 bank-feed consent normalization

Normalized and validated bank-feed consent IDs at sync and comparison boundaries, matching the trimmed value retained by consent registration. Whitespace-normalized valid tokens now work consistently, while missing or non-string consent fails closed. Full verification passes 223 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 mileage provenance normalization

Fixed mileage source normalization so whitespace variants cannot bypass the actual-expense/mileage double-counting guard, and made trip source IDs fail closed unless they are nonempty strings. Regression coverage verifies both the normalized collision and invalid source evidence. Full verification passes 222 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 lease lifecycle evidence

Extended `LeaseBook` with source-backed payment schedule records, modification records, and one-time termination records. Dates must follow commencement, amounts are exact positive decimals, duplicate payment sources and repeated termination fail closed, and all lifecycle records retain source IDs and reasons. Full verification passes 221 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 employee lifecycle controls

Completed the payroll employee directory lifecycle by adding explicit `EmployeeBook.deactivate` and `get` operations with missing/already-inactive validation and regression coverage. Full verification passes 220 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 payroll control correction

Fixed `DirectDepositBook.deactivate` to update the direct-deposit record rather than referencing an unrelated employee collection, and added an explicit net-pay-not-above-gross invariant to payroll run records. Regression coverage now verifies deactivation and rejects invalid run totals. Full verification passes 220 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 check register controls

Added `src/aera/checks.py` with non-posting check records, unique numbering, positive-pay export records, explicit issued-to-cleared/void status changes, and actor/reason-attributed reprint history. Invalid amounts, duplicate numbers, unsupported transitions, and missing evidence fail closed. Full verification passes 219 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 budget run-rate forecasting

Added `BudgetBook.forecast`, a versioned budget run-rate projection from explicit actuals through an in-period as-of date. The result retains budget, actual-to-date, projected, and exact variance values per account plus the budget source and version; out-of-period forecast dates fail closed. Full verification passes 216 tests with one explicitly skipped native GnuCash gate because no configured native runtime is available.

## 2026-12-07 AR/AP due-date forecasting

Added `ArApBook.forecast`, which returns exact open posting balances due within an inclusive horizon grouped by counterparty. It excludes estimates, purchase orders, settled documents, and undated documents, and rejects invalid start dates or horizons. Focused AR/AP verification passes 12 tests; the native GnuCash acceptance gate remains explicitly skipped because no configured native runtime is available.

## 2026-12-07 non-UI platform implementation started

Added the shared provenance contract in `src/aera/provenance.py`: deterministic canonical JSON, SHA-256 content hashes, immutable source records, and explicit available/unavailable/not-applicable states with validation. Added four tests; the complete suite passes 98 tests with one explicitly skipped native GnuCash gate. The broader non-UI implementation plan is recorded in `docs/superpowers/specs/2026-12-07-core-accounting-platform-design.md` and `docs/superpowers/plans/2026-12-07-core-accounting-platform-plan.md`.

Added the first review-only import inbox in `src/aera/imports.py` for synthetic CSV sources. It retains source and row hashes, preserves row numbers and values, detects duplicate content under renamed files, and rejects malformed rows without creating a batch. Focused and full verification pass 101 tests with one explicitly skipped native GnuCash gate.

Extended the import inbox with explicit actor-attributed accept/reject row decisions. Decisions remain review records and do not post or mutate the authoritative ledger. Full verification passes 102 tests with one explicitly skipped native GnuCash gate.

Added `src/aera/taxora.py` as a strict draft adjustment boundary. It validates UUIDs, company linkage, source hashes, exact decimal journal values, dates, currencies and split structure; it records local approval only for `financial_book` proposals and refuses `tax_only` proposals from the posting route. Full verification passes 105 tests with one explicitly skipped native GnuCash gate. This is still not a complete Taxora round trip or native posting acceptance gate.

Added validated non-posting fixed-asset and mileage records in `src/aera/assets_mileage.py`. Assets enforce acquisition/service ordering, depreciation classification reasons, exact nonnegative cost and 0–100 business use; trips enforce stable IDs, supported units, purpose evidence, exact nonnegative distance, and reject reuse of an expense source for mileage. Full verification passes 108 tests with one explicitly skipped native GnuCash gate.

Added deterministic payroll calculation records in `src/aera/payroll.py`. Gross pay, deductions, employer liabilities, net pay, employee identity, pay date, and an explicit effective rule ID are retained as immutable exact-decimal data; deductions cannot exceed gross pay and missing rules fail closed. Full verification passes 111 tests with one explicitly skipped native GnuCash gate.

Added operational AR/AP records in `src/aera/ar_ap.py` for invoices, bills, credits, refunds, estimates, and purchase orders. Documents retain exact balances and settlement lineage, support partial/multiple payments, reject overpayment, and keep estimates/purchase orders explicitly nonposting. Full verification passes 114 tests with one explicitly skipped native GnuCash gate.

Added exact-decimal loan payment allocation in `src/aera/loans.py`. It retains annual-rate and frequency assumptions, separates interest from regular and extra principal, prevents principal overpayment and interest shortfalls, and records payment lineage. Full verification passes 116 tests with one explicitly skipped native GnuCash gate.

Added basis-aware source-backed report snapshots in `src/aera/reports.py`. Reports aggregate explicit trial-balance and income/expense source postings, retain generation and native book hash, enforce cash/accrual/tax basis selection, and reject mixed-basis inputs. Full verification passes 118 tests with one explicitly skipped native GnuCash gate.

Added deterministic CSV and escaped HTML report exports in `src/aera/report_exports.py`, carrying basis, generation, native book hash, and trial-balance data. Full verification passes 120 tests with one explicitly skipped native GnuCash gate; PDF/XLSX rendering remains unimplemented.

Added an authenticated encrypted backup envelope in `src/aera/backup_security.py` using AES-GCM with scrypt-derived keys, random salt/nonce, and company-bound associated data. Wrong passwords, wrong company context, truncation, and tampering fail closed. Full verification passes 123 tests with one explicitly skipped native GnuCash gate. Integration with `CompanyStore` rotation/restore commands remains outstanding.

Integrated encrypted backups with `CompanyStore.create_backup` and no-overwrite `CompanyStore.restore_backup`. Restore decrypts, validates the complete SQLite envelope before publication, preserves the existing file on collision, and cleans failed staging files. Full verification passes 124 tests with one explicitly skipped native GnuCash gate.

Added `src/aera/taxora_transfer.py` to build complete source-backed Taxora transfer envelopes with all required section states, explicit unavailable reasons, package/company identity, period/basis, generation, native payload hash, and version metadata. Full verification passes 126 tests with one explicitly skipped native GnuCash gate; schema-level and cross-record Taxora acceptance remain outstanding.

Integrated Taxora export into `CompanyService.export_taxora`, sourcing company identity, current generation, currency, native payload hash, and engine metadata from the live company snapshot. Full verification passes 127 tests with one explicitly skipped native GnuCash gate.

Added the `taxora-export` CLI command with structured JSON output, explicit package/tax-year/period/timestamp arguments, and cash/accrual/tax basis selection. Full verification passes 128 tests with one explicitly skipped native GnuCash gate.

Added `CompanyService.prepare_taxora_adjustment` to validate inbound financial-book proposals against the current company identity, generation, native payload hash, period locks, native accounts, and common journal validator. Tax-only proposals are refused from the ledger path; stale source conflicts remain explicit. Full verification passes 129 tests with one explicitly skipped native GnuCash gate.

Added `CompanyService.post_taxora_adjustment`, which requires local approval and routes validated financial-book proposals through the existing `CompanyService.post` boundary for generation checks, idempotency, audit, and native publication. Full verification passes 130 tests with one explicitly skipped native GnuCash gate.

Added explicit effective-dated sales-tax rules and calculations in `src/aera/sales_tax.py`. Rates are selected by jurisdiction/date, exact amounts are rounded to cents, exemptions require reasons, and missing rules fail closed. Full verification passes 133 tests with one explicitly skipped native GnuCash gate; statutory jurisdiction coverage remains intentionally unclaimed.

Hardened AR/AP settlement lineage so a payment source cannot be applied twice to different or repeated settlements. Full verification passes 134 tests with one explicitly skipped native GnuCash gate.

Added bank reconciliation records in `src/aera/reconciliation.py` with beginning/ending statement evidence, matched transaction/source IDs, duplicate bank-row rejection, exact balance calculation, and explicit reconciled/unreconciled results. Full verification passes 137 tests with one explicitly skipped native GnuCash gate.

Added content-addressed attachment metadata in `src/aera/attachments.py` for receipts, bills, checks, payroll records, and other supporting evidence. Attachments retain kind, name, transaction linkage, and SHA-256 hash while rejecting duplicate content. Full verification passes 139 tests with one explicitly skipped native GnuCash gate.

Added explicit role/action permissions in `src/aera/permissions.py` for viewing, import review, journal posting, period close, Taxora approval, backup creation/restoration, and permission management. Unknown actions deny by default; restore and permission management require admin. Full verification passes 141 tests with one explicitly skipped native GnuCash gate.

Added `BackupRotator` with atomic staged writes, newest-first listing, and bounded retention for encrypted backup envelopes. Full verification passes 142 tests with one explicitly skipped native GnuCash gate.

Added deterministic import matching candidates in `src/aera/matching.py`. Exact date/amount matches are returned for review, ambiguous matches remain multiple candidates, malformed rows fail closed, and no automatic posting occurs. Full verification passes 145 tests with one explicitly skipped native GnuCash gate.

Added a review-only QIF import adapter to `ImportInbox`, retaining transaction fields, source hash, row number, duplicate detection, and malformed/unterminated transaction rejection. Full verification passes 146 tests with one explicitly skipped native GnuCash gate.

Added a review-only OFX XML import adapter to `ImportInbox`, retaining FITID, posted date, amount, transaction type, name/memo fields, source hash, and row identity while rejecting malformed or incomplete transactions. Full verification passes 147 tests with one explicitly skipped native GnuCash gate.

Added saved report definitions and reproducibility snapshots in `src/aera/report_definitions.py`, retaining basis, period, filters, generation, and native book hash. Full verification passes 149 tests with one explicitly skipped native GnuCash gate.

## 2026-12-07 native gate recheck

The real native GnuCash acceptance test was rerun after the non-UI feature slices. It remains explicitly skipped because `AERA_GNUCASH_PYTHON` is unset and no configured native runtime is available in the current D: checkout. This is an external toolchain blocker, not passing evidence: real create/post/save/reopen and unchanged upstream build/binding tests remain unverified.

Added a review-only IIF tabular import adapter to `ImportInbox`, retaining transaction fields, source hash, row numbers, duplicate detection, and malformed/header validation. Full verification passes 150 tests with one explicitly skipped native GnuCash gate.

Added a distinct QBO import adapter using the OFX transaction structure while preserving `qbo` source identity, hashing, duplicate detection, and review-only behavior. Full verification passes 151 tests with one explicitly skipped native GnuCash gate.

Added a review-only XLSX first-sheet import adapter using the standard ZIP/XML workbook format, retaining typed text values, headers, row numbers, source hashes, duplicate detection, and malformed-row rejection. Full verification passes 152 tests with one explicitly skipped native GnuCash gate.

Extended asset records with explicit straight-line book depreciation in `AssetRegister.book_depreciation`, retaining useful life, service date, salvage value, total depreciation, and business-use depreciation. Full verification passes 153 tests with one explicitly skipped native GnuCash gate; tax depreciation remains separate and unsupported without supplied rules.

Extended mileage records with annual summaries by purpose and unit, total distance, and business-use percentage. Mixed units and empty vehicle/year ranges fail explicitly. Full verification passes 154 tests with one explicitly skipped native GnuCash gate.

Extended assets with explicit disposal calculations for date, proceeds, book basis, and gain/loss without silently posting a journal. Full verification passes 155 tests with one explicitly skipped native GnuCash gate.

Added safe company rename through `CompanyService` and `CompanyStore`, with native-text/name validation, optimistic generation checks, metadata-only atomic update, and `company.renamed` audit evidence. Full verification passes 156 tests with one explicitly skipped native GnuCash gate.

Added the `rename` CLI command with actor and expected-generation controls. Full verification passes 157 tests with one explicitly skipped native GnuCash gate.

Extended sales-tax records with filing history for jurisdiction, period, liability, payment, filed date, source ID, and paid/filed status. Duplicate periods and overpayments are rejected. Full verification passes 158 tests with one explicitly skipped native GnuCash gate.

Extended AR/AP with explicit credit application to matching counterparties and open invoices/bills. Credit and target balances/statuses update together, source IDs remain unique, and over-application is rejected. Full verification passes 159 tests with one explicitly skipped native GnuCash gate.

Added customer/vendor records in `src/aera/counterparties.py`, including vendor-only W-9 evidence, received dates, source IDs, and explicit 1099 eligibility. Full verification passes 161 tests with one explicitly skipped native GnuCash gate.

Extended payroll with immutable run records and correction/reversal references. Corrections create a new run linked to the original and cannot overwrite it. Full verification passes 162 tests with one explicitly skipped native GnuCash gate.

Integrated permissions with `CompanyService` mutation boundaries: posting requires `post_journal`, and company rename requires `manage_company`. Full verification passes 163 tests with one explicitly skipped native GnuCash gate.

## 2026-12-03 recovered candidate integration
Recovered A2 cumulative cycle 12 as commit `9ae2d889571f54d413dd3f9d6cefb779a897259c` from the pinned SlowBooks v2.32.0 parent. Synthetic verification passed 14 SQLite apply/unapply route tests and 5 Alembic migration upgrade/downgrade tests. A1 and A3 staging is preserved at `cab9ca10702ac2cb4e752f459777329c68c6a9b1`; the release candidate now merges A2 as `b741755` (`Integrate recovered A2 banking and payroll workflows`). Post-merge application compilation completed with the compiler process terminating normally; the release worktree remains lock-free and clean. Full acceptance remains open pending broader workflow verification.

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


## 2026-12-07 custom report periods continuation

Added optional inclusive custom start/end dates to report builds. Both bounds are required together and must form a valid date range; out-of-period source postings are excluded before all summaries and provenance detail are generated.

Verification: focused report tests passed (9); full discovery suite passed (213 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 sales-use tax classification continuation

Added explicit `sales`/`use` tax type validation and retention in tax results. Effective-date rules, nexus requirements, exemptions, rounding, and filing history remain unchanged and source-backed.

Verification: focused sales-tax tests passed (6); full discovery suite passed (212 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 vehicle actual-expense continuation

Added dated, exact-decimal actual vehicle-expense records with source IDs and categories. Annual actual-expense summaries remain separate from mileage summaries, and duplicate source IDs are rejected to prevent double deductions.

Verification: focused asset/mileage tests passed (9); full discovery suite passed (211 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 automatic import CLI continuation

Exposed automatic format recognition through `import-preview --format auto`. The CLI now reports the detected format while retaining review-only parsing, provenance hashes, and explicit format overrides.

Verification: manual auto-format CLI preview succeeded for a synthetic CSV; full discovery suite passed (210 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 import format recognition continuation

Added deterministic import-format recognition using supported file extensions and PDF/OFX signatures. Ambiguous or unsupported inputs fail explicitly; recognition does not bypass review-only parsing or posting controls.

Verification: focused import tests passed (15); full discovery suite passed (210 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 PDF import continuation

Added a review-only PDF import adapter using `pypdf` text extraction. Extracted rows retain page and line provenance, source content hashes, and duplicate-source protection; malformed or textless PDFs fail closed. The import-preview CLI now exposes `--format pdf`.

Verification: focused import tests passed (14); full discovery suite passed (209 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 payroll filing ID hardening

Hardened payroll filing identity normalization so whitespace variants cannot bypass duplicate filing-ID detection. The normalized ID is used consistently for lookup and storage.

Verification: focused payroll tests passed (7); full discovery suite passed (208 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 general-ledger export continuation

Propagated retained general-ledger source detail through CSV, HTML, XLSX, and PDF exports. Each exported ledger row includes source ID, posting date, account ID, and exact amount. An initial PDF assertion mismatch was corrected after inspecting the generated stream; the exporter now passes the corrected focused and full tests.

Verification: focused export tests passed (4); full discovery suite passed (208 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 typed AR/AP deposits continuation

Added explicit deposit settlement lineage to AR/AP. Deposits reuse guarded balance allocation, retain source and fee metadata, and are distinguishable from payments and refunds without creating posting side effects.

Verification: focused AR/AP tests passed (11); full discovery suite passed (208 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 budget immutability hardening

Hardened budget versions so their account amounts are exposed through an immutable mapping proxy, matching the frozen version record and preventing post-save mutation of historical planning data.

Verification: focused budget tests passed (2); full discovery suite passed (207 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 safe report ratios continuation

Added exact-decimal safe ratio calculations for report formulas. Nonfinite/nondecimal values and zero denominators fail closed, preventing silent infinities or fabricated percentage results.

Verification: focused report tests passed (8); full discovery suite passed (207 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 payroll direct-deposit continuation

Added consented direct-deposit destination records that retain only a destination token and source ID; no account or routing number is accepted or stored. Duplicate employee destinations and missing consent fail closed, and no payment is initiated.

Verification: focused payroll tests passed (7); full discovery suite passed (206 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 variable loan rates continuation

Added dated variable-rate assumptions to loan schedules. Rate changes retain effective dates, exact rates, and source IDs; payment allocation selects the latest effective assumption for the payment date while preserving the original rate and payment history.

Verification: focused loan tests passed (4); full discovery suite passed (205 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 close checklist normalization hardening

Hardened close-checklist validation so task names are normalized before uniqueness checks. Whitespace variants now fail closed instead of collapsing into a single task after validation.

Verification: focused accounting-control tests passed (2); full discovery suite passed (204 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 bank-feed comparison hardening continuation

Extended duplicate transaction-ID rejection to bank-feed discrepancy comparisons, preventing current comparison payloads from silently overwriting duplicate rows before added/deleted/changed classification.

Verification: focused bank-feed tests passed (6); full discovery suite passed (204 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 bank-feed duplicate validation continuation

Bank-feed sync now rejects duplicate stable transaction IDs within a single payload before hashing or recording the sync. This prevents silent overwrite and preserves deterministic source completeness.

Verification: focused bank-feed tests passed (5); full discovery suite passed (203 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 monthly-quarterly report columns continuation

Added deterministic monthly (`YYYY-MM`) and quarterly (`YYYY-Qn`) account columns to report snapshots alongside annual columns. All period groupings derive from validated source posting dates and preserve the existing basis and provenance controls.

Verification: focused report tests passed (7); full discovery suite passed (202 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 import reversal continuation

Added actor-attributed import-batch reversal records. Reversal requests link to the immutable source hash, receive stable sequence numbers, and preserve original batches/rows and prior review decisions for audit.

Verification: focused import tests passed (13); full discovery suite passed (201 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 prepaid-accrual schedules continuation

Added exact-decimal prepaid/accrual schedules with opening balances, additions, releases, reversals, source IDs, immutable entries, duplicate-entry protection, and release-over-balance rejection. The schedule is operational evidence only and does not bypass the native posting boundary.

Verification: focused schedule tests passed (2); full discovery suite passed (200 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 close checklist continuation

Added reviewable close-checklist controls with period end, owner, unique required tasks, and explicit completion status. Completing a checklist task never closes a ledger period; all tasks must be complete before the checklist itself is marked complete.

Verification: focused accounting-control tests passed (2); full discovery suite passed (198 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 lease policy continuation

Added explicit lease-policy records with commencement dates and source evidence. Supported treatment requires an approved policy ID; unsupported treatment is recorded as unavailable only with a reason, preventing silent lease accounting assumptions.

Verification: focused lease tests passed (2); full discovery suite passed (196 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 bank-feed discrepancy continuation

Added consent-checked comparison of a prior bank-feed sync against newly received transactions. The review result deterministically identifies added, deleted, and changed stable transaction IDs without mutating the prior sync or posting any activity.

Verification: focused bank-feed tests passed (4); full discovery suite passed (194 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 bank-feed consent continuation

Added explicit provider/account consent records to bank-feed synchronization. A sync now requires a matching consent ID before any transaction content is accepted; repeat-sync idempotency and changed-content collision protection remain enforced.

Verification: focused bank-feed tests passed (3); full discovery suite passed (193 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 attachment authorization continuation

Added explicit attachment permissions. Viewing attachments is a defined role action, and adding attachment metadata/content can be authorized for bookkeepers, accountants, and admins while viewers fail closed. Existing content hashing and duplicate rejection remain unchanged.

Verification: focused attachment/permission tests passed (5); full discovery suite passed (192 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 reconciliation history continuation

Reconciliation results are now retained as permanent immutable history records. Finishing a statement still reports the same calculated/expected ending balance and difference, while the book exposes prior outcomes for audit and reporting.

Verification: focused reconciliation tests passed (5); full discovery suite passed (191 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 bank-feed idempotency continuation

Added a provider-neutral, review-only bank-feed sync inbox. Syncs retain provider/account/sync identity and a canonical transaction hash; identical retries return the original record, while changed content under a reused sync ID fails closed. No feed record posts to the ledger.

Verification: focused bank-feed tests passed (2); full discovery suite passed (190 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 payroll employee records continuation

Added a validated employee directory for payroll. Employee records retain stable IDs, names, active/inactive status, and source evidence; deactivation replaces the immutable record rather than deleting history.

Verification: focused payroll tests passed (6); full discovery suite passed (188 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 mileage odometer continuation

Added optional paired odometer readings to mileage trips. Readings retain exact source values, require both start and end when used, and reject decreasing odometers; existing distance/purpose and duplicate-deduction protections remain unchanged.

Verification: focused asset/mileage tests passed (8); full discovery suite passed (187 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 typed AR/AP refunds continuation

Added explicit refund settlement lineage to AR/AP. Refunds reuse the guarded payment allocation path, retain their source ID and fee, reduce the balance once, and are returned as settlement type `refund`; duplicate sources and overpayments remain rejected.

Verification: focused AR/AP tests passed (10); full discovery suite passed (186 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 annual report columns continuation

Added deterministic annual columns to report snapshots, grouping source postings by posting year and account while preserving basis validation and general-ledger provenance. Years are derived from explicit source posting dates; no missing date or inferred period is accepted.

Verification: focused report/export tests passed (10); full discovery suite passed (185 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 saved import mappings continuation

Added validated reusable import mappings and explicit remapped review batches. Mapping application preserves source batch identity and original row numbers while hashing the remapped row values; missing fields fail closed and no posting side effect occurs.

Verification: focused import tests passed (12); full discovery suite passed (184 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 atomic AR/AP batches continuation

Added atomic batch document creation for AR/AP. Batch rows are validated through the same document rules; any malformed or unsupported row rolls back all documents created by that batch, preventing partial operational state.

Verification: focused AR/AP tests passed (9); full discovery suite passed (183 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 AR/AP review notes continuation

Added actor-attributed AR/AP review notes with stable per-document sequence numbers. Notes are returned as copies, remain separate from settlement state, and cannot alter balances or authorize posting.

Verification: focused AR/AP tests passed (8); full discovery suite passed (182 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 customer-vendor directory continuation

Added deterministic customer/vendor directory listing and eligible-1099 vendor filtering. Results are sorted by case-insensitive name and stable ID; invalid kind filters fail closed. W-9 evidence and eligibility rules remain source-backed and vendor-only.

Verification: focused counterparty tests passed (3); full discovery suite passed (181 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 versioned budgets continuation

Added a source-backed `BudgetBook` with immutable numbered versions, exact-decimal account budgets, period validation, and actual-versus-budget variance results. Every version retains its source ID; invalid periods, identifiers, and numeric values fail closed. This is a planning record and does not create ledger postings.

Verification: focused budget tests passed (2); full discovery suite passed (180 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 saved report grouping continuation

Extended saved report definitions and reproducibility snapshots with validated grouping dimensions for customer, vendor, project, location, department, class, and fund. Unsupported or duplicate dimensions fail closed; existing filters, basis, period, generation, and book-hash identity remain preserved.

Verification: focused report-definition tests passed (3); full discovery suite passed (178 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 general-ledger drill-through continuation

Added source-backed general-ledger detail to report snapshots. Each retained row includes account identity/type, exact amount, posting date, source ID, and reporting basis, enabling summary-to-source drill-through without maintaining a second ledger.

Verification: focused report tests passed (5); full discovery suite passed (177 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 balance-sheet export continuation

Propagated balance-sheet summaries through CSV, HTML, XLSX, and PDF exports. Exported reports now retain the same asset/liability/equity account-level values as the report snapshot, alongside cash-flow, trial-balance, and provenance sections.

Verification: focused report-export tests passed (4); full discovery suite passed (176 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 balance-sheet reporting continuation

Added a balance-sheet summary to report snapshots, grouping explicitly classified ASSET, LIABILITY, and EQUITY postings by account ID while retaining exact amounts and basis/snapshot provenance. Income and unclassified accounts remain outside the balance-sheet view.

Verification: focused report/export tests passed (8); full discovery suite passed (176 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 cash-flow export continuation

Propagated report cash-flow summaries through CSV, HTML, XLSX, and PDF exports. Exported reports now retain the same explicitly classified operating/investing/financing values present in the in-memory report snapshot, alongside existing provenance and trial-balance data.

Verification: focused report-export tests passed (4); full discovery suite passed (175 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 statement completeness continuation

Added reconciliation statement-completeness checks against an explicit expected source-ID set. Results distinguish missing statement rows from balance differences and report expected, matched, and missing counts without posting or inferring transactions.

Verification: focused reconciliation tests passed (4); full discovery suite passed (175 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 cash-flow reporting continuation

Added an explicit cash-flow classification to source postings and a deterministic cash-flow summary on report snapshots. Only rows explicitly classified as operating, investing, or financing contribute; unknown classifications fail closed, avoiding inferred cash treatment from account names alone.

Verification: focused report/export tests passed (7); full discovery suite passed (174 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 sales-tax nexus continuation

Added explicit effective-dated sales-tax nexus evidence. Calculations can require nexus and fail closed when no evidence source is effective for the calculation date; existing rule-only calculations remain backward compatible, and nexus records retain their source IDs.

Verification: focused sales-tax tests passed (5); full discovery suite passed (173 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 fixed-asset evidence continuation

Added fixed-asset improvement records and year/jurisdiction-specific tax attributes. Improvements retain placement dates, exact costs, stable IDs, and source evidence; tax attributes retain method, basis, jurisdiction, year, and source evidence separately from book depreciation. Duplicate identities and unsupported asset references fail closed.

Verification: focused asset/mileage tests passed (7); full discovery suite passed (172 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 payroll filing evidence continuation

Added immutable payroll filing records for the planned federal/statutory form set (W-2, W-3, W-4, W-9, 1099, 1096, 940, 941, and 944). Filing preparation requires an explicit effective rule for supported output; unsupported jurisdictions or missing authoritative fixtures are recorded as `unavailable` only with a reason, preventing fabricated tax treatment.

Verification: focused payroll tests passed (5); full discovery suite passed (171 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 loan allocation continuation

Hardened loan payment allocation with duplicate payment-ID protection and explicit fee/escrow retention. Payments now require their amount to cover interest, fee, and escrow before principal is calculated; immutable payment records retain all five allocation components and extra principal remains explicit.

Verification: focused loan tests passed (3); full discovery suite passed (170 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 AR/AP settlement fees continuation

Added exact-decimal settlement fee capture to AR/AP payments. A fee is validated as nonnegative, retained against the payment source, and exposed through immutable settlement snapshots while the document balance is reduced only by the principal payment amount. Duplicate source protection and existing partial/multiple payment behavior remain unchanged.

Verification: focused AR/AP tests passed (7); full discovery suite passed (169 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 clipboard import continuation

Added a review-only clipboard import adapter that reuses strict CSV row parsing while assigning a distinct `clipboard` provenance source type. The import-preview CLI now exposes clipboard input alongside the existing file formats; no clipboard row can post without later explicit review and the common posting boundary.

Verification: focused import tests passed (11); full discovery suite passed (168 tests, 1 native integration skipped); `git diff --check` passed. A stray temporary PDF generated by an earlier verification command was removed from the repository before this change. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 PDF report export continuation

Added a deterministic single-page PDF report export using the standard library, with report basis, generation, native book hash, and sorted trial-balance rows. The generated document includes a valid catalog/pages/font/content structure and stable cross-reference offsets. Added byte-level content tests and validated a generated file with Poppler `pdfinfo` as a one-page letter PDF.

Verification: report-export tests passed (4); full discovery suite passed (167 tests, 1 native integration skipped); `pdfinfo` parsed the generated PDF successfully; `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 XLSX report export continuation

Added a deterministic minimal XLSX report export containing report basis, generation, native book hash, and sorted trial-balance rows. The workbook is generated with standard-library ZIP/XML primitives, fixed ZIP timestamps, escaped inline strings, and no external spreadsheet dependency. Added an archive-level export test that reads the worksheet and checks provenance and values.

Verification: report-export tests passed (3); full discovery suite passed (166 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-07 AR/AP aging continuation

Added due-date-aware AR/AP aging analysis. Posting documents with positive open balances are grouped into current, 1-30, 31-60, 61-90, and over-90-day buckets as of an explicit date; each entry retains document ID, counterparty ID, kind, balance, and due date. Undated, non-posting, and fully settled documents are excluded. Existing document creation remains backward compatible because due dates are optional.

Verification: focused AR/AP tests passed (6); full discovery suite passed (164 tests, 1 native integration skipped); `git diff --check` passed. Native integration remains explicitly unverified because the configured GnuCash runtime/build gate is unavailable in this checkout.

## 2026-12-01 draft recovery continuation

Date: 2026-12-01 (America/Chicago). Base: 314d20a4bc537608112f3b1ffacbf6ae7ba8c4b3. Work isolated on dev/draft-recovery-20261201; existing worktrees and recovery data retained. This is an M03 increment; all complete product milestone gates remain open.

Implemented CompanyStore.list_drafts and the draft-list CLI command. Users can discover saved incomplete drafts after restarting, retrieve content with draft-show and continue with the existing revision checks. Pages contain only ID/revision/update time, default to 100 rows, reject invalid exact-integer bounds before file access, and sort newest timestamps first with draft-ID tie breaking. Pages reflect current data; concurrent autosaves can reorder them. Consumed drafts stay excluded and retired. No accounting, schema, posting, approval or durability policy changed.

Verification: unchanged validator/draft-memory baseline 19 passed; expected missing-feature red run observed; focused green 27 passed. The full project discovery suite then ran 94 tests: 93 passed, 1 skipped, zero failures/errors. All fourteen previously unrun CompanyWorkflowTests passed. Eight new memory/CLI tests and one real-disk fresh-process recovery test passed. Full test groups, durations, source SHA-256 values and retained log hashes are in evidence/draft-recovery-verification.json. Native integration remains explicitly unverified; envelope/workflow fixtures contain synthetic opaque bytes or controlled native-API doubles, not a verified GnuCash book.

The first full run completed 94 test methods (93 passed, one native skip), but StorageTests.tearDownClass failed with Windows file-in-use error 32. Five manual SQLite connections in the existing test fixture used transaction contexts without resource closure. They now use contextlib.closing alongside the same transaction contexts. The complete suite was rerun after that fix. Original failed-run evidence was retained; its generic passed counter had incorrectly subtracted the class cleanup error from method passes, which the final verification record corrects. No test assertion or production durability setting was weakened.

Native continuation: cached GnuCash 5.17 and MSYS2 archive hashes were reverified. The existing GnuCash tree contains only 95 of 2,387 expected release-file paths, with 2,292 missing; the first compared file also has CRLF conversion. The original tree was preserved. Separate bounded extraction samples remain incomplete: Windows tar verified 14/16 files before its timeout; a four-worker Python sample verified 9/16 and also had two unresolved path-preflight errors. The latter ran alongside disk regressions and is an inconclusive throughput comparison. Evidence/paths/limitations are in evidence/gnucash/continuation-20261201.json. No complete source-readiness, compiler/toolchain, configure/build, upstream-test, installation, Python-binding or native-accounting gate is accepted.

Build environment: P: is exFAT. [MSYS2 installation guidance](https://www.msys2.org/docs/installer/#what-are-the-installation-folder-recommendations) recommends a short ASCII-only path on NTFS and warns that tools may not work correctly outside those recommendations. This is a compatibility concern; it does not establish the cause of the observed I/O latency.

Remaining blockers: complete verified native extraction/build/tests; real native create/post/save/reopen; crash/power-loss recovery; company encryption and backups; authenticated permissions and safe multi-user service; desktop/online/mobile UI and the remaining product milestones. P: I/O latency remains variable and its cause is not established. No filesystem repair/remount, C: toolchain install or deletion of required recovery files was performed.

Exact changed files: src/aera/storage.py; src/aera/cli.py; tests/test_draft_recovery.py; tests/test_storage.py; COMPANY_WORKFLOW.md; docs/plans/draft-recovery-20261201.md; evidence/gnucash/continuation-20261201.json; evidence/draft-recovery-verification.json; PROGRESS.md.

## 2026-12-09 migrated native-interpreter default

Changed the CLI's default GnuCash Python path from a hard-coded P: location to the checkout-relative `.runtime/native-clean/toolchains/msys64/ucrt64/bin/python.exe` location used by the migrated D: checkout. The existing `AERA_GNUCASH_PYTHON` override remains available. Added a regression test for the checkout-relative default.

Verification: the regression test passed; the selected interpreter reported Python 3.14.10; the full suite passed (691 tests, 1 native integration skipped); `git diff --check` passed. This resolves runtime-path discovery for this checkout only; native GnuCash build, bindings and real-ledger acceptance remain open.

## 2026-12-09 native-backed accrual report bridge

Added a report provider that builds Aera report snapshots from verified native transaction/split details, retains transaction and split provenance, maps ordinary native account types, excludes the structural ROOT account, and enforces the book's decimal currency precision. The MCP server now uses this provider by default while still allowing explicit provider injection. Cash and tax bases fail explicitly because settlement and tax-adjustment lineage is not yet available; this slice does not wire MCP transport into the desktop/CLI or satisfy the native GnuCash acceptance gate.

Verification: 8 focused native-report/MCP tests passed; full discovery suite passed (696 tests, 1 native integration skipped); native runtime interpreter launch, compile checks and `git diff --check` passed. Synthetic native-engine doubles verify report math and tool wiring; real GnuCash report output remains unverified until the native build/bindings gate is recovered.

## 2026-12-09 native acceptance probe and toolchain blocker

Ran an isolated synthetic company-create/native-inspect probe through the migrated checkout-relative interpreter. Creation stopped before any company file was published because the required GnuCash Python binding is unavailable. The generated wrapper package imports `gnucash_core_c`, but the compiled extension is absent from the build tree. The existing configure record identifies the upstream CMake failure: Guile prefix discovery failed and its regex handling then emitted a CMake argument error. Re-running `guile.exe --version` with the build runner's isolated UCRT64 and MSYS paths exited `-1073740791` without output. The native source hash remains pinned and verified; no source files were patched and no acceptance status was advanced. Native build, upstream tests, install, bindings, and real create/post/save/reopen remain open.

## 2026-12-09 local read-only MCP CLI

Added `aera mcp-serve <company>` as a local stdio MCP entry point. It binds a viewer identity to the current local user and selected company, uses environment-based company password input for encrypted files, and never posts or changes permissions. Documented host setup boundaries and kept Ollama invocation, OpenClaw/Project Atlas configuration, durable identities and remote authentication open. Updated INT-006's partial implementation note; it remains unaccepted because the native binding is unavailable and end-to-end user workflow evidence is outstanding.

Verification: focused CLI/MCP/native-report tests passed (10); full suite passed (697 tests, 1 native integration skipped); command dispatch was verified with a mock MCP server and the bound viewer/company identity was asserted; `git diff --check` passed. The actual stdio client handshake and native data access were not verified in this environment.

## 2026-12-09 viewer proposal validation permission

Added a distinct company-scoped `prepare_proposals` permission for non-mutating journal validation and switched the MCP proposal tool to use it. Viewer agents can now prepare validated proposals without gaining journal-posting authority; the output remains human-approval-gated and does not mutate company generation. This corrects the previous mismatch between the local MCP command's viewer role and its documented proposal tool.

Verification: focused permission/MCP/CLI tests passed (16); full suite passed (698 tests, 1 native integration skipped); `git diff --check` passed.

## 2026-12-09 OpenClaw stdio setup guide

Added a concrete OpenClaw Gateway registration command and `doctor --probe` step for Aera's local stdio MCP server, and linked the current OpenClaw MCP connection guide. Updated INT-006 to distinguish this setup documentation from the still-unavailable native runtime and unfinished Ollama/Project Atlas integrations. No OpenClaw configuration was written on the user's machine; the native probe remains blocked by the missing GnuCash binding.

## 2026-12-09 scheduled bank-feed retry backoff

Changed failed scheduled feed runs from immediate reattempts to exponential retry starting at one minute, capped by the schedule interval. Retry state and next attempt are visible in schedule/run records; success resets the failure count, consent revocation still disables the schedule, and provider exception text remains redacted. Scheduling is still in-memory and requires a supervised host worker.

Verification: all 4 scheduler tests passed, including two consecutive failures, increasing retry delays, no early retry, eventual success and reset; full suite passed (698 tests, 1 native integration skipped); `git diff --check` passed.

## 2026-12-09 inventory lot and expiry tracking

Added an opt-in lot-tracked inventory item mode. Receipts retain lot, expiry and movement-date evidence; issues must select a received, unexpired lot and cannot exceed that lot's available quantity. Lot-specific issues consume the matching FIFO cost layers. `lot_trace` returns an as-of quantity, expiry status, movement IDs and source IDs for recall research. Batch rollback restores lot balances and traceability state. This is a workpaper slice; serial tracking, cycle/physical counts, durable persistence and native inventory/COGS posting remain open.

Verification: inventory and bank scheduler focus passed (23 tests); full suite passed (702 tests, 1 native integration skipped); compileall and `git diff --check` passed.

## 2026-12-09 inventory serial tracking

Added opt-in serial tracking alongside lot tracking. Serialized movements require a dated whole-unit quantity with one unique serial per unit; serials cannot be received twice or issued unless currently on hand. As-of serial traces retain receipt/issue movement and source lineage and link serials to lot expiry when both modes are enabled. Valuation and job cost consume the exact serial-specific receipt cost; batch rollback restores the serial registry. This remains a partial **INV-003** slice: cycle/physical counts, durable persistence, and native inventory/COGS posting remain open.

Verification: inventory suite passes (23 tests); full discovery passes (706 tests, 1 native GnuCash integration check skipped); `compileall` and `git diff --check` pass. The skipped native check remains an external toolchain gate documented above.

## 2026-12-09 dated physical inventory counts

Added count sessions that capture a dated expected quantity and movement snapshot, reject counts made stale by later inventory movements, and retain immutable count history. Completion records the observed quantity and variance, then posts any adjustment through source-linked receipt/issue movements; surplus requires a unit cost. Serial counts compare observed serial identities, and lot counts preserve lot expiry and lot-specific valuation. This advances **INV-003** partially; warehouse-wide scheduling, review/approval workflow, durable persistence and native inventory posting remain open.

Verification: inventory suite passes (27 tests); full discovery passes (710 tests, 1 native GnuCash integration check skipped); `compileall` and `git diff --check` pass. Native persistence and posting acceptance remain open.

Follow-up review prevents overlapping open count sessions from sharing an unchanged snapshot. Verification after this guard: inventory suite passes (28 tests); full discovery passes (711 tests, 1 native GnuCash integration check skipped); `compileall` and `git diff --check` pass.

## 2026-12-09 sourced sales-tax filing calendars

Added optional effective-dated filing deadline rules by jurisdiction for monthly, quarterly and annual periods. Each calendar rule requires a unique source ID and explicitly defines month offset, due day or month-end, and whether weekend deadlines roll forward; no state or national defaults are presumed. Filing reports/packages include the applicable deadline and source, and recorded filings retain the verified due date; mismatched or unsourced dates fail closed. Weekend handling does not include holidays. Official e-file/e-pay integrations, tax-code/customer exemption coverage, durable persistence and native ledger tie-out remain open (**TAX-001**, **M17.03–M17.05** partial).

Verification: sales-tax suite passes (25 tests); full discovery passes (715 tests, 1 native GnuCash integration check skipped); `compileall` and `git diff --check` pass.

## 2026-12-10 tax-basis reporting gate investigation

M10.05 remains open. Taxora tax-only proposals are deliberately excluded from financial-book journal posting, but Aera currently has no durable tax-overlay store, approval/history flow, or report builder that applies dated tax-only adjustments independently and reconciles them against native book basis. The safe implementation must preserve that separation while adding explicit effective dates, account mappings, versioned source packages and reproducible report evidence.

M11.02 remains open for native reporting. `ReportEngine` can filter and group arbitrary string dimensions supplied on `SourcePosting`, but `build_native_report` does not populate any dimensions: native split details expose no project/customer/location/class/fund fields and no durable dimension-to-journal mapping store currently exists. Existing abstract report-engine capability is insufficient evidence for native reports.

M11.05 is partial. `OverheadAllocationBook` implements reviewed pools and observations, versioned labor-hours/units/revenue/project-usage drivers, deterministic cent allocation reconciled to the source pool, reversals and balanced posting commands. The book is memory-only and current tests stop at synthetic `BookView` validation; durable reopen plus native posting and profitability reconciliation for hourly, item, job and customer targets remain open.

M12.01 is partial. CSV, HTML, XLSX and PDF are generated from one immutable report snapshot, and the deterministic ZIP package manifest records its basis, period, generation and book hash while SHA-256 digests bind each member. The verifier checks package integrity, but there is no parser/round-trip comparison that independently reconciles every exported statement total and source row back to the saved snapshot.

M12.02 is partial. New export regression coverage round-trips Unicode, delimiters, quotes and embedded newlines through CSV and checks HTML/XLSX markup escaping. PDF currently replaces non-ASCII text with `?`, so Unicode consistency across all report formats is not yet satisfied.

M12.04 is partial: `PlanningBook` customer profitability/vendor-spend inputs are now durable, but versioned budget/forecast comparison is still missing. M12.06 is partial: goal definitions and revisions are now durable; evaluation remains source-linked to report rows and separately supplied dated cash observations and does not integrate forecasts.

M12.03 remains open: report package notes appear only in the manifest, with no cover/notes page or statement footnote model and no source-linked reproducibility fixture.

M12.05 is partial: `PlanningBook.add_benchmark` requires a source, observation date, unit and comparability limits and enforces unique IDs/source identities. Benchmark records now reopen from company-keyed SQLite snapshots; report presentation/audit remains open.

## 2026-12-10 durable planning snapshots and LedgerDesk feature cross-check

Planning entries, industry benchmarks, and versioned profit/cash/ROI goal definitions now persist in company-keyed SQLite snapshots. Canonical JSON payloads carry SHA-256 integrity checks; writes use `BEGIN IMMEDIATE` and optimistic revisions, so stale writers and edited payloads fail closed. Mutation state rolls back in memory when persistence fails. Reopen tests cover planning inputs, benchmark provenance, goal revisions, tampering and stale writers. Focused planning suite: 16 passed. Implementation commit `79d949e`.

LedgerDesk's published feature catalog was reviewed as an additional workflow reference (https://ledgerdesk.novascriptum.com/features/). Its feature families map to Aera's existing register: inventory/assemblies to INV-001–INV-007; staged progress invoicing and job profitability to AR-002/JOB-001–JOB-003; receiving-before-bill and vendor payment discounts to AP-001/AP-003; bank reconciliation undo and loan schedules to BANK-003/OPS-001; manual payroll worksheets and payroll imports to PAY-001/PAY-002/PAY-005/PAY-007; accountant copies, audit history and reclassification to QB-002/CORE-002; Verify/Rebuild and recovery to SB-004/M03/M23; roles and lockout to SB-003/QB-001; form/check layout printing to AR-005/BANK-005/M18. This is product behavior research only; no LedgerDesk source code was copied. Those workflows remain acceptance work wherever the relevant gate is open.

M15.01 and M15.02 are accepted with 23 focused tests. Mileage records validate trip dates, odometer deltas, distance units, all four use categories and source uniqueness. Independent annual fixture totals verify 160.9344 km business of 289.68192 km overall = 55.56%; the mileage deduction converts 160.9344 km to 100 miles and calculates $67.00 at a $0.67/mile rate. The kilometer bug was fixed by adding unit-neutral distance fields and converting before applying the mileage rate; mile-based legacy keys remain available for compatibility. M15.03 remains partial because expense source IDs are not matched to durable receipts and complete double-deduction evidence.

M17.05 advances partially: sales tax activities now accept an optional explicit location ID; `location_sales_report` reports total, taxable and exempt sales, estimated seller-collected tax and marketplace-assessed tax by location, with activity/source drill-through. Fully assigned location totals are reconciled to the jurisdiction filing summary; missing locations are reported and filing packages visibly mark the report incomplete instead of guessing. Sales-tax suite: 36 passed. The underlying sales-tax book remains in-memory and official jurisdiction/return coverage and native ledger tie-out remain open.

Payroll and statutory review: `tests.test_payroll` passes (60 tests). Aera includes employee and tokenized direct-deposit records, earnings/deductions, tax-rule calculators, approval-gated payroll runs, payments/liabilities, correction lineage, 940/941/944 draft workpapers, and jurisdiction-period withholding/unemployment builders. M16.01–M16.04 and M17.01–M17.04 remain partial because payroll and tax books are memory-only, native payroll journals/checks/deposit execution are incomplete, and required official dated jurisdiction/form fixtures and full authoritative coverage are not yet evidenced. These functions remain draft/workpaper tooling, not completed filing workflows.

M18.03 accepted against implementation commit `734c783`: `EncryptedAttachmentStore` supports multiple transaction-linked attachments, company-scoped permissions, stable SHA-256, encrypted fresh reopen, tamper rejection and authorized export; focused suite passed (21 tests). M18.01 and M18.02 remain partial (no configurable print/alignment flow or durable check register/bank reconciliation). M18.04 is partial: attachment access/reopen/export are verified, but complete company backup/restore source-link preservation is not.

M19 review: inventory/purchase receipt/job costing, HOA, nonprofit funds, government funds and group accounting domain suites passed (88 tests). Implemented behaviors include durable FIFO inventory and purchase receipt journals/GRNI clearing; source-linked job estimates/cost codes; HOA owner assessments/payments/reserves; restricted fund donations/releases; governmental fund-basis conversion reconciliation; reciprocal intercompany matching; and approved consolidation eliminations/reversals. M19.01–M19.06 remain partial because industry/group books lack complete native ledger connection, native item-sale/COGS recognition, durable persistence across all subledgers, and native multi-company consolidation evidence. Existing summaries over native reports also await the missing journal dimension bridge.

M20 review: Taxora transfer/proposal/company suites passed (49 tests). M20.01 is accepted: transfer envelopes validate exact IDs, schema version, period, basis, currency, section schema, generation and native payload hash (implementation commits `3e5e45a`, `f940e59`). M20.02–M20.06 remain partial: supplied transfer sections are not comprehensively recomputed against native transactions/accounts/mappings; sections default unavailable without user-provided inputs; approvals are memory-only; and tax-only adjustments correctly cannot enter the book journal but have no separate overlay report/storage. Financial adjustments continue to use the common CompanyService boundary.

M21 review: agent/CLI/permission suites passed (18 tests). M21.04 is accepted against implementation commit `748bc2d`: local MCP binds one user/company, provides read/report/journal-validation only, applies role/company scope, requires human posting and does not mutate financial state. M21.01–M21.03 and M21.05 remain partial/open: there is no end-to-end offline acceptance run, complete OCR/category/research/forecast evidence pipeline, adversarial coverage across every AI output, or live Ollama/Project Atlas integration. OpenClaw registration instructions and the local server exist, but external credentials/client fallback are not verified.

M22 review: storage/draft/permission/bank-feed regression group passed 106 tests. M22.02 is accepted against storage commit `7368f7e`: company writes serialize through SQLite `BEGIN IMMEDIATE`, optimistic generation/revision checks and scoped role authorization. M22.03 is partial: durable drafts and retry/recovery are tested, but there is no client offline conflict/replay acceptance. M22.04 is partial: consent-scoped feed scheduling, persistent feed records and exponential retry exist, but scheduler state is in-memory with no supervised server worker/restart recovery. M22.01 remains open until web/Android clients exist.

M23 review: M23.02 is partial because encrypted backup/restore validates before publication and preserves existing data on failure/collision, but application upgrade/rollback and version migration are absent. M23.04 has partial source/notice inventory and focused redaction evidence but no single current release audit. M23.01 and M23.03 lack signed distribution and retained accessibility/performance/stress evidence; M23.05 remains open pending the financial/security/release gates. The backend checklist is not complete.

## 2026-12-10 durable overhead allocation workpapers

`OverheadAllocationBook` now supports company-keyed durable snapshots for reviewed overhead pools, dated observations, versioned allocation drivers, allocation runs and reversals. Snapshot writes use the integrity-checked SQLite planning store and optimistic revisions; stale writers fail without leaving mutated in-memory state. Reopened books retain enough allocation and source evidence to rebuild the balanced posting command. `allocation_rates` calculates each target's allocated overhead per reviewed driver unit to four decimal places. The focused planning suite passes 19 tests; full discovery passes 877 tests with 13 skipped. Implementation commits `a8a1cc5` and `d676e4e`. M11.05 remains partial: native posting/tie-out and source-linked profitability rollups per hour, item, job and customer are not complete.

## 2026-12-10 PDF Western European text

PDF reports now use WinAnsi encoding and preserve common Western European characters through CP1252, instead of replacing every non-ASCII character. Regression coverage verifies accented account and source text; export suite passes 15 tests and full discovery passes 877 tests with 13 skipped. Implementation commit `7d8ee1a`. Full Unicode support for scripts outside WinAnsi remains open for M12.02.

## 2026-12-10 reproducible financial report package

Report packages now produce a paginated PDF with a cover page, review notes and source-linked statement footnotes. Footnotes must identify a source row in the immutable report snapshot. `verify_package_matches_report` validates generation/hash/period/basis, confirms footnote source links, and compares the deterministic package with a complete regeneration from that snapshot. PDF extraction confirms cover and note text. This accepts M12.03; M12.01 still lacks independent semantic parsing and comparison of every exported statement row/value. Focused export suite passes 17 tests; full discovery passes 879 tests with 13 skipped. Implementation commit `14be55c`.

## 2026-12-10 durable budget versions

`BudgetBook` now stores company-keyed version histories in integrity-checked SQLite snapshots with optimistic concurrency. Each update, including multi-budget batches, is atomic; reopened versions still support exact comparisons and run-rate forecast calculations. Regression tests cover reopen, forecast/comparison, stale-writer rejection and batch rollback. Budget suite passes 14 tests; full discovery passes 882 tests with 13 skipped. Implementation commit `5204386`. M12.04 remains partial because customer/vendor-specific forecast histories are not combined with budget versions in a unified comparison workflow.

## 2026-12-10 AR/AP cash-basis source lineage

Durable AR/AP native posting receipts now preserve the posting date, currency, native transaction ID, and each validated account/value/memo split, in addition to the command and request hashes. Reopen validation checks split shape, canonical date and exact balance. This makes posted invoice/bill/payment splits available as source evidence for future cash-event allocations; it does not yet map partial settlements, credits, prepayments, schedules or inventory COGS to cash recognition. Cash basis remains rejected. Full discovery passes 882 tests with 13 skipped. Implementation commit `b790ce6`.

## 2026-12-10 cash/accrual reporting gate investigation

M10.03 remains open. At this investigation point, AR/AP lacked account-level cash allocation and schedule receipts were not attached to schedule entries; follow-up work below closes those two lineage gaps. Credit applications/prepayments, inventory COGS posting allocation, and integration of these sources into cash-basis report generation and cross-year fixtures still prevent correct end-to-end statements. Cash basis remains fail-closed.

## 2026-12-10 customer and vendor settlement source joins

Added `ArApBook.cash_basis_settlement_lineage` to join durable customer and vendor settlement receipts to their posted invoice or bill source, preserving event IDs, native transaction IDs, posting dates, currencies, exact account/value/memo splits, allocated principal and fees across reopen. It rejects a settlement whose posted document source is missing or whose company/currency differs. Independent expected-value regressions verify a $100 invoice with a $40 partial receipt and $1 fee ($39 bank movement), plus a $50 bill with a $20 partial payment and $1 fee ($21 cash outflow). Full discovery passes 882 tests with 13 skipped. Implementation commit `6a50172`. This is lineage evidence only: cash recognition allocation for credits/prepayments, schedules and inventory COGS, plus cross-year report fixtures, remains open; cash basis stays rejected.

## 2026-12-10 cash recognition allocations for AR/AP

Settlement lineage now calculates each invoice/bill posting split's recognized share at the settlement date. The allocator rounds cumulative source amounts to cents, then records each event's delta, so three receipts of $33.33, $33.33 and $33.34 recognize exactly $100.00 without a residual penny. Expected-value coverage also verifies $20 expense recognition on a $20 partial bill payment and keeps the $1 fee on the payment posting. Full discovery passes 883 tests with 13 skipped. Implementation commit `3cfc9e3`. These amounts are source data only: cash basis remains unsupported until credits/prepayments, inventory COGS and report-provider integration are completed and cross-year statements reconcile end to end.

## 2026-12-10 native AR/AP cash-basis report slice

`build_native_report` now accepts a durable AR/AP book for cash reports. It verifies company/currency/date/native transaction identity and exact splits for every saved AR/AP receipt, excludes invoice/bill posting dates, then adds cumulative-cent allocated source splits on each payment date. It fails closed when an AR/AP transaction is missing or differs from the native book, when receivable/payable journals lack business lineage, or when credits/refunds/reversals are applied without ledger recognition. The default MCP report provider can bind the durable AR/AP book. A cross-year fixture verifies a taxed $100 invoice dated 2025-12-31, a $40 receipt dated 2026-01-31, $36 revenue, $4 tax liability, $1 fee and $39 net bank; mismatched native evidence, unlinked AR activity and a credit application all fail closed. Focused tests pass 10; full discovery passes 885 tests with 13 skipped. Cash reports remain a partial slice: prepayment schedules, inventory COGS, refunds/reversals, full statements and cross-year reconciliation still need end-to-end support. Implementation/evidence commits `ee3ccde` and `bf0c358`.

## 2026-12-10 durable schedule posting receipts

Prepaid and accrual schedule entries now retain the matching company-ledger receipt: command and payload identity, generation, native transaction ID, date, currency and balanced account/value/memo splits. Receipt data is semantically checked against schedule date and amount on write and reopen. A regression test verifies exact scheduled-release splits and receipt recovery after an interrupted schedule save without duplicating the ledger post. Full discovery passes 883 tests with 13 skipped. Implementation commit `551677e`. This closes the schedule receipt-linkage gap but does not yet allocate each scheduled expense/revenue to cash recognition for M10.03.

## 2026-12-10 schedule cash-basis report slice

Native cash reports now verify durable prepaid and accrual schedule receipts against native transaction identity, date, currency and exact splits. Prepaid additions retain cash outflow on the funding date and expense recognition moves to the release date; accrual additions are excluded and the funded expense is recognized when its liability is settled. Reversals restore the schedule layer and reverse cash-basis expense allocation. Expected-value cross-year fixtures verify January prepaid expense $30 less a $10 reversal = $20, and accrual expense $100 less a $25 reversal = $75; December excludes both expenses. MCP's default report provider accepts bound durable schedule books. Focused native-report and MCP suites pass; full discovery passes 888 tests with 13 skipped. Implementation commit `8518b44`. M10.03 remains partial: AR/AP credit/refund/reversal recognition, inventory COGS, multi-account prepaid release allocation, broader statements and independent cash/accrual reconciliation remain open.

## 2026-12-10 tax basis overlay acceptance

M10.05 is accepted. Taxora `tax_only` proposals are reviewed into a separate company-scoped SQLite overlay book with integrity-checked revisions, accountant authorization, source generation/hash freshness, idempotent approval, and retained approval history. Approved dated splits apply only to tax-basis reports; financial-book journal data and accrual output remain unchanged. Independent expected values verify a $100 sale plus $12 tax expense yields a balanced tax trial balance and $12 expense. Stale, cross-company, changed-content, non-tax-only and unauthorized approvals reject. MCP's default provider accepts a bound overlay book. Focused overlay/MCP tests pass; full discovery passes 893 tests with 13 skipped. Implementation commit `784b9de`.

## 2026-12-10 native split report dimensions

M11.02 is accepted. A company-scoped SQLite dimension book stores effective-dated, source-linked mappings by native split ID and requires scoped accountant/admin authorization. Native reports apply dimensions to source rows and support filters/grouping for customer, vendor, project, location, department, class, fund and namespaced custom fields. Saved report definitions retain custom filter/group keys. Independent checks filter two customers to exact $60 revenue, group split-level revenue and cash by customer/custom project, and reopen the durable mappings; all standard and custom keys round-trip. Focused report dimension/definition tests pass; full discovery passes 898 tests with 13 skipped. Implementation commit `e75e2e7`.

## 2026-12-10 overhead allocation posting and profitability slice

M11.05 remains partial. A company-matched durable overhead run now posts via CompanyService. Its planning book retains the native receipt and expected account/value/memo splits; reopened runs compare the saved splits to a native transaction and verify the posting date. Retries reuse the native company receipt without posting twice. Source-backed profitability rollups subtract direct costs and allocated overhead, while allocation rates preserve four-decimal cost per driver unit. Independent result: $300 revenue less $100 direct cost and $75 overhead gives $125 job profit; the $100 pool allocates $75/$25 and balances against a -$100 pool credit. Full suite passes 901 tests with 13 skipped. Implementation commit `799b948`. Full native GnuCash accounting evidence and automated rollups across hour, item, job and customer targets remain open.

## 2026-12-10 overhead profitability across target types

M11.05 remains partial. Target profitability now supports all four allocation drivers: labor hours, units/items, project usage, and revenue/customers. Each target's report combines source-backed revenue and direct cost with allocated overhead and returns profit plus cost per driver unit. Independent checks show $160 profit and $20.0000 overhead per unit across each driver family, with $125 job profit in the separate $300/$100/$75 fixture. Full suite passes 902 tests with 13 skipped. Follow-up commit `b071c12` extends implementation commit `799b948`. Real GnuCash native runtime integration and reports from actual company-ledger evidence remain open.

## 2026-12-10 customer payment reversal posting

Customer payment reversals now atomically restore every allocation across multiple invoices, require an original durable native payment receipt, and post its exact inverse through the CompanyService native journal boundary. The durable receipt and posting intent bind the reversal source, payment, company, currency, date and inverse splits; retrying the same source is idempotent. Cash-basis reporting fails closed until a matching reversal receipt exists, then reverses each payment allocation's sales, tax, fee, FIFO COGS and inventory shares on the reversal date. Independent cross-year expectation: a $40 payment against a taxed $100 sale with $10 proportional COGS yields January cash-basis $36 sales, $4 tax, $1 fee, $39 cash and $10 COGS; a February exact reversal yields the inverse, and the January–February trial balance sums to zero for every account. Focused AR/AP, company-service and native-report checks pass; isolated full discovery passes 908 tests with 13 skipped. Thirteen native GnuCash integration checks are skipped because the native runtime is unavailable. M10.03 remains partial: customer refunds, multi-account prepaid allocation, broader independent statement reconciliation and actual native-runtime verification remain open. Implementation commit `a1ec66b` is recorded in the checklist.

Taxed credit memos now support returns linked to original invoice lines, deriving subtotal and tax from the original saved invoice evidence. Cumulative cent rounding makes multiple partial returns reconcile exactly to the original line; an independent fixture starts with $0.15 subtotal and $0.01 tax, then returns $0.05 and $0.11. Credit memo journal preparation debits receivables, credits sales returns by subtotal, and credits the configured sales-tax liability by the returned tax amount. Full suite: 913 passed, 13 skipped. This closes the tax-inclusive journal calculation gap but not tax-return activity: negative returned-line activity is not yet represented in SalesTaxBook/reporting, so M10.03 remains open. Native GnuCash runtime evidence and broader independent statement reconciliation remain open.

## 2026-12-10 multi-account prepaid cash-basis allocation

Schedule ledger receipts now accept any balanced split set whose positive and negative sides each equal the scheduled amount. Cash-basis prepaid releases preserve splits across multiple expense accounts when allocating funded asset layers; partial reversals restore the same expense accounts with cumulative cent rounding. Regression fixture: a $120 prepaid funding in December, with $30 released in January as $10 supplies and $20 insurance, followed by a $10 reversal split $3.33/$6.67, yields January expense of $6.67 supplies and $13.33 insurance, independently matching proportional allocation. Focused schedule/report tests pass (27); isolated full suite passes 908 tests with 13 skipped. Commit `5b2a452`. M10.03 remains partial: refunds and refund recognition, broader statement reconciliation, and native GnuCash runtime evidence remain open.

## 2026-12-10 customer credit memo refunds

Refunds now require a posted customer credit memo. `post_credit_memo` records sales returns against receivables, and `post_customer_refund` pays down that credit through a bank/receivables/optional processor-fee journal; both posting intents and native receipts are durable, linked and checked for company/currency identity on reopen. Cash-basis reports fail closed until both receipts exist, then recognize the credit memo splits on the refund date while the native refund transaction supplies the cash and fee rows. Independent expected-value fixture: a $30 credit memo and $10 refund with a $1 fee produces cash-basis AR $0, sales returns $10, cash -$11 and fee expense $1, with the trial balance summing to zero. Refunds cannot be attached to invoices; taxed/multi-account credit memo journals remain unsupported. Focused AR/AP, company and report checks pass (112 tests); full discovery passes 912 tests with 13 skipped. GnuCash 5.17 is installed, but the configured MSYS Python raises `ModuleNotFoundError` for the `gnucash` binding, so native integration tests remain skipped. Implementation commit `e1c9b33`.

## 2026-12-10 sales-tax activity for credit memo returns

Taxed invoice lines can now carry an explicit sale location. Taxed credit memos derive partial return values from the original saved line, then record signed sales-tax activity in the return filing period, linked to the original activity and return source. Return activities preserve jurisdiction, tax code, exemption/marketplace treatment and original location; cumulative tax rounding is checked against the original line and over-crediting is rejected. Expected-value location/report fixture: the original $0.15 taxable sale with $0.01 tax and two partial returns ($0.05 and $0.11) yields February jurisdiction taxable sales of -$0.15, tax due -$0.01, and the same negative totals at the original `north` location. Full test suite after durable activity history and the cross-year taxed-refund report fixture: 915 passed, 13 skipped. Focused tests verify signed return activity survives SQLite reopen with source/location lineage and rejects a stale concurrent writer without partial in-memory state. The January cash-basis fixture recognizes a $10 return and $1 tax reversal on payout date, adds $1 processor fee and -$12 cash, and balances to zero. Implementation commits `b570ee1` and `6efc2a6`. Durable storage currently covers the activity ledger; tax rules, certificates, nexus, filing history and filing receipts still need persistence, and native runtime reconciliation remains open; M10.03 stays partial.

## 2026-12-17 core report gates (M10.03, M11.05, M12.05, M12.06)

Native cash reports now treat a GnuCash 32-hex transaction GUID and the hyphenated UUID saved in receipts as the same transaction; previously a cash report on a real book with schedule receipts failed closed. `OverheadAllocationBook.reconcile_report` ties posted overhead runs to the company-ledger report and back to pool source totals, per target and per driver unit, including reversals, and fails closed on unposted, out-of-period, re-mapped, shared-account or edited ledger evidence. New `tests/test_report_gates_native.py` runs the four report-gate scenarios through CompanyService on a book shaped like the native worker's output (passes here) and on real GnuCash 5.17 when `AERA_RUN_NATIVE=1` (skipped here; not a passed native test). All hand-worked values are in the test comments. Full discovery: 1080 tests, OK, 18 skipped (15 existing native plus 3 new native). The four gates remain open only for that native run on Windows.

## 2026-12-17 entity fund books on the ledger (M19.02, M19.03, M19.04)

New `aera.entity_ledgers` makes the HOA, nonprofit fund and government fund books durable and ledger-posted. Each book is company-scoped in an integrity-hashed, revision-checked SQLite store and keeps dated source events that replay through the existing HoaBook, FundBook and GovernmentBook rules on reopen, so a reopened book enforces the same limits. `EntityLedgerService` builds each event's journal from a native account map checked against account types, posts it through `CompanyService.post` (approval, closed periods and generation checks apply), keeps the validated command and native receipt with the source event, and recovers an interrupted receipt save by posting the same event again without a second journal. Its tie-out reads native transactions back and reconciles owner balances, reserves and control accounts (HOA), funds, donors and net assets with restrictions (nonprofit), and fund activity, fund cash and government-wide conversions (government). Starter charts gain HOA operating/reserve fund accounts and nonprofit restriction accounts. `tests/test_entity_ledgers.py` (13) uses hand-worked values; `tests/test_entity_ledgers_native.py` runs the same gates on the starter charts against a worker-shaped ledger (passes) and real GnuCash 5.17 when `AERA_RUN_NATIVE=1` (skipped here; not a passed native test). Full discovery: 1,157 tests OK, 21 skipped. Commit `5f6579b`. The three gates remain open only for the native run on Windows.

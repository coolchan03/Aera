# Aera

Aera Desktop is a Windows-first accounting application under development, intended as a QuickBooks alternative. Aera Online (web) and Aera Mobile (Android) are planned to use the same authoritative accounting service. GnuCash is the ledger foundation; the application does not maintain a substitute ledger.

**This repository is a development foundation, not an accepted professional accounting release.** Use synthetic data. The current .aera envelope is plaintext development storage; professional-data encryption, recovery/security acceptance and native accounting integration remain open.

## What is verified

The deterministic journal validator, selected SQLite envelope behavior, company/profile/template boundaries and controlled native-adapter checks have retained test evidence. The current company adapter is restricted to ordinary USD journals with a currency fraction of 100; it checks native account and transaction units and rejects unsupported operations.

The company checkpoint passed six company boundary tests and twelve controlled native API/protocol/environment tests. Its one real GnuCash integration test was explicitly skipped. The SQLite smoke fixture uses synthetic opaque bytes, so its successful disk reopen is not proof of a GnuCash accounting round trip. See [PROGRESS.md](PROGRESS.md), [the company verification record](evidence/company-foundation-verification.json) and [the storage verification record](evidence/storage-verification.json) for exact scope and counts.

## Run the verified CLI and validator checks

From the integrated Aera checkout on D:, use PowerShell with Python available:

~~~powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = Join-Path $PWD.Path 'src'

python -B -m aera templates
python -B -m unittest discover -s tests -p 'test_validation*.py' -v
~~~

The templates command returns JSON for eight starter charts: general business, sole proprietorship, partnership, S corporation and C corporation (35 accounts each), HOA (30), nonprofit (31) and government (34), with no opening balances. Owner money taken out is named for the tax type: owner's draw, partner distributions, shareholder distributions or dividends. The validator suite has 17 passing tests. These two commands do not require GnuCash bindings.

[COMPANY_WORKFLOW.md](COMPANY_WORKFLOW.md) describes the company service, CLI contracts and guarded integration harness. Native company creation/posting require the pinned GnuCash interpreter and bindings; unavailable runtime support fails without producing a fake book. The CLI's explicit approval flag is an application boundary, not a claim of completed authenticated role-based authorization.

## Bookkeeping features on the core-bookkeeping branch

These are application-level modules over the GnuCash ledger. None of them posts by itself; each returns figures or proposals that a person reviews and posts through the journal boundary. They are covered by synthetic-data unit tests (232 passing, one native test skipped unless enabled).

- **Reports:** profit and loss and balance sheet on a management or tax basis. On the tax basis, federal income tax becomes an owner withholding for pass-through types (or nondeductible for a C corporation), and book depreciation is replaced by the user's tax schedule. A missing figure or tax type is reported, never invented.
- **Reconciliation:** finished reconciliations are permanent and hash-chained per account. Changes to reconciled items are listed as errors or warnings at the next reconciliation.
- **Documents:** receipts, loan terms and statements, vehicle and home purchase or sale papers are stored inside the .aera file and linked to transactions, accounts, assets and loans.
- **Fixed assets:** land/building split prompt (land is not depreciable), straight-line book depreciation, user-entered tax schedules, and market values from stock quotes, tax rolls, vehicle listings or AI research that stays proposed until a person accepts it.
- **Checks and automation:** repairs-and-maintenance share warning, inventory costing (FIFO, LIFO, weighted average), transaction rules, category and vendor suggestions from history, and recurring transaction labels.
- **Backups:** autosave copies in a hidden folder keeping the newest copy plus one from each of the previous four days. A format-2 company file is upgraded only on its first write, after a verified copy of the old file is kept.

## Native-build blocker

Portable MSYS2 extraction on P: was stopped incomplete after measured extreme host I/O latency. The exact owned process tree was verified absent and the source archives and partial extraction were preserved. Native configuration, compilation, upstream tests, installation, Python-binding import and the native accounting round trip were not attempted.

The reproducible next steps and pins are in [docs/GNUCASH_BASELINE.md](docs/GNUCASH_BASELINE.md), with evidence under [evidence/gnucash](evidence/gnucash). A skipped native test must not be reported as a passing integration test.

## Scope and release gates

The foundation stores an opaque native XML snapshot plus application metadata, drafts, audit records and receipts inside a versioned .aera SQLite envelope. A separate native worker stages changes. Candidate native bytes must reopen in a fresh worker and match the supported logical snapshot before atomic publication.

The full desktop interface, production encryption, backup/restore and crash acceptance, multiuser service, imports/bank feeds, AR/AP, cash/accrual/tax-basis reports, payroll and statutory forms, assets/mileage, inventory/industry modules, Taxora exchange, AI automation and web/Android clients remain planned or unaccepted. Starter charts do not establish industry compliance; draft Taxora schemas do not establish interoperability; no nationwide tax or filing coverage is claimed.

The governing documents are:

- [MASTER_PLAN.md](MASTER_PLAN.md): product requirements and immediate objective.
- [ARCHITECTURE.md](ARCHITECTURE.md): accounting and publication boundaries.
- [MILESTONES.md](MILESTONES.md): observable acceptance gates.
- [FOUNDATION_PLAN.md](FOUNDATION_PLAN.md): foundation execution sequence.
- [PROGRESS.md](PROGRESS.md): verified evidence and blockers.
- [INTEGRATION_SPEC.md](INTEGRATION_SPEC.md): draft Aera-Taxora contract.
- [AGENTS.md](AGENTS.md): development and evidence rules.
- [design-system/aera/README.md](design-system/aera/README.md): design-system entry point; generated artifacts do not imply a rendered application is complete.

## Licensing and packaging

The whole-Aera distribution license and final packaging model are **undecided**. The exact GnuCash component/distribution compatibility and bundled dependencies still need a complete release decision. No combined application license is established by a copied development tool, an archive inventory or a repository label.

[docs/UPSTREAM_REVIEW.md](docs/UPSTREAM_REVIEW.md) records pinned supplemental sources, retained notices, isolated-reference/reuse decisions and unresolved questions. Supplemental accounting projects remain isolated references; their acquisition does not authorize arbitrary code combination. Preserve upstream notices and resolve compatibility before distributing an Aera package.

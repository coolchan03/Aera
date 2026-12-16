# Aera

Aera Desktop is a Windows-first accounting application under development, intended to provide the full feature scope of SlowBooks Pro 2026 and QuickBooks Desktop Enterprise Diamond. **Engineering foundation decision:** continue this Aera checkout on GnuCash as its sole ledger engine; use SlowBooks as a feature and workflow reference, not as code in this runtime. The separate, pinned SlowBooks candidate is not merged. This decision follows the existing Aera adapter and the candidate's source-available license terms; final distribution licensing for GnuCash and all bundled components remains an open release gate. Aera Online and Aera Mobile are planned to use the same authoritative accounting service.

**This repository is a development foundation, not an accepted professional accounting release.** Use synthetic data. Plaintext `.aera` files remain supported for development compatibility; opt-in authenticated encrypted company files, encrypted backups, and key rotation are implemented, while professional-data security acceptance and native accounting integration remain open.

## What is verified

The deterministic journal validator, selected SQLite envelope behavior, company/profile/template boundaries and controlled native-adapter checks have retained test evidence. The current company adapter is restricted to ordinary USD journals with a currency fraction of 100; it checks native account and transaction units and rejects unsupported operations.

The company checkpoint passed six company boundary tests and twelve controlled native API/protocol/environment tests. Its one real GnuCash integration test was explicitly skipped. The SQLite smoke fixture uses synthetic opaque bytes, so its successful disk reopen is not proof of a GnuCash accounting round trip. See [PROGRESS.md](PROGRESS.md), [the company verification record](evidence/company-foundation-verification.json) and [the storage verification record](evidence/storage-verification.json) for exact scope and counts.

## Run the verified CLI and validator checks

From `D:\AI Projects\Aera`, use PowerShell with Python available:

~~~powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = Join-Path $PWD.Path 'src'

python -B -m aera --help
python -B -m aera templates

# Or, after an editable/package installation:
aera templates
python -B -m unittest discover -s tests -p 'test_validation*.py' -v
~~~

The templates command returns JSON for business, HOA, nonprofit and government starter charts. The verified output contains 18, 19, 18 and 18 chart accounts respectively, with no opening balances. The validator suite has 17 passing tests. These two commands do not require GnuCash bindings.

[COMPANY_WORKFLOW.md](COMPANY_WORKFLOW.md) describes the company service, CLI contracts and guarded integration harness. Native company creation/posting require the pinned GnuCash interpreter and bindings; unavailable runtime support fails without producing a fake book. The CLI's explicit approval flag is an application boundary, not a claim of completed authenticated role-based authorization.

## Native-build blocker

The pinned MSYS2 package set and exact GnuCash 5.17 source archive are staged under D:. All 2,387 source archive entries pass byte-for-byte verification and package provisioning completed. CMake configuration still fails during upstream Guile prefix discovery; direct UCRT Guile startup exits with Windows status `0xC0000409`. The full engine build, upstream tests, installation, Python-binding import and native accounting round trip remain unverified.

The reproducible next steps and pins are in [docs/GNUCASH_BASELINE.md](docs/GNUCASH_BASELINE.md), with evidence under [evidence/gnucash](evidence/gnucash). A skipped native test must not be reported as a passing integration test.

## Scope and release gates

The foundation stores an opaque native XML snapshot plus application metadata, drafts, audit records and receipts inside a versioned .aera SQLite envelope. A separate native worker stages changes. Candidate native bytes must reopen in a fresh worker and match the supported logical snapshot before atomic publication.

The full desktop interface, production encryption, backup/restore and crash acceptance, multiuser service, imports/bank feeds, AR/AP, cash/accrual/tax-basis reports, payroll and statutory forms, assets/mileage, inventory/industry modules, AI automation and web/Android clients remain planned or unaccepted. Taxora exchange is explicitly deferred to post-v1 while Taxora is completed. Starter charts do not establish industry compliance; draft Taxora schemas do not establish interoperability; no nationwide tax or filing coverage is claimed.

The full product feature crosswalk is tracked in [FEATURE_PARITY.md](FEATURE_PARITY.md), with 109 gate-level implementation checks in [FEATURE_ACCEPTANCE.json](FEATURE_ACCEPTANCE.json). Every item remains open until its production workflow and linked acceptance evidence are verified.

The governing documents are:

- [MASTER_PLAN.md](MASTER_PLAN.md): product requirements and immediate objective.
- [ARCHITECTURE.md](ARCHITECTURE.md): accounting and publication boundaries.
- [MILESTONES.md](MILESTONES.md): observable acceptance gates.
- [FEATURE_PARITY.md](FEATURE_PARITY.md): running SlowBooks and QuickBooks Desktop Enterprise Diamond feature checklist.
- [FEATURE_ACCEPTANCE.json](FEATURE_ACCEPTANCE.json): machine-readable implementation checks and evidence status.
- [FOUNDATION_PLAN.md](FOUNDATION_PLAN.md): foundation execution sequence.
- [PROGRESS.md](PROGRESS.md): verified evidence and blockers.
- [INTEGRATION_SPEC.md](INTEGRATION_SPEC.md): draft Aera-Taxora contract.
- [AGENTS.md](AGENTS.md): development and evidence rules.
- [design-system/aera/README.md](design-system/aera/README.md): design-system entry point; generated artifacts do not imply a rendered application is complete.

## Licensing and packaging

The whole-Aera distribution license and final packaging model are **undecided**. The exact GnuCash component/distribution compatibility and bundled dependencies still need a complete release decision. No combined application license is established by a copied development tool, an archive inventory or a repository label.

[docs/UPSTREAM_REVIEW.md](docs/UPSTREAM_REVIEW.md) records pinned supplemental sources, retained notices, reuse decisions and unresolved questions. The SlowBooks candidate has its own separate source tree and source-available license; it is not the ledger/UI currently integrated into this checkout. Preserve upstream notices and resolve compatibility and distribution rights before adopting or distributing a combined Aera package.

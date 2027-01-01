# Aera

Aera Desktop is a Windows-first accounting application under development, intended as a QuickBooks alternative. Aera Online (web) and Aera Mobile (Android, which opens the web version from your own server) use the same accounting service and company files. GnuCash is the ledger foundation; the application does not maintain a substitute ledger.

## Where it stands

Version 1.0.0-pre60. [docs/BASELINE_2027-01-01.md](docs/BASELINE_2027-01-01.md) has the latest findings and the order of
the next work, [docs/WHAT_IS_LEFT.md](docs/WHAT_IS_LEFT.md) what is open or blocked, and
[docs/AUDIT.md](docs/AUDIT.md) what each pass checked and fixed.

**This repository is a development foundation, not an accepted professional accounting release.** Use synthetic data. Company files are plain unless you set a password. Nothing is e-filed. Builds are unsigned, and there has been no outside security review or physical device test.

## What is verified

- **Most tests** run on Linux against a controlled ledger engine and synthetic companies.
- **Native tests** use the real GnuCash engine. The Windows workflow runs them with the pinned GnuCash 5.17;
  [docs/AUDIT.md](docs/AUDIT.md) records each pass. They are skipped where the engine is not installed, and a skipped test
  is not a pass.
- **Not verified**: a real Windows desktop or Android phone, screen readers, a live bank feed, and a bank's or agency's
  acceptance of any file.

[PROGRESS.md](PROGRESS.md) has the counts for each session.

## Run it from source

With Python 3.13 and `requirements-ui.txt` and `packaging/requirements-test.txt` installed:

~~~sh
export PYTHONPATH=src        # PowerShell: $env:PYTHONPATH = 'src'
python -m aera templates     # lists the starter charts of accounts
python -m pytest -n 4 tests  # needs pytest-xdist; one process is very slow
~~~

`.github/workflows/windows-native-gate.yml` shows the settings for the native tests with GnuCash 5.17.
[COMPANY_WORKFLOW.md](COMPANY_WORKFLOW.md) describes the company service and command line, and
[docs/GNUCASH_BASELINE.md](docs/GNUCASH_BASELINE.md) the engine pins. Without the engine, a company that needs it is
refused; no substitute book is written.

## Scope and release gates

The foundation stores an opaque native XML snapshot plus application metadata, drafts, audit records and receipts inside a versioned .aera SQLite envelope. A separate native worker stages changes. Candidate native bytes must reopen in a fresh worker and match the supported logical snapshot before atomic publication.

Desktop, web and Android versions exist and cover banking, invoices and bills, reports, payroll, tax forms, assets and inventory, but only the first of 24 milestones is formally accepted. See docs/architecture/milestone-acceptance.md for what each one lacks. Starter charts do not establish industry compliance; the Taxora export is checked against Taxora's own import code, not yet with a real return; no nationwide tax or filing coverage is claimed.

The governing documents are:

- [MASTER_PLAN.md](MASTER_PLAN.md): product requirements and immediate objective.
- [ARCHITECTURE.md](ARCHITECTURE.md): accounting and publication boundaries.
- [MILESTONES.md](MILESTONES.md): observable acceptance gates.
- [FOUNDATION_PLAN.md](FOUNDATION_PLAN.md): foundation execution sequence.
- [PROGRESS.md](PROGRESS.md): verified evidence and blockers.
- [INTEGRATION_SPEC.md](INTEGRATION_SPEC.md): Aera-Taxora contract.
- [AGENTS.md](AGENTS.md): development and evidence rules.
- [design-system/aera/README.md](design-system/aera/README.md): design-system entry point; generated artifacts do not imply a rendered application is complete.

## Licensing and packaging

Aera is distributed under the **GNU General Public License, version 3 or (at your option) any later version** (owner
decision, 2026-12-24; full text in [LICENSE](LICENSE)). This fits the bundled GnuCash engine (GPL, version 2 or 3 at
your option) and PySide6 (LGPL 3). Upstream notices stay with their components. Releases attach the Windows and
Android builds and point to the source.

[docs/UPSTREAM_REVIEW.md](docs/UPSTREAM_REVIEW.md) records pinned supplemental sources, retained notices, isolated-reference/reuse decisions and unresolved questions. Supplemental accounting projects remain isolated references; their acquisition does not authorize arbitrary code combination. Preserve upstream notices and resolve compatibility before distributing an Aera package.

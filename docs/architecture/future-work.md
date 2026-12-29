# Future work: what is missing, why, and what it needs

> Historical record (recorded 2026-12-18). Several items below were finished after that date (2026 federal
> and state payroll sources, attachments saved in the company file, loan/asset/lease screens, SimpleFIN
> archive). For current status see [../WHAT_IS_LEFT.md](../WHAT_IS_LEFT.md) and
> [../feature-registry.json](../feature-registry.json).

Recorded 2026-12-18 on branch claude/adoring-johnson-3328wm. Companion to [v1-missing.md](v1-missing.md) (v1 status) and [v1-scope.md](v1-scope.md). Each item says why it is not done and what is needed to finish it. Nothing here is verified on Windows unless stated.

## Blocked on a Windows machine or the owner

- **Windows desktop run of Aera.exe.** Built by GitHub Actions (run 50340856347, commit 36b4a79f), tested only on the Windows runner. Needs: the owner runs the exe and reports results.
- **Native GnuCash tests on Windows.** The native gate runs only on Linux. Needs: a Windows build of GnuCash 5.17 and the native gate run there. Until then the exe cannot open or create a real company.
- **Native tests for the banking review screen, reconciled-posting changes on the real engine, and payroll account auto-create on Windows.** Written or partly written on Linux; run after v1 per owner decision.
- **M01 acceptance.** Accepted 2026-12-21 (Phase C) for the USD-only scope on Linux and Windows; wording in [phase-c-decisions.md](phase-c-decisions.md). No longer open.
- **Release notes for a full (non-pre) release.** Needs: Windows run results.

## Blocked on an external source or input

- **Live SimpleFIN sync.** Adapters are stubs (`src/aera/simplefin.py`, `src/aera/bank_adapters.py`); no network call and no token storage. Tested only against fixtures. Needs: a real SimpleFIN access token from the owner, then a live check. Moved after v1 by owner decision.
- **Social Security wage base 2026 ($184,500).** Taken from IRS Publication 15; SSA page returned HTTP 403, so not confirmed against the primary SSA source. Pay runs use it now (temporary). Needs: an accessible SSA source, or owner acceptance of the IRS figure.
- **Federal 2026 percentage tables and FUTA net rate.** Records conflict: v1-scope says Pub 15-T was read in full; M17 record says the tables are missing. Needs: one reconciled reading from the primary source, and a decision on which record is right.
- **Sales-tax base-state table footnotes (a), (b), (c).** Decided 2026-12-21 (Phase C): left unapplied. Results keep the "base state rate only" notice. The footnote text was not supplied and is not in the repository.

## Parked by owner decision

- **Five no-wage-tax states:** Alaska, New Hampshire, Tennessee, Washington and Wyoming were confirmed from state primary sources on 2026-12-21 (see `evidence/no-wage-state-sources-2026.json`). No state is parked now. Washington needs a source review before tax year 2028, because its Department of Revenue page states a new 9.9% income tax begins Jan. 1, 2028 over $1 million of adjusted gross income.
- **Encryption and multi-user access.** Deferred. The Company and Help pages state they are not in this version. Needs: a later milestone (M03/M04) and an owner decision on the design.
- **Benchmarking and AI features** (M20 to M23 and related). Paused.

## Deferred past v1 by owner decision

- **Real company file migration.** Only the format-upgrade framework and a version-1 test layout exist (`src/aera/migrations.py`). Needs: real sample files from the owner (synthetic only in the repo) and an upgrade path per format version.
- **Dependency license audit and distribution license decision (M23).** Needs: owner decision. GnuCash (GPL), PySide6 (LGPL), openpyxl, pypdf, reportlab to be listed with licenses and a notice file.
- **Pub 15-T conflict.** See the federal tables item above; deferred as an owner decision.

## Known limits in the current v1 build (not blocked, but unfinished)

- **Old net-basis deposits:** blocked from posting and marked "needs review". Fix is the owner-chosen reverse-and-re-record correction, which exists. Limit, decided 2026-12-21 (Phase C) to stay: the reversal is a counter-journal, not an audit-chain entry; a separate `deposit_corrections` record carries the audit fields.
- **Overrides of linked-document changes:** any caller passing the approval flag can override. Needs: an owner/role model. Deferred by owner.
- **Attachments:** memory-only, not saved in the company file. Needs: a storage design in the records group, then an UI test.
- **Loans and assets calculators:** in-memory; not saved in the company file, and no screen for them. The early milestone branches (worktree-agent-a427bc169114cfd1e, worktree-agent-a9b1da8ce26f789ef) hold loan amortization, accruals, check register and fund features that were never merged, because they delete about 33,000 lines from the current code. Needs: a deliberate port of the wanted parts onto the current code.
- **Cash flow:** categorises equity, asset and liability movements (investing/financing) instead of refusing them (2026-12-21, Phase E). No longer open.
- **Audit back-dating:** decided 2026-12-21 (Phase C): the audit keeps the real save clock, no back-dating. When the last reconciliation has a saved time (`reconciled_at`), a later same-day change is listed in the next statement; older reconciliations saved without a time compare by date only, and the review text says so.
- **Live payroll state-withholding and state unemployment:** out of v1 scope. Not calculated; pay runs refuse states with a wage income tax. Needs: a future tax-rules milestone with primary sources for all states.
- **Printed checks and stubs layout:** confirmed 2026-12-21 (Phase C): the check voucher carries net pay as one line only, and the pay stub carries the full earnings and deductions breakdown.
- **Audit back-dating:** same-day changes made after a saved reconciliation are listed by the saved reconciliation time (`reconciled_at`); older reconciliations saved without a time skip same-day entries. Needs: owner decision on the intended behaviour (Phase C decision).

## Process items

- **UI design review** against AGENTS.md (UI UX Pro Max review) is not done. Needs: the review run and its findings applied.
- **Demonstration data** is labelled `[DEMO]`; keep it that way in any release.

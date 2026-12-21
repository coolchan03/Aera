# Aera v1.0.0-pre4 (Windows desktop build, Phase C owner decisions recorded)

Tag: `v1.0.0-pre4` at the commit this file is merged into. Pre-release (test build).

This release adds the Phase C work on top of `v1.0.0-pre3`: the five parked no-wage-tax states are confirmed from state primary sources (Alaska, New Hampshire, Tennessee, Washington, Wyoming), M01 strict native journals are accepted for the USD-only scope on Linux and Windows, and the owner decisions on old-deposit correction, audit back-dating, check printer layout and sales-tax footnotes are recorded. The Windows download is a PyInstaller onedir folder with the GnuCash 5.17 engine beside the exe.

## New since v1.0.0-pre3
- **No-wage-tax states confirmed (PR #19)**: Alaska, New Hampshire, Tennessee, Washington and Wyoming are confirmed from state primary sources; `NO_WAGE_TAX_UNCONFIRMED` is now empty, so pay runs for those states run with zero state withholding instead of refusing. Washington needs a new source review before tax year 2028 (new 9.9% income tax over $1M AGI from Jan. 1, 2028). Evidence: `evidence/no-wage-state-sources-2026.json`.
- **M01 accepted (Phase C)**: strict native journals accepted for one CURRENCY/USD company with commodity fraction 100 and effective account SCU 100 including ROOT, one user, one process at a time, on Linux and Windows. Multicurrency and lots are out of scope. Evidence: `evidence/windows-native-gate.json` (1412 passed, 0 skipped), `evidence/windows-exe-selfcheck.json` (9/9 checks), `evidence/phase-b-tests.json` (1451 passed, 0 skipped). Full wording in `docs/architecture/phase-c-decisions.md`.
- **Old-deposit correction stays a counter-journal** with its own `deposit_corrections` record; it is not added to the hash-chained audit log.
- **Audit back-dating**: the audit keeps the real save clock; no back-dating. A reconciliation saved without a time now says so in the review text (`src/aera/bank_review.py`, `ReconciliationPreview.last_reconciled_at`).
- **Check printer layout confirmed**: net pay stays one voucher line; the full earnings and deductions breakdown is on the pay stub.
- **Sales-tax footnotes (a), (b), (c) left unapplied**: results keep the "base state rate only" notice.

## Where to get the Windows build
Workflow artifact `aera-windows-bundled` of the `windows-bundled-build` run 50881938365 (head commit ff96fa1, kept 30 days):

https://github.com/coolchan03/Aera/actions/runs/50881938365

GitHub asks for a sign-in to download artifacts. Unzip the file and run `Aera\\Aera.exe`. The folder already holds `Aera\\engine` with GnuCash 5.17 and `_internal\\aera-ui-assets`; no setup is needed. The exe is not code-signed, so Windows SmartScreen may ask for confirmation. No binary asset is attached to this release; the source is attached by GitHub as usual.

## Verified (GitHub Actions, windows-latest, image win25-vs2026, 2026-12-21)
| Check | Run | Result |
|---|---|---|
| Bundled exe build (branch `main`, commit ff96fa1) | 50881938365 | queued at time of writing; see run page for final counts |
| Default suite + native gate on Windows | 50857489925 (and 50855105781) | exit 0; 1451 passed, 0 failed, 0 skipped, 412 subtests passed |
| Local default suite (Linux container, Python 3.12.3) | n/a | 1372 passed, 82 skipped, 418 subtests passed, exit 0 |
| Local theme tests (Linux, PySide6 6.12.1 offscreen) | n/a | theme tests 11 passed, 50 subtests; UI suite 197 passed, 3 skipped |

Evidence files in the repository: `evidence/windows-bundled-build.json` (from the run above, committed back to `main`), `evidence/phase-b-tests.json`, `evidence/phase-c-decisions.json`, `evidence/no-wage-state-sources-2026.json`, `evidence/tax-sources-2026.json`, `evidence/ui-theme/*.png`.

## Not verified or not available
- A person looking at the desktop window on a real Windows display. UI tests and theme renders ran offscreen; the renders used the DejaVu Sans font, not Segoe UI.
- 200 percent text scaling and screen readers. The full M05 UI review (configurable columns, saved workspaces, keyboard entry in real flows) is still open.
- Windows installer, code signing, a release (non-pre) build, and the distribution license decision.
- The company file encryption and multi-user access. Company files are plain files on this computer.
- Live SimpleFIN sync, real SMTP mail, attachments saved in the company file, asset and loan screens.
- **No Android APK is part of this release.** Aera Mobile is developed outside `main`; see the `aera-android` artifact from another branch for that separate debug build.

## Parked and deferred
- Pay runs for states with a wage income tax refuse until sourced. Florida, Nevada, South Dakota and Texas and the five newly confirmed states (Alaska, New Hampshire, Tennessee, Washington, Wyoming) run with zero state withholding.
- Owner or role checks for overriding linked-document changes.
- Taxora, AI, online and multi-user features.

See `docs/architecture/v1-missing.md`, `docs/architecture/future-work.md` and `docs/ROADMAP.md`.

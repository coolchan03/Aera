# Aera v1.0.0-pre3 (Windows desktop build with modern theme)

Tag: `v1.0.0-pre3` at the commit this file is merged into. Pre-release (test build).

This release adds the Phase B work and the desktop UI theme on top of `v1.0.0-pre2`. The Windows download is a PyInstaller onedir folder with the GnuCash 5.17 engine beside the exe.

## New since v1.0.0-pre2
- **Modern desktop theme** (`src/aera/ui/theme.py`, PR #15): the reviewed design tokens in `design-system/aera/aera-tokens.json` now drive the interface. Fusion style, Segoe UI 16 px body text and 14 px data text, light and dark palettes, a System theme that follows Windows, accent colour with contrast-safe text and focus colours, a styled navigation rail, underline tabs, surface cards and tables, focused inputs, compact scrollbars, styled dialogs and status bar. Fixed in the same pass: navigation width with many tabs, the register filter rows, clipped payroll columns and the default window size (1280 x 800).
- **Chart of accounts** (PR #13): move an account to another group, placeholder changes, delete an account, and import a chart from CSV. Rules are enforced in the service and checked on the real GnuCash engine.
- **Native tests for the banking review screen** (PR #12): categorise, post, reconcile and match against a real GnuCash company; an unbalanced statement is refused.
- **2026 federal tax sources** (PR #11): Social Security wage base $184,500, IRS Publication 15-T tables (48 rows), FUTA 0.940 rules re-checked from IRS and SSA primary sources; the secondary source is removed.

## Where to get the Windows build
Workflow artifact `aera-windows-bundled` of the `windows-bundled-build` run 50857497386 (159,364,808 bytes, kept until 2027-01-20):

https://github.com/coolchan03/Aera/actions/runs/50857497386/artifacts/17462633382

GitHub asks for a sign-in to download artifacts. Unzip the file and run `Aera\Aera.exe`. The folder already holds `Aera\engine` with GnuCash 5.17 and `_internal\aera-ui-assets`; no setup is needed. No binary asset is attached to this release; the source is attached by GitHub as usual.

Install or unzip into a folder you own. The exe is not code-signed, so Windows SmartScreen may ask for confirmation.

## Verified (GitHub Actions, windows-latest, image win25-vs2026, 2026-12-21)
| Check | Run | Result |
|---|---|---|
| Bundled exe build (branch `phase-b/ui-theme`, commit d06612d) | 50857497386 | exit 0, 5/5 stages; default suite on Windows 1374 passed, 77 skipped, 400 subtests; layout check passed; bundled engine probe OK; artifact `aera-windows-bundled` 159,364,808 bytes |
| Default suite + native gate on Windows | 50857489925 (and 50855105781) | exit 0; 1451 passed, 0 failed, 0 skipped, 412 subtests passed |
| Local check of the theme (Linux container, PySide6 6.12.1 offscreen) | n/a | theme tests 11 passed, 50 subtests; UI suite 197 passed, 3 skipped; full default suite 1369 passed, 82 skipped, 400 subtests; exit 0 |

Evidence files in the repository: `evidence/windows-bundled-build.json`, `evidence/phase-b-tests.json`, `evidence/ui-theme/*.png` (rendered offscreen with the synthetic demo company), `evidence/tax-sources-2026.json`. The merged `main` tree equals the verified tree (commit 2017fe2 tree 092cddb).

## Not verified or not available
- A person looking at the desktop window on a real Windows display. UI tests and theme renders ran offscreen; the renders here used the DejaVu Sans font, not Segoe UI.
- 200 percent text scaling and screen readers. The full M05 UI review (configurable columns, saved workspaces, keyboard entry in real flows) is still open.
- Windows installer, code signing, a release (non-pre) build, and the distribution license decision.
- The company file encryption and multi-user access. Company files are plain files on this computer.
- Live SimpleFIN sync, real SMTP mail, attachments saved in the company file, asset and loan screens.
- **No Android APK is part of this release.** Aera Mobile is developed outside `main`; see the `aera-android` artifact from another branch for that separate debug build.

## Parked and deferred
- Pay runs for Alaska, New Hampshire, Tennessee, Washington and Wyoming refuse until a primary source is confirmed.
- Owner or role checks for overriding linked-document changes.
- Taxora, AI, online and multi-user features.

See `docs/architecture/v1-missing.md`, `docs/architecture/future-work.md` and `docs/ROADMAP.md`.

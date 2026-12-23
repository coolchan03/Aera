# What is left to do

As of 2026-12-23. All three CI builds (Windows bundle, Android APK, Windows tests with the GnuCash engine) passed on
commit 88e06e2e. Per-milestone detail: [architecture/milestone-acceptance.md](architecture/milestone-acceptance.md).
Only milestone M01 is formally accepted.

## Ready to do now
- [ ] Publish pre-release v1.0.0-pre5 (the last release is v1.0.0-pre4).
- [ ] Merge PR #26 (owner's decision).

## Needs the owner
- [ ] Try the app on a real Windows desktop and a real Android phone, including a screen reader and keyboard only.
- [ ] Choose a distribution licence. Until then releases link build artifacts and attach no binaries.
- [ ] Buy a code-signing certificate.
- [ ] Provide a SimpleFIN token (live bank feed is untested) and sample company files for upgrade testing.
- [ ] 2026 withholding guides for DC, DE, MA and NM. Payroll refuses these until then.
- [ ] Have your bank check a first direct deposit (NACHA) file.
- [ ] Check payroll and tax form figures against official tables before relying on them.

## Features not built
- [ ] Payroll: 403(b), SIMPLE and HSA plans; local income taxes; state unemployment returns; employee change history.
- [ ] Tax: e-filing file formats (specifications or a filer code are needed); tax depreciation by jurisdiction.
- [ ] Bank imports: confidence scores, page and hash retention, batch reversal from start to finish.
- [ ] Accounting: merchant fees, refunds and credits tested from start to finish; report drill-down to individual
      entries; grouping by customer in reports.
- [ ] Screens that still use typed figures, not the books: schedules, funds, HOA, job costs, group companies.
- [ ] Check designer and bank-specific positive pay layouts.
- [ ] AI: in-app model setup, OCR, permission-scoped MCP.
- [ ] Web and Android: open the page without a connection; offline use beyond journal entries.
- [ ] Round trip with the real Taxora application.

## Hardening
- [ ] Encryption on by default; outside security review. (Temporary engine files stay unencrypted by owner choice.)
- [ ] Crash and power-loss tests for drafts and posting; restore on real hardware.
- [ ] Upgrade and rollback tests beyond the one pre4 file; large-file stress tests.
- [ ] A locked, reproducible build and a recorded upstream GnuCash test run.

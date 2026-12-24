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
- [ ] Choose a market value quote service for assets, if wanted (Aera records values from any named provider).
- [ ] Provide a SimpleFIN token (live bank feed is untested) and sample company files for upgrade testing.
- [ ] 2026 withholding guides for DC, DE, MA and NM. Payroll refuses these until then.
- [ ] Have your bank check a first direct deposit (NACHA) file.
- [ ] Check payroll and tax form figures against official tables before relying on them.

## Features not built
- [ ] Payroll: local income taxes; filling each state's own unemployment return (a quarterly summary by state exists);
      employer HSA contributions in California, New Jersey and Pennsylvania (refused until their guides are read);
      the HSA annual limit is not checked.
- [ ] Tax: e-filing file formats (specifications or a filer code are needed).
- [ ] Loans, assets and leases: desktop and web screens for loan rate changes, day basis, statement lines and
      split rules; tax depreciation attributes; leases; the land and building split; the repairs review; market
      values. The calculations and services exist (2026-12-24). Bank review does not call the loan split yet.
- [ ] Bank imports: confidence scores and PDF page retention in the review screen; screens for the import log and
      reversing a whole import (each file's SHA-256, its lines and a batch reversal are kept and work since 2026-12-24).
- [ ] Accounting: opening an entry from a report works from the general ledger only. On the web, Sales by Customer and
      Purchases by Vendor open each name's invoices or bills (2026-12-24); the desktop report doesn't yet.
- [ ] Group companies with their own sign-in or password must still be typed in. Fund amounts and job costs need
      [Fund: id] and [Job: name] tags on entries.
- [ ] Check designer and bank-specific positive pay layouts.
- [ ] AI: in-app model setup, OCR. (MCP tools and actions can be narrowed with AERA_MCP_TOOLS and AERA_MCP_ACTIONS since 2026-12-24.)
- [ ] Web and Android: open the page without a connection; offline use beyond journal entries.
- [ ] Round trip with the real Taxora application.

## Hardening
- [ ] Encryption on by default; outside security review. (Temporary engine files stay unencrypted by owner choice.)
- [ ] Power-loss tests on real hardware and restore on real hardware. (Killed writes that leave a torn file with a
      rollback journal, and 100,000-entry files and 5,000-line bank imports, are tested on Linux since 2026-12-24.)
- [ ] Upgrade and rollback tests beyond the one pre4 file (needs older company files from the owner).
- [ ] A locked, reproducible build and a recorded upstream GnuCash test run.

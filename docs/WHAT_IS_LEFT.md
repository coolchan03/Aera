# What is left to do

As of 2026-12-24. All three CI builds (Windows bundle, Android APK, Windows tests with the GnuCash engine) passed on
commit 88e06e2e. Per-milestone detail: [architecture/milestone-acceptance.md](architecture/milestone-acceptance.md).
Only milestone M01 is formally accepted.

## Ready to do now
- [ ] Publish pre-release v1.0.0-pre5 (the last release is v1.0.0-pre4).
- [ ] Merge PR #26 (owner's decision).

## Needs the owner (what each item waits on, and how to unblock it)
- [ ] Try the app on a real Windows desktop and a real Android phone, including a screen reader and keyboard only.
      How: install the latest Windows build artifact and the APK, try a day's bookkeeping, and note what goes wrong.
- [ ] Choose a distribution licence. Until then releases link build artifacts and attach no binaries.
      How: pick one (the bundled GnuCash is GPL, PySide6 is LGPL) and say which.
- [ ] Buy a code-signing certificate. How: buy an OV or EV code-signing certificate and add it to the build secrets.
- [ ] Market value quote service for assets, if wanted. How: name a service and give its API key; Aera records
      values from any named provider and ships none.
- [ ] Live bank feed. How: create a SimpleFIN Bridge access token and set AERA_SIMPLEFIN_ACCESS_URL.
- [ ] Upgrade and rollback testing beyond pre4. How: send company files made with pre1, pre2 and pre3 (synthetic
      or copies with client data removed).
- [ ] 2026 withholding for DC, DE, MA and NM. How: share each jurisdiction's 2026 withholding guide, or say to read
      the ones on their tax sites. Payroll refuses these until then.
- [ ] Employer HSA contributions in CA, NJ and PA. How: say to read EDD DE 231TP, NJ-WT and PA REV-415 for them.
- [ ] Local income taxes in payroll. How: list the cities or school districts you pay people in.
- [ ] State unemployment returns. How: say which states you file unemployment returns in; each state's own
      return is built from its form and instructions (a quarterly summary by state exists).
- [ ] Direct deposit. How: send a first NACHA file to your bank's test channel and share their acceptance or
      return record.
- [ ] Bank positive pay. How: get your bank's positive pay file layout.
- [ ] Check printing alignment. How: print the test check on your check stock and say how far it's off.
- [ ] E-filing. How: get the IRS (or state) e-file specification and a transmitter or filer code.
- [ ] Text recognition (OCR) for scanned receipts and statements. How: choose an OCR engine to bundle or connect.
- [ ] Taxora round trip. How: run the real Taxora app against an Aera export and share the file it returns.
- [ ] Encryption review. How: choose an outside reviewer; say whether encryption should be on by default.
- [ ] Check payroll and tax form figures against official tables before relying on them.

## Features not built
- [ ] Payroll: HSA limits are checked for 2026 payroll amounts (2026-12-24); months without HSA coverage and
      contributions made outside payroll are not.
- [ ] Loans, assets and leases: desktop and web screens for loan rate changes, day basis, statement lines and
      split rules; tax depreciation attributes; leases; the land and building split; the repairs review; market
      values. The calculations and services exist (2026-12-24), including splitting a loan payment from a bank line;
      bank review has no button for it yet.
- [ ] Bank imports: confidence scores and PDF page retention in the review screen; screens for the import log and
      reversing a whole import (each file's SHA-256, its lines and a batch reversal are kept and work since 2026-12-24).
- [ ] Accounting: opening an entry from a report works from the general ledger only. Sales by Customer and Purchases by
      Vendor open each name's invoices or bills on the web and, by double-click, on the desktop (2026-12-24; the
      desktop part is not yet checked on a real screen).
- [ ] Group companies with their own sign-in or password can be read when their credentials are given for that
      read (2026-12-24); the group screen has no fields to give them yet. An entry's job, project, class
      and fund can be set on it (services and the web API, 2026-12-24) as well as typed as [Job: name] in the
      description; the desktop and web entry screens have no fields for them yet.
- [ ] Check designer (one fixed layout with offsets today).
- [ ] AI: in-app model setup. (MCP tools and actions can be narrowed with AERA_MCP_TOOLS and AERA_MCP_ACTIONS since 2026-12-24.)
- [ ] Web and Android: open the page without a connection; offline use beyond journal entries.

## Hardening
- [ ] Encryption on by default; outside security review. (Temporary engine files stay unencrypted by owner choice.)
- [ ] Power-loss tests on real hardware and restore on real hardware. (Killed writes that leave a torn file with a
      rollback journal, and 100,000-entry files and 5,000-line bank imports, are tested on Linux since 2026-12-24.)
- [ ] A locked, reproducible build and a recorded upstream GnuCash test run.

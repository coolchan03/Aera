# What is left to do

As of 2026-12-24. All three CI builds (Windows bundle, Android APK, Windows tests with the GnuCash engine) passed on
commit 88e06e2e. Per-milestone detail: [architecture/milestone-acceptance.md](architecture/milestone-acceptance.md).
Only milestone M01 is formally accepted.

## Owner answers later on 2026-12-24
- Merge of PR #26 and pre-release v1.0.0-pre5: approved in chat.
- There are no older company files, so upgrade testing from earlier pre-releases is dropped.
- Payroll is in the Houston and Jackson (MS) metro areas: no local income tax to build.
- No SimpleFIN token. Scanning is left to an AI for now (Tesseract is not bundled).
- Design pass: first round done (toolbar, pictured home workflow, money snapshot).
- Wanted: a GitHub Pages version that runs in the browser (new, example or uploaded company; download when done).

## Paused on 2026-12-24 at the owner's request (owner's answers of 16:23 UTC that day)
- [ ] Merge PR #26 into main: the owner said yes. The Windows run with GnuCash passed on commit 03b210be (run
      51624368917); the later commits (licence, web AI server, Delaware, OCR) passed the Linux tests only.
- [ ] Publish pre-release v1.0.0-pre5 after the merge, with the Windows and Android builds attached (GPL 3 now
      allows binaries) and the web version (the source or the Windows bundle, which serves the web page). Then
      publish a new pre-release every so often so a recent build always exists.
- [ ] Texas and Mississippi payroll for clients: Texas has no income tax; check the Texas Workforce Commission
      wage base and quarterly report (Form C-3) and the Mississippi MDES quarterly report, and build each return.
      Mississippi withholding is already in (2026 flowchart). Their sites are now allowed under Network access.
- [ ] Withholding still refused: DC (no 2026 formula found on OTR's site yet), Massachusetts (mass.gov answered
      403), New Mexico (FYI-104 for 2026 found only on a non-state mirror). Delaware was added 2026-12-24.
- [ ] Employer HSA rules for CA, NJ and PA, and a check of California unemployment wages with HSA (EDD DE 231TP).
- [ ] OCR: built 2026-12-24 on Tesseract (receipts on the desktop Documents page and the web Attachments page;
      PDF bank statements import with each line's page kept and the PDF attached). Still to do: bundle Tesseract
      and pypdfium2 in the Windows build, a desktop button to open a line's statement page, and a full suite run.
- [ ] UI closer to QuickBooks Desktop/Online and Slowbooks (github.com/VonHoltenCodes/SlowBooks-Pro-2026, study
      it and reimplement, reusing code only where its licence allows), using the UI UX Pro Max skill
      (github.com/nextlevelbuilder/ui-ux-pro-max-skill). Already built: home screen, several windows, bank
      review in front, sign flip on import with the credit card warning, account merge without renaming,
      inactive items never offered, inactive accounts closed as of their last transaction. Left: a design pass.

## Needs the owner (what each item waits on, and how to unblock it)
- [ ] Try the app on a real Windows desktop and a real Android phone, including a screen reader and keyboard only.
      How: install the latest Windows build artifact and the APK, try a day's bookkeeping, and note what goes wrong.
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
- [ ] Check printing alignment. How: in Checks > Layout, print a sample page on your check stock and move each item
      until it lines up (or say how far it is off).
- [ ] E-filing. How: get the IRS (or state) e-file specification and a transmitter or filer code.
- [ ] Text recognition (OCR) for scanned receipts and statements. How: choose an OCR engine to bundle or connect.
- [ ] Taxora round trip. How: run the real Taxora app against an Aera export and share the file it returns.
- [ ] Encryption review. How: choose an outside reviewer. (Encryption stays off by default: owner decision 2026-12-24.)
- [ ] Check payroll and tax form figures against official tables before relying on them.

## Features not built
- [ ] Bank imports: keeping the PDF page behind each line waits on PDF and scanned statement import (see text
      recognition above). (Suggestions show how sure they are, rule or a percentage from past lines; desktop and
      web show each imported file with its SHA-256 and reverse a whole import, 2026-12-24.)
- [ ] Report drill-down on a real screen: summary to ledger to entry, customer or vendor to their invoices or bills,
      and a job, project, class or fund amount to its entries all work on the web and desktop (2026-12-24), tested
      offscreen only.
- [ ] Web and Android: offline use beyond journal entries. (The web page opens without a connection from the
      device's copy and writes journal entries for the last company to send later, 2026-12-24. Browsers keep that
      copy only over https with a trusted certificate or on the same computer; over plain http on a home network,
      and in the Android app, the page still needs the connection to open.)

## Hardening
- [ ] Outside security review. (Encryption stays off by default and temporary engine files stay unencrypted, both by
      owner choice.)
- [ ] Power-loss tests on real hardware and restore on real hardware. (Killed writes that leave a torn file with a
      rollback journal, and 100,000-entry files and 5,000-line bank imports, are tested on Linux since 2026-12-24.)
- [ ] A locked, reproducible build and a recorded upstream GnuCash test run.

# What is left to do

## 2026-12-25 release version (1.0.0-pre8; Android 0.5.0, versionCode 5)

- Release version bump from the verified third-pass tree: app `1.0.0-pre8`, Android `0.5.0` (`versionCode` 5),
  updated registry, SBOM, tests and build metadata. The local Android debug build and emulator smoke evidence is
  for Android `0.4.0` (`evidence/android-0.4.0-2026-12-25.md`); the new version is built by GitHub Actions.

## 2026-12-25 third-pass follow-up (version 1.0.0-pre7; Android 0.4.0)

Done in this follow-up (details: [audit/2026-12-25-remediation.md](audit/2026-12-25-remediation.md), review:
[security/2026-12-25-independent-review.md](security/2026-12-25-independent-review.md),
[feature-registry.json](feature-registry.json)):
- Itemized invoice and bill lines with a saved inventory item post stock movements and COGS (invoice) or stock at
  cost (bill) in the same posting on desktop and web. Blank item references stay free text. Credit notes on
  item-linked documents are refused, and a posted item-linked document has no automatic reversal yet; reverse
  the ledger entries with a manual journal entry and adjust stock separately.
- Inventory void: desktop and web Inventory pages void the latest posted manual movement for an item with a
  reversing entry. Document movements, earlier movements, repeated voids and unposted movements are refused.
- Bank line edit: desktop and web Bank review edit the date, amount or description of an unmatched or
  categorised imported line. Matched or posted lines are refused; no separate edit history is kept.
- Web screens (also opened by the Android app): Itemized documents, Inventory, Loan tools, Leases,
  Tax depreciation, Assets/property tools and State returns, plus the bank-line edit in the Banking panel.
  Route tests (`tests/test_web_screens.py`, `tests/test_web_flows.py`) cover the loan review/post success,
  lease commencement/payment/cost/postjournal/tieout, tax delete and market-value actions with a controlled engine.
- Permissions: guards inside the main record-level domain write helpers, request scope around authenticated web
  API dispatch, and the desktop SimpleFIN typed-URL sync now needs `reconcile` in the domain function itself.
  Loan approvers are bound to the desktop session or web request user. The local SimpleFIN credential file
  helpers still rely on their callers for role checks.
- Browser edition: companies with users require sign-in; the local token stops working once users exist;
  the first non-admin user must be created by the owner through `/api/users`. Tested in Python request paths;
  the sign-in screen change passed node syntax checks and static tests, not a real Chromium/Pyodide click-through.
- Android: debug APK (0.4.0, versionCode 4) built from the final tree and smoke-run on an API 34 emulator
  (address, sign-in, home, menu, journal, Back). The rerun confirmed the home screen no longer shows the server
  absolute path. Evidence: `evidence/android-0.4.0-2026-12-25.md`. The debug key is not a release identity, the
  toolchain was deleted, and the smoke covers only that path on an emulator (no real device, no release-signed APK).
- Release tooling: CycloneDX SBOM (`docs/release/sbom.cdx.json`), feature registry, release manifest and
  verifier, signing guide, release checklist, external-review package and a manual GitHub Actions release
  workflow (not run from this revision).
- Second same-workspace AI review pass: fixed the desktop SimpleFIN permission bypass, loan approver binding in
  request scope, web lease-modification meaning/term limit and incorrect registry claims. After the review,
  route tests were added for the remaining web posting actions and the Android smoke was rerun on the final tree.
  Not an outside review.

Still open or blocked:
- Live SimpleFIN acceptance with a real token; the credential file is plaintext JSON with `0600` permissions and
  no Windows ACL check.
- Windows build with bundled Tesseract/PDFium and a real Windows OCR run; Tesseract was not installed here and
  the release workflow has not been run.
- Native GnuCash 5.17 posting round trip for the new postings (native tests skipped here).
- Signed Windows installer and release-signed Android APK (no certificate or release keystore); real Windows and
  Android device checks; a real Chromium/Pyodide click-through of the new browser sign-in flow.
- An outside human or firm security review (`docs/security/external-review-package.md` is preparation only).
- Stock return / credit-note reversal for posted item-linked documents, and dual-control loan-split approval
  (not built by design).

## 2026-12-25 second pass (version 1.0.0-pre7; Android 0.4.0)

Done in this pass (details and evidence: [audit/2026-12-25-remediation.md](audit/2026-12-25-remediation.md),
review record: [security/2026-12-25-independent-review.md](security/2026-12-25-independent-review.md)):
- Inventory posting (desktop): `inventory_posting.py` and Inventory page post receipts, issues and adjustments
  through the ledger with item costing and a ledger reconciliation view. Not added to web or Android screens.
- Itemized invoice and bill editors (desktop): line grid, tax, discount, terms, drafts, approval, void and
  print preview, posted through the single ledger. An item reference is printed only; it does not post
  inventory or COGS.
- SimpleFIN: setup-token claim, redirects, retries, error redaction, per-company `0600` credential store;
  desktop Link SimpleFIN and saved-credential sync; web status, connect, revoke, sync endpoints and panel;
  linking, revoking and typed-URL sync need `reconcile`; saved-credential or server-environment sync needs
  `records`. Live provider acceptance was not run (no token).
- OCR: Windows packaging wiring for bundled Tesseract and pypdfium2, licence files, and a Bank review
  Statement page button with a review-only statement viewer. Windows build and Tesseract were not run here.
- Loan auto-split (desktop): review dialog with approve, post and undo; approver is bound to the signed-in
  user and posting needs `post` + `records`. No dual-control second approver.
- Lease/tax/property (desktop): lease wizard, lease accounting views, book-vs-tax, property preview,
  repair review and market values.
- Texas Form C-3 and Mississippi UI quarterly payroll worksheets (desktop Taxes page): worksheets only,
  no e-file and no SSN storage.
- Roles: server and service permission checks (admin/manager/accountant/user), payroll GET routes fixed,
  SimpleFIN permissions tightened. At that pass browser edition had no accounts (added in the third pass).
- Independent review: the `freebuff-auditor` AI agent in the same workspace (not an outside human or firm)
  found one High and several Medium issues. The High payroll leak and the Medium permission, credential-scope
  and approver-binding findings were fixed. Remaining risks are listed in the review record.

Still open from this pass:
- New desktop flows (inventory posting, itemized editors, loan review, new lease/tax/property dialogs, TX/MS
  worksheets) are not in the web/browser or Android screens.
- Itemized documents do not post inventory or COGS from an item reference.
- Live SimpleFIN acceptance with a real token; the credential file is plaintext with `0600` permissions and
  no Windows ACL check.
- Windows build with bundled Tesseract/PDFium and a real Windows OCR run; Tesseract was not installed here.
- Native GnuCash posting round trip for the new postings (native tests skipped here).
- Complete role checks inside pure domain helpers (most rely on service/route checks), and dual-control
  for loan-split approval (not built by design).
- An outside human or firm security review.
- Windows and Android release builds from this revision, and real-device checks.
- Per-line editing of an OCR/PDF-imported bank line date or amount.

## 2026-12-25 audit remediation pass, first pass (version 1.0.0-pre6; Android 0.3.0)

Done in this pass (details and evidence: [audit/2026-12-25-remediation.md](audit/2026-12-25-remediation.md)):
- Browser P0 fixes: no work-file deletion, non-colliding names, safe upload rollback, unsaved-change guard, IndexedDB
  recovery copy with Resume, File System Access save where supported, beforeunload warning, xml_engine supported subset.
- Security-state indicator on desktop Company page, web header/Company page and browser; version reported on web.
- Desktop assets/loans tables with search and sorting; grouped filterable settings; conspicuous nonposting inventory
  banner; web inventory hint; Android font scaling, state restore and renderer-crash handling; pages CI runs browser tests.

Items listed as open after this first pass were taken up in the second pass above; the list below applies unless
an item names a 2026-12-25 pass.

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
      PDF bank statements import with each line's page kept and the PDF attached). Windows packaging wiring for
      Tesseract and pypdfium2, and the Bank review Statement page button, were added 2026-12-25. Still to do:
      build and try the Windows bundle, and a full OCR run on Windows.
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
- [ ] 2026 withholding for DC. How: share the District's 2026 withholding guide, or say to read it. (Delaware was
      added 2026-12-24; Massachusetts and New Mexico on 2026-12-27 from the implementation manual in
      docs/reference. Their publications still need to be read against the code.)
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

# What is left to do

## 2026-12-29 follow-up pass (version 1.0.0-pre8; Android 0.5.0, versionCode 5)

Done and verified on 2026-12-29 on Linux with synthetic fixtures (details and counts in `PROGRESS.md`):
- **Employer HSA state rules** from primary sources (`evidence/hsa-state-sources-2026.json`): California
  (EDD DE 231TP) includes employee and employer HSA contributions in PIT wages, PIT withholding and UI/ETT
  wages; New Jersey (NJ-WT, TB-39(R)) adds employer HSA to state wages and withholding and keeps employee
  cafeteria-plan HSA in wages; Pennsylvania (PIT-06-005, REV-415) excludes employer HSA and cafeteria-plan
  employee HSA from state wages. CA and NJ state withholding and W-2 box 16 follow those rules; CA SUTA wages
  now include employer HSA. California SDI is not computed. NJ and PA unemployment wage treatment was not read
  and is unchanged.
- **Report-to-split drill-down**: every general ledger entry popup (desktop and web) and job, project, class or
  fund drill text now shows the source split IDs (`command_id:index`), and `report_entries` carries `split_ids`.
  A new acceptance test traces P&L, balance sheet, trial balance, general ledger, cash flow and tag report cells
  back to saved splits and amounts (`tests/test_report_to_splits.py`, updated UI and route tests).
- **Cash/tax basis fixtures**: prepayment revenue, inventory purchase bill, merchant fee bill, and report net
  income feeding tax-basis presentation with caller adjustments and draft payroll estimates
  (`tests/test_cash_basis.py`, `tests/test_cash_basis_expense.py`, `tests/test_tax_basis_presentation.py`).
- **Docs**: current status reconciled here and in `docs/feature-registry.json`; today's payroll and report items
  are checked below. Older architecture notes are marked as historical records.

Still open or unverified: report drill-down on a real display (offscreen and route tests only); offline use in the
web page and Android beyond journal entries; and the owner, external and Windows/Android items listed below.

## 2026-12-28 feature-completion pass (version 1.0.0-pre8; Android 0.5.0, versionCode 5)

Done and verified on 2026-12-28 on Linux with synthetic fixtures (details and counts in `PROGRESS.md` and
`docs/feature-registry.json`):
- **SimpleFIN archived indefinitely** by owner decision. `docs/archive/SIMPLEFIN.md` keeps the reference; the
  registry status is `archived`. Live-provider testing is no longer a release requirement.
- Itemized invoice/bill credit returns and posted item-linked document reversal, with over-return, early-return,
  insufficient-stock and repeat/void refusals; itemized and inventory desktop/web screens updated.
- Checks: named check layouts, calibration offsets, PDF/test page, check-book conversion to layouts; positive pay:
  delimited/fixed-width bank profiles, strict validation, profile libraries, atomic exports and desktop/web screens.
- Vehicles: persisted vehicles/trips, evidence hashes, annual CSV/PDF reports, expense comparison, durable
  mileage-vs-actual claims with lock rules and ledger tie-out; desktop/web screens.
- Payroll/tax: 2026 withholding coverage for all 50 states and DC (42 wage-tax jurisdictions, 9 no-wage-tax states),
  direct-deposit NACHA validation, and final TX/MS worksheets with no e-file features.
- OCR/statements: stronger statement/receipt parsing with unresolved-row flags, fail-closed PDF import, saved
  correction history, desktop/web statement review and viewer. Tesseract 5.5.6 ran on Linux; the Windows bundle
  was not built here.
- Browser: GnuCash record preservation, encrypted open/reopen, Pyodide PBKDF2 fallback, backup/AI/OCR/archive
  behaviour and a real Chromium/Pyodide click-through (`evidence/browser-chromium-2026-12-28.txt`).
- Web/Android parity: new web screens and routes (checks/positive pay, vehicles, statement corrections, Taxora
  return import, expanded AI proposals), non-admin backup path redaction and restore confinement, and Android
  full-edition WebView capabilities documented and statically checked. No real Android device run was done in
  this pass.
- AI/LLM/Atlas: Ollama and OpenAI-compatible/Atlas providers, owner-only API-key file, redaction and setup checks,
  journal proposals, batch bank-line categorisation and expanded scoped MCP tools. No live model server was run.
- Backup/upgrade: fsync, permissions, staged verify, source-change refusal and killed-process power-loss
  checkpoints for migration, backup and restore; synthetic pre4 multi-group fixture. No real hardware power cut.
- Taxora: export, schema, strict return import, idempotent retry, tax-only overlays and synthetic round trip;
  the real external Taxora app is absent, so interoperability is unverified.
- GnuCash: pinned headless 5.17 Linux build, upstream CTest 87/87, binding probe, fresh reproducible rebuild and
  Aera native round trip (116 passed including XML engine tests). Windows MSYS2/UCRT64 engine build remains open.

Still open or unverified: Windows desktop build with bundled OCR and Windows GnuCash engine; signed Windows
installer and release-signed Android APK (no certificates/keystore); real Android device, real printer/check
stock and bank positive-pay acceptance; real Taxora application; live AI model server; real hardware power loss;
real outside human/firm security review. Windows remains a separate verification environment.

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

Items listed as open after this first pass were taken up in the second pass above. The older sections below are
historical records; the 2026-12-28 section at the top gives the current status.

As of 2026-12-24. All three CI builds (Windows bundle, Android APK, Windows tests with the GnuCash engine) passed on
commit 88e06e2e. Per-milestone detail: [architecture/milestone-acceptance.md](architecture/milestone-acceptance.md).
Only milestone M01 is formally accepted.

## Owner answers later on 2026-12-24 (historical input; see 2026-12-28 status above)
- Merge of PR #26 and pre-release v1.0.0-pre5: approved in chat.
- There are no older company files, so upgrade testing from earlier pre-releases is dropped.
- Payroll is in the Houston and Jackson (MS) metro areas: no local income tax to build.
- No SimpleFIN token. Scanning is left to an AI for now (Tesseract is not bundled).
- Design pass: first round done (toolbar, pictured home workflow, money snapshot).
- Wanted: a GitHub Pages version that runs in the browser (new, example or uploaded company; download when done).

## Paused on 2026-12-24 at the owner's request (historical snapshot; current status is the 2026-12-29 section above)
- [ ] Merge PR #26 into main: the owner said yes. The Windows run with GnuCash passed on commit 03b210be (run
      51624368917); the later commits (licence, web AI server, Delaware, OCR) passed the Linux tests only.
- [ ] Publish pre-release v1.0.0-pre5 after the merge, with the Windows and Android builds attached (GPL 3 now
      allows binaries) and the web version (the source or the Windows bundle, which serves the web page). Then
      publish a new pre-release every so often so a recent build always exists.
- [x] Texas and Mississippi payroll worksheets: built and tested on 2026-12-28 (Texas Form C-3 and Mississippi
      MDES quarterly worksheets, no e-file). State unemployment returns remain an owner item below.
- [x] Withholding for DC, DE, MA and NM: built and tested on 2026-12-28; all 50 states and DC now have 2026
      coverage (42 wage-tax jurisdictions, 9 no-wage-tax states).
- [x] Employer HSA rules for CA, NJ and PA, and a check of California unemployment wages with HSA (EDD DE 231TP):
      built and tested on 2026-12-29 (CA DE 231TP, NJ-WT/TB-39(R), PA PIT-06-005/REV-415;
      `evidence/hsa-state-sources-2026.json`).
- [x] OCR: built and tested on Linux with Tesseract 5.5.6 on 2026-12-28 (receipts, PDF bank statement pages and
      attachment, statement review, correction history and viewer). Building and trying the Windows bundle and a
      full OCR run on Windows remain open (see owner items).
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
- [x] Live bank feed: archived indefinitely by owner decision on 2026-12-28; no SimpleFIN token is needed.
- [x] Upgrade and rollback testing beyond pre4: dropped by owner decision on 2026-12-24 (no older company files).
      A synthetic pre4 company fixture is tested for upgrade, backup and restore.
- [x] 2026 withholding for DC, DE, MA and NM: built and tested on 2026-12-28.
- [x] Employer HSA contributions in CA, NJ and PA: done on 2026-12-29 (CA DE 231TP, NJ-WT/TB-39(R), PA
      PIT-06-005/REV-415; `evidence/hsa-state-sources-2026.json`).
- [ ] Local income taxes in payroll. How: list the cities or school districts you pay people in.
- [ ] State unemployment returns. How: say which states you file unemployment returns in; each state's own
      return is built from its form and instructions (a quarterly summary by state exists).
- [ ] Direct deposit. How: send a first NACHA file to your bank's test channel and share their acceptance or
      return record.
- [ ] Bank positive pay. How: get your bank's positive pay file layout.
- [ ] Check printing alignment. How: in Checks > Layout, print a sample page on your check stock and move each item
      until it lines up (or say how far it is off).
- [ ] E-filing. How: get the IRS (or state) e-file specification and a transmitter or filer code.
- [x] Text recognition (OCR) for scanned receipts and statements: built and tested on Linux with Tesseract 5.5.6
      on 2026-12-28; the Windows bundle and a full Windows OCR run remain open under the real Windows test above.
- [ ] Taxora round trip. How: run the real Taxora app against an Aera export and share the file it returns.
- [ ] Encryption review. How: choose an outside reviewer. (Encryption stays off by default: owner decision 2026-12-24.)
- [ ] Check payroll and tax form figures against official tables before relying on them.

## Features not built
- [x] Bank imports: keeping the PDF page behind each line is built and tested on 2026-12-28. PDF statements
      import with each line's page kept and the PDF attached, and the desktop/web statement viewer opens the
      page behind a saved line. (Suggestions show how sure they are, rule or a percentage from past lines; desktop and
      web show each imported file with its SHA-256 and reverse a whole import, 2026-12-24.)
- [ ] Report drill-down on a real screen: summary to ledger to entry, customer or vendor to their invoices or bills,
      and a job, project, class or fund amount to its entries all work on the web and desktop (2026-12-24), tested
      offscreen and by route tests only. Entry and tag detail now show source split IDs (`command_id:index`),
      checked by tests on 2026-12-29; a real-display check is still open.
- [ ] Web and Android: offline use beyond journal entries. (The web page opens without a connection from the
      device's copy and writes journal entries for the last company to send later, 2026-12-24. Browsers keep that
      copy only over https with a trusted certificate or on the same computer; over plain http on a home network,
      and in the Android app, the page still needs the connection to open. Other screens are not cached for
      offline use.)

## Hardening
- [ ] Outside security review. (Encryption stays off by default and temporary engine files stay unencrypted, both by
      owner choice.)
- [ ] Power-loss tests on real hardware and restore on real hardware. (Killed writes that leave a torn file with a
      rollback journal, and 100,000-entry files and 5,000-line bank imports, are tested on Linux since 2026-12-24.)
- [x] A locked, reproducible build and a recorded upstream GnuCash test run on Linux 5.17 (2026-12-28:
      87/87 upstream tests, fresh reproducible rebuild, 116 Aera native tests). The Windows MSYS2/UCRT64 engine
      build remains open.

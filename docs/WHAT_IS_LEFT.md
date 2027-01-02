# What is left to do

## Handoff, 2027-01-02 02:45 UTC: work moves to Claude Duet
The owner asked for further Aera work to run in Claude Duet. The Claude Code session that worked on it has stopped,
its hourly timer is switched off and its pending check is cancelled.

- Releases: 1.0.0-pre71 was published, as were pre72, pre73 and pre74 (latest; six files; Windows native gate
  passed, run 53232524741). Nothing is being built or released now. Nothing merged is waiting for a release.
- Open pull request: #108, "Let a company add its own kinds of tag", from another session. It overlaps the single
  "Custom" field released in pre73. Reconcile the two before merging it.
- Next: the MASTER_PLAN.md items in docs/AUDIT.md. (#108 was merged with the Custom field on the Claude Duet branch,
  and backups while Aera is closed were added there, 2027-01-02.) The last pass checked spreadsheet formula text and PDF markup
  in exports and found nothing further after pre74.
- Release steps: bump the version as in the pre74 commit, run the full tests, merge, then dispatch release.yml with
  publish=true and windows-native-gate.yml. Check the gate result; release.yml does not run all of it.

## 2027-01-01: waiting on the owner
Current list. The dated sections below are history and parts of them are out of date.

| Waiting on | How to unblock it |
|---|---|
| Android updates keeping your data | Add the signing key (sent earlier as a zip) to the repository's Actions secrets |
| Signed Windows installer | Buy a code-signing certificate and add it to the build secrets |
| Live bank feed (SimpleFIN) | Create a SimpleFIN Bridge token and give it to Aera |
| Direct deposit and positive pay | Send your bank's positive pay layout; run a test NACHA file through its test channel |
| E-filing (IRS, SSA, states) | Get transmitter or filer codes; attach SSA's 26efw2.pdf |
| 2027 withholding for AL, AR, GA, HI, LA, MD, ME, ND, NM | Attach each state's 2027 guide (see SOURCE_SEARCH_2027.md) |
| Device, screen reader and keyboard testing | Try the released apps and report what goes wrong |
| Security review | Choose an outside reviewer |
| Taxora round trip | Open an Aera export in the real Taxora |
| `UNFINISHED_WORK.md`, `BACKEND_CHECKLIST.md` | Not in the repository; attach them if they exist |

Not blocked, not built: multi-currency
books (owner said what works now is enough); Plaid; further
design changes beyond the QuickBooks-style menus, icon bar and Home page on the desktop and, on the web, the
Recent menu, Alt+D for the theme and register columns that move and resize (2027-01-02).

Brought up to date 2027-01-01. Finished work is in `docs/AUDIT.md` and `PROGRESS.md`; the order of the next work is in
`docs/BASELINE_2027-01-01.md`. Only milestone M01 is formally accepted
([architecture/milestone-acceptance.md](architecture/milestone-acceptance.md)).

## Needs the owner or something from outside
- [ ] Try the app on a real Windows desktop and a real Android phone, with the keyboard only and with a screen reader.
- [ ] A code-signing certificate for Windows and a release key for Android. Builds are unsigned or debug-signed.
- [ ] An outside security review (`docs/security/external-review-package.md` is ready to send). Passwords on company
      files are optional by owner decision.
- [ ] A live bank feed: a SimpleFIN token. The token is stored in a plain file readable only by the user.
- [ ] Direct deposit: your bank's answer to a first test file. Positive pay: your bank's file layout.
- [ ] Check printing: a sample page on your check stock.
- [ ] E-filing. SSA's W-2 file specification refuses this environment, and the IRS schemas need an e-Services account
      and a transmitter code. Nothing is e-filed today.
- [ ] A market value service for assets, if wanted.
- [ ] Company files made with pre1 to pre3, if upgrades from them matter (the owner said on 2026-12-24 there are none).

## Waits on a publication
- [ ] 2027 withholding for AL, AR, GA, HI, LA, MD, ME, ND and NM (Vermont added 2027-01-02), and five unemployment wage bases
      ([SOURCE_SEARCH_2027.md](SOURCE_SEARCH_2027.md)).
- [ ] The final Massachusetts Circular M for 2027.
- [ ] 2027 IRS and state forms. The Texas, Mississippi and Delaware returns for 2027 follow the 2026 lines and say so.

## Not built
- [ ] Multi-currency books. There is an exchange gain or loss worksheet only.
- [ ] State unemployment returns on the state's own lines for states other than Texas, Mississippi and Delaware
      (every other state now gets a plain quarterly worksheet from the DOL wage base, to copy onto its own form; 2027
      needs that state's confirmed base), and upload files other than Texas,
      Mississippi and Delaware (Delaware has both the paid leave CSV and the unemployment .txt file).
      Delaware's unemployment file layout gives no line endings or money format; Aera writes cents and CR LF as
      SSA TIB(4), which it refers to, says. Check the first upload with the Division of Unemployment Insurance.
- [ ] One paycheck split between states: each state's share is withheld by that state's own rules and shown on the
      stub and W-2. Not yet: credits a home state gives for tax paid to another state, reciprocity agreements,
      and state returns or upload files counting only the main state's share.
- [ ] Using Aera offline on the web and Android: journal entries and any form opened once before (bills, invoices,
      checks and the rest) can now be filled in without a connection and sent later, and a form sent twice is done
      once. Not yet: reading the registers and reports offline, and forms never opened on that device.
- [ ] Owner, partner and shareholder records, and expenses by vehicle, for the Taxora export. The export says they are
      unavailable.

## Hardening
- [ ] Power-loss and restore tests on real hardware.
- [ ] A locked, reproducible build and a recorded upstream GnuCash test run.
- [ ] OCR on a real Windows computer with the bundled Tesseract.

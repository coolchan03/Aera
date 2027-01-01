# Audit and gap list

Working list for the improvement passes. Accounting, reporting and bookkeeping come before payroll.

## Done
- 2026-12-30 pass 1: static check (undefined names), month-of-bookkeeping walk-through with ledger tie-outs,
  every desktop button, spelling. Fixed: sales receipts charging no tax; ledger and reversals showing internal
  IDs; trial balance without debit and credit columns; unsorted accounts; "-0.00"; duplicate customer names;
  unreadable message when voiding an invoice payment; four desktop buttons passing the click flag as data.
  Added: printed invoice or bill.

- 2026-12-30 pass 2: added copy invoice or bill, memorized transactions, pay several bills, bad debt write-off,
  sales by item and purchases by item.

- 2026-12-30 pass 3: added find, receive payments across invoices, company information on printed documents,
  opening balances.

- 2026-12-30 pass 4: checked loan, straight-line, MACRS, FIFO/LIFO/average figures against hand-worked values and
  a backup-and-restore round trip (all matched). Added due dates from terms, early-payment discounts, products and
  services list, credit limits.

- 2026-12-30 pass 5: audited closed periods; fixed half-saved payments, copies and receipts.

- 2026-12-30 pass 6: only managers and administrators can change credit limits and company information; the
  invoice screen fills in listed products.

- 2026-12-30 pass 7: audited attachments (deleting one now needs a manager); added discounts on bills and packing
  slips.

- 2026-12-30 pass 8: bank reconciliation over two months and the desktop banking screens with real lines (no
  faults found); added the reconciliation report.

- 2026-12-30 pass 9: missing, mistyped and junk input to all 98 web addresses; every request was refused without a
  crash; raw programming messages replaced.

- 2026-12-30 pass 10: tried every web address and screen action as an ordinary user. Closing a period and entering
  opening balances now need a manager.

- 2026-12-30 pass 11: reports agree with each other on a mixed set of books; every report exported to CSV,
  spreadsheet and PDF. Fixed statement and invoice spreadsheet export and formula text in exports.

- 2026-12-30 pass 12: added import of customers and vendors from CSV and QuickBooks IIF.

- 2026-12-30 pass 13: item import from CSV and QuickBooks IIF into the products list.

- 2026-12-30 pass 14: price levels, sales reps, ship-to, logo, unpaid invoice import, 1099/W-9 report,
  positive pay, .qbo, local AI server no longer goes through a proxy.

- 2026-12-30: android-apk emulator check had failed at random on 11 of the day's runs: Play services restarts
  killed the app. Fixed by testing on a plain Android image. Every pass must check the android-apk and pages
  workflows as well as release.yml.

- 2026-12-30 pass 15: bank import, match, exclude, add, post and reconcile checked against the ledger.

- 2026-12-30 pass 16: loan split from a bank line matched the ledger; SimpleFIN failure message fixed.

- 2026-12-30 pass 17: estimate and purchase order partial conversion; fixed silently ignored amount.

- 2026-12-30 pass 18: inventory buy/sell/return/void flows tied to the ledger (no change needed). Added sales
  tax on estimates (rate and tax account on the order).

- 2026-12-30 pass 19: budgets now take account names; comparison limited to income/expense (and budgeted)
  accounts in the budget's years.

- 2026-12-30 pass 20: voided entries now leave job costs, funds and by-tag reports.

- 2026-12-30 pass 21: added pay sales tax, make deposits, printed estimates and purchase orders, inventory
  valuation; income budgets are positive; desktop takes a due scheduled backup on open. The earlier "scheduled
  backups" and "job profit" gaps were already covered except for running the backup (now done).

- 2026-12-30 pass 22: added Post depreciation and Sell or scrap an asset (both post to the ledger). Book
  depreciation is straight-line with a full first year; monthly or prorated depreciation is not offered.

- 2026-12-30 pass 23: lease, loan, accrual and mileage postings can be posted again after a void or delete.
  Entries posted before this version stay marked as posted.

- 2026-12-31 pass 24: voiding or deleting an entry releases its bank line (unless reconciled).

- 2026-12-31 pass 25: year rollover. Web report dates and tax year defaults follow the date; the 2027 employer
  tax estimate no longer crashes. Open: Delaware's 2027 state holidays are not in the deposit calendar, and the
  official payroll forms are the 2026 ones.

- 2026-12-31 pass 26: Unmatch button for matched bank lines (desktop and web); reconciled and posted lines refuse.

- 2026-12-31 pass 27: report date periods (desktop, web). Posted invoices, bills and payments cannot be voided or
  edited from the journal; a credit note or refund is the way, and tests cover it. No one-step "Void invoice" yet.

- 2026-12-31 pass 28: sales and purchase reports vs credits. Credit notes and returns now reduce sales by customer,
  item and rep; write-offs and discounts taken do not. A posted invoice is cancelled with a full credit note.

- 2026-12-31 pass 29: exported every report in all formats on the test company (no failures). PDF money columns
  right-aligned with bold totals; spreadsheet column widths, bold headings and two decimals; positive pay payee
  names cannot run as formulas. HTML export is still unstyled.

- 2026-12-31 pass 30: payroll postings vs ledger. Paying liabilities now includes Medicare and state income tax
  withheld; reversing a run undoes the posted entry even if accounts were remapped.

- 2026-12-31 pass 31: loan payment void and re-entry checked against the ledger (correct, now tested); HTML report
  exports styled. Gap: a saved bank reconciliation cannot be undone (needs an engine operation to clear flags).

- 2026-12-31 pass 32: "Undo reconciliation" (newest one for the bank account), desktop and web. The GnuCash
  worker path is tested only on Windows in the release run. The gap noted in pass 31 is closed.

- 2026-12-31 pass 33: ran the Windows native engine suite (`windows-native-gate`), which the release workflow does
  not run. Undo reconciliation passed on real GnuCash; one stale report test updated for the Debit/Credit and
  "Other account" columns. Web screen actions checked for role permissions. Dispatch that workflow on the working
  branch after any change to the engines or reports.

- 2026-12-31 pass 34: budgets (fill from actuals; two silent entry errors fixed). Cash-flow forecasts and
  multi-user permissions not yet re-audited.

- 2026-12-31 pass 35: forecasts (quiet months now counted). Role permissions reviewed; no change. The "user"
  role can post and record write-offs and finance charges: limiting those is a question put to the user.

- 2026-12-31 pass 36: asset, loan and lease posting reviewed; nothing wrong found. Added the vendor's bill
  number with a duplicate check. Gap: itemized bills have no such field.

- 2026-12-31 pass 37: vendor's bill number on itemized bills (closes the pass 36 gap).

- 2026-12-31 pass 38: vendor's bill number on the printed bill and in Search.

- 2026-12-31 pass 39: Windows native suite passed on pre46. Checks can now post to the ledger and void reverses
  the posting. Attachments and entry tags not yet re-audited.

- 2026-12-31 pass 40: attachments and entry tags reviewed against the ledger (reversed tagged entries net out);
  nothing wrong found. Added a general ledger for all accounts.

- 2026-12-31 pass 41: Windows native suite passed on pre48. Memorized entries no longer repeat voided ones.
  Account merge moves saved references; nothing wrong found.

- 2026-12-31 pass 42: voided entries checked in opening balances, deposits and bank matching; two fixes.

- 2026-12-31 pass 43: sales receipts, deposits and sales tax payment reviewed; nothing wrong found. Added
  account and contact list reports. A sales receipt cannot be voided in one step (credit note or refund only).

- 2026-12-31 pass 44: Windows native suite passed on pre51. Refunds now leave the account the payment went
  into; added cancelling a sales receipt.

- 2026-12-31 pass 45: Windows native suite passed on pre52. Cash-basis profit after a cancelled receipt nets to
  zero; sales reports take credits off. Added the Audit Trail report.

- 2026-12-31 pass 46: Windows native suite passed on pre53. CSV and XLSX exports already block formula
  injection. Made typed amounts consistent (thousands separators accepted, misplaced commas refused); the
  register test that expected "1,000.00" to be refused was changed with the rule.

- 2026-12-31 pass 47: postings already record the signed-in user; period lock now does too. Two outdated
  messages corrected. Windows native suite passed on pre54.

- 2027-01-01 pass 48: year rollover. Pay runs passed tax year 2026 whatever the pay date; fixed, with a test
  through the pay run service (earlier 2027 tests called the calculator directly and missed it). Reconciliation
  changes now run to today. The pre55 release failed on a test that assumed the current year was 2026.

- 2027-01-01 pass 49: year-end reports checked; balance sheet splits earlier years from current earnings.
  Windows native suite passed on pre56.

- 2027-01-01 pass 50: 1099 totals now leave out card payments and take off refunds. Windows native suite
  passed on pre57.

- 2027-01-01 pass 51: aging as of a past date now leaves out later credits and refunds. Windows native suite
  passed on pre58.

- 2027-01-01 pass 52: check printing (long words, unprintable letters, fractional cents, who voided).
  Windows native suite passed on pre59. Not tried: printing on check stock.

- 2027-01-01 pass 53: bank file import (US dates and amounts, card QIF, OFX names). Separate debit and
  credit columns are handled by the column-picking import (an earlier note here said otherwise).

- 2027-01-01 pass 55: column-picking import refused decimal commas. Left alone while PR #88 (another
  session) is open: credits, reconciliation, Taxora, state payroll.

- 2027-01-01 pass 56: "$" amounts in the saved lists (credit limits, products, price levels).

- 2027-01-01 pass 57: every comma-stripping amount parser now uses amounts.plain. Report export checked;
  known limit: PDF export cannot draw letters outside Western European fonts.

- 2027-01-01 pass 58: Make deposits nets refunds out of waiting items; budget amounts take commas. Windows
  native suite passed on pre64.

- 2027-01-01 pass 59: search by amount; cents check on multi-bill payment. Windows native suite passed on
  pre65.

- 2027-01-01 pass 60: backup rotation now only counts and removes the same company's backups. Windows native
  suite passed on pre66.

- 2027-01-01 pass 61: nothing to change. Random sales, bills, payments, credits, refunds, write-offs and
  voids (100 runs): receivable and payable accounts matched aging, and cash and accrual profit agreed once
  paid. Password change and backup restore read through.

- 2027-01-01 pass 62: stock return costing matched movements of other documents by return number. Random
  stock runs now keep the inventory account equal to stock value.

- 2027-01-01 pass 63: pre68 release failed only because pycparser 3.13 appeared (transitive libraries are not
  pinned, so a new one makes the SBOM check fail until it is regenerated). Sales and purchase reports now date
  credits by their own entry.

- 2027-01-01 pass 64: year rollover checked (statements correct). Trial balance now closes earlier years into
  one line like the balance sheet (released in pre69). Date presets, month-end schedules and budget drafts
  read through; no change.

- 2027-01-01 accounting, payroll and Taxora pass: see `docs/BASELINE_2027-01-01.md` for findings and fixes, and
  `PROGRESS.md` for the test counts. Windows native suite passed.

- 2027-01-01 pass 65: merged PR #88 and audited it (credits stress-tested against ledger, aging, statements and
  sales reports; web sweep 79 screens, 47 reports, 0 problems). Sales by rep now subtracts credits on account.

- 2027-01-01 pass 66: web register columns can be hidden (desktop already could); tags on one account's line of
  an entry; "Total and percent" columns on profit and loss and balance sheet.
  NOT YET RELEASED (pre70 was building): release as pre71 with release notes for these three. Fixed a
  random failure in test_taxora_page (it could pick a heading account).

- HOLD (2027-01-01 18:20 UTC): do not release pre71 until the owner chooses between the line tags merged in PR
  #104 (by account) and open PR #103 from the other session (by line; saved format differs). Asked in chat.

## MASTER_PLAN.md requirements not met (checked by code search on 2026-12-30; not a full acceptance run)
- Report designer: custom columns are limited to periods and percent; formulas are calculated rows only.
- Custom dimensions. (A line of an entry is tagged by account; two lines on one account share a tag.)
- Scheduled backups run only when the desktop app opens the company (no background scheduler).
- Encryption by default for company files; passwords are optional.
- Plaid feeds. Positive pay is a generic list, not any bank's layout.
- Native GnuCash, Windows installer signing, device, accessibility and security gates (need outside parts).

## To audit next
- How customer deposits not used on an invoice should count on the cash basis.

## Cannot be done from here
- E-filing, code-signing certificates, an outside security review, testing on physical devices.

# SlowBooks Pro: UI behaviour review for Aera (clean-room)

Source: SlowBooks' own feature documentation (docs/features.md) read at its published
head. Written in our words. No SlowBooks code, markup, styles or text is reproduced.
Its interface is a web application, so nothing is reused; the patterns below are
re-created in Qt. No SlowBooks gate or claim is implied.

## Navigation and workspace
- A top bar carries the company name, search, and a row of user-chosen shortcut buttons
  ("Fast Rack"). Our equivalent: a toolbar of the most used actions, user-editable later.
- Back/forward through the views the user has opened; closing a view returns to the one
  beneath it. Ours: tabs, with each view reopening its tab rather than duplicating it.
- Every list supports a keyboard path: Enter opens, Tab reaches each control, a visible
  focus ring. Ours: Qt focus policy, and Alt-key shortcuts on menus.
- Narrow windows fold lower-priority buttons into an overflow menu. Ours: later.

## Dashboard
- Summary cards: receivables, overdue invoices, active customers, payables; bank balances.
- Aging bars: current, 1–30, 31–60 and 61+ days, with unapplied credits shown.
- Monthly revenue: the last twelve months from the ledger, with a caption that says what
  is excluded (here: work-in-progress entries).
- A reconciliation health card: "books agree" or a count of differences, linking to the
  check report. This is useful for us: it reads the real ledger balance check.
- Cards can be reordered and hidden per user. Later.
- Empty state: a card says there is no data yet rather than showing zeros.

## Chart of accounts
- Grouped by account type, with a heading per detail type. The account number is optional
  and can be turned off company-wide.
- Each name opens that account's register (bank and card accounts) or its transactions for
  the period (others). A filter box narrows by number or name, and a count is shown.
- Accounts with postings cannot be removed, only deactivated.
- Our equivalent: tree view grouped by type; double-click opens the account's register or
  history; filter line above the tree; "Inactive" toggle.

## Register (bank and card accounts) and journal entry
- Oldest to newest, running balance at the right, one editable row at the bottom for the
  next entry (date, payee, memo, reference, category, out, in). Enter posts and moves to the
  next blank row. A date filter shows the balance brought forward.
- A split dialog ("Split this entry") for lines across several accounts. Totals must
  balance before posting; the error names the imbalance.
- Journal entries: dynamic line rows, running debit and credit totals, a balance indicator,
  void by reversing entry (never delete posted entries).
- A list view of journal entries pages a hundred at a time and opens on the current fiscal
  year. Our equivalent: the same paging on the general ledger view.
- Cleared and reconciled marks on lines; reconcile can be limited to lines dated through a
  chosen statement date.
- Locked periods refuse edits with a message naming the closing date.
- Attachments are linked to the entry, not stored inside it.

## Banking
- Feed transactions land in a review queue. Each line can be matched to an existing
  entry, categorised, or left for later; deduplication happens before the queue.
- A deposit screen takes money from undeposited funds to a bank account, with a deposit
  slip view. Payments not yet deposited are selectable.
- Transfers between bank and card accounts; paying a card is a transfer.
- Empty and error states: a feed that has never synced says so; a failed sync shows the
  provider's message without any secret.

## Reports
- Profit and loss, balance sheet, trial balance, general ledger, cash flow, aging.
- Each report has a period selector, filters (class, customer, vendor), and an export to
  screen-readable table, CSV and print/PDF. Each report reconciles to the others; where a
  figure cannot be computed, the report says so rather than showing zero.

## Keyboard and dialogs
- Escape closes a dialog without saving; Enter in a form moves to the next field, and the
  last field saves. No dialog opens with focus on a destructive action.
- Arithmetic typed into an amount field opens a small running total. (Possible later.)

## What Aera will build the same way
1. Shell with menus, navigation, tabs, focus rings, and no destructive default focus.
2. Dashboard: summary cards and aging, from real report functions; "no data" when empty.
3. Chart of accounts tree with filter, counts, and open-register on double-click.
4. Register and journal entry with a bottom entry row, split dialog, balance check, paging,
   and void-by-reversal.
5. Banking review queue and reconciliation using the existing feed and reconciliation
   modules.
6. Reports with filters and CSV/print export from the existing export functions.

## Not carried over
- Mercury and other bank connections (we have SimpleFIN only).
- Construction, nonprofit and contractor-specific screens (later).
- Online payments, portal and mobile views.

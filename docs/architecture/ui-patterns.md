# Aera UI patterns per screen (Qt)

Pattern source: `docs/architecture/slowbooks-ui-review.md` (clean-room review, merged from
origin). This file only maps those patterns to Aera's Qt screens and what each state looks
like. Nothing is copied from any other product.

Build order (unchanged): postings readable from the file, dashboard, chart of accounts, register.

## Theme (desktop)
- Source: `src/aera/ui/theme.py` holds a copy of `design-system/aera/aera-tokens.json`; `tests/test_ui_theme.py` checks the copy still equals the JSON file and checks the token contrast pairs.
- Applied by `MainWindow.apply_appearance()`: Fusion style, app font Segoe UI at 16 px (14 px for data tables, inputs and buttons), palette roles, and one application style sheet. Light and dark palettes come from the tokens. `system` follows the operating-system colour scheme (default); Light and Dark can be chosen in Settings or the Edit menu.
- Accent: the chosen accent replaces primary and focus. The theme picks black-ink or white text on the accent, nudges the focus border to 3:1 and the selected text to 4.5:1 on the selected background.
- Look: surface cards with 6 px radius and 1 px border, 4 px control radius, underline tabs, a 14 px data scale, compact scrollbars, a `navigation` list object name for the side rail, and `primary` button property for the main action on a screen.
- Close icons for tabs live in `src/aera/ui/assets` and are packaged as `aera-ui-assets` in `packaging/aera-windows.spec`.
- Rendered offscreen checks (synthetic demo company): `evidence/ui-theme/*.png`. The desktop window on a real display, 200 percent text scaling and screen readers are not checked yet.

Comparison with QuickBooks Desktop and SlowBooks workflows: [workflow-references.md](workflow-references.md).
The per-screen sections below are the first design notes; "next step" and "later" in them are history, not status.

## Shared rules
- Menus carry every action; Alt-letter mnemonics on menu titles; Enter opens a selected row.
- No destructive action has default focus. Escape closes a dialog without saving.
- States per screen: **empty** ("No data yet"), **error** (message names the cause, no secret),
  **saved** (revision shown in the status bar), **locked** (refused edit names the closing date;
  not yet wired, because the engine has no period lock read path in the UI).
- Demo data is labelled "DEMO" in the title, status bar and screen text.

## Dashboard
- Layout: vertical stack of figures now (company, as-of date, income, expenses, net income,
  balances, recent postings). Cards and aging bars are later steps.
- Actions: none yet; reopen via Dashboard in navigation.
- States: no company open (message), no postings ("No data yet", no zeros), error (ValueError text),
  saved (refreshes after Load demo or open).
- Qt: `DashboardPage` in `src/aera/ui/shell.py` over `services.read_dashboard`.

## Chart of accounts (next step)
- Layout: tree grouped by account type; filter line above; "Inactive" toggle later.
- Actions: double-click or Enter opens account history; New account, Edit account (with parent and
  placeholder), Delete account (with confirmation) and Import chart... use the native engine for a real
  company; the demo company and companies without an engine are refused in the notice line.
- States: empty, error (refusal shown, nothing written), saved (after an edit).
- Qt: `QTreeWidget` with a `QLineEdit` filter; history reads saved postings; deletion and import go
  through `services.delete_account` and `services.import_chart`.

## Transaction register and journal entry (next step)
- Layout: table oldest to newest with running balance; one editable entry row at the bottom;
  split lines in a dialog that refuses unbalanced totals and names the imbalance.
- Actions: Enter posts through `CompanyService.post`, then moves to the blank row. Void is a
  reversing entry, never a delete.
- States: empty, error (posting refused, message shown), saved (receipt id), locked (period
  closed, message names the date); demo-only label while no native engine is configured.
- Qt: `QTableView` over a model that reads `read_postings`; posting via `post_and_record`.

## Banking (later)
- Layout: feed review queue (match, categorise, leave for later), reconciliation panel.
- Actions: match to an existing entry; reconcile through `reconciliation.py`.
- States: feed never synced (message), sync failed (provider message, secret hidden), saved.
- Qt: existing `feeds.py`, `feed_import.py`, `reconciliation.py` as the back end.

## Reports (later)
- Layout: period selector, filters (class, customer, vendor), output table.
- Actions: export CSV/HTML/XLSX/PDF through `export.py`.
- States: empty period (says so), missing figure (reported, not zero), saved export path.
- Qt: `QTableView` plus export buttons.

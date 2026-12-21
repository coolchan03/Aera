# Desktop UI architecture (round 1)

## Decisions
- Toolkit: PySide6 6.12.1 (LGPL v3), recorded in `requirements-ui.txt`, not in core requirements.
- Code lives in `src/aera/ui/`. Widgets call services; no widget computes a figure.
- `services.py` is the only place that opens companies and posts. It uses `CompanyService` and `CompanyStore`.
- `settings.py` stores theme, accent, navigation visibility and last company in the user config folder
  (`%APPDATA%\Aera` on Windows, `~/.config/aera` elsewhere, or `AERA_CONFIG_DIR`). Settings never go into a company file.
- Demo: `load_demo` creates `<config>/demo/DEMO-Synthetic.aera` with a labelled test double engine
  (`ui/demo.py`). It is never used for a real company. The title bar and status bar show `[DEMO]`.
- Unbuilt areas appear in navigation and open a "Not built yet" tab that names what is missing.

## Connected to real services
- Company create/open: `CompanyStore` (read) and `CompanyService.create` when a native engine is configured.
- Company page: real metadata, revision and file path from `CompanyStore.read()`.
- Settings: theme, accent, navigation visibility.

## Simulated
- The demo company uses `DemoEngine`, a fixed two-account double. It is not a ledger.
- A real company needs a native engine: `AERA_GNUCASH_PYTHON` when set, otherwise the engine bundled next to the frozen exe (`<exe folder>/engine`). With neither, creating a real company is refused.

## Not built yet (steps 2 to 6)
Dashboard, chart of accounts, transaction register and journal, banking, reports, payroll screens.
Each is a placeholder. The services they need exist in the core modules (`reports`, `export`,
`user_flows`, `feed_import`, `reconciliation`), so later steps are wiring, not new calculations.

## Platform
Paths use `pathlib`. The shell is built from standard Qt widgets. Tests run offscreen
(`QT_QPA_PLATFORM=offscreen`), so no display is needed.

## Round 2 status (ui-round2)
- Connected: postings are written to the company file's postings group and read back
  (`aera.postings`); the Dashboard page reads them through `services.read_dashboard` and the
  report functions (`dashboard.py`). Shows "No data yet" with no postings.
- Simulated: the demo company uses the test-double `DemoEngine` (labelled DEMO). Its account
  types are fixed in `aera.ui.demo.DEMO_ACCOUNT_TYPES`.
- Not connected: dashboard tasks (collections, reconciliation state) and cards.
- Not started: chart of accounts screen, transaction register and journal entry screen.
  Account create/edit has no engine operation, so it must be refused when built.
- Patterns: `docs/architecture/ui-patterns.md`, cross-referencing `slowbooks-ui-review.md`.

## Round 3 status (ui-round3)
- Connected: company open, new and switch dialogs (recent list in the config folder); settings screen;
  dashboard task and reconciliation cards read from saved records (`services.read_tasks`,
  `services.read_reconciliation`); reports screens over `reports.py` with export through `export.py`.
- Simulated: demo company on `DemoEngine`. Demo account types exist only for the labelled demo file.
- Refused: chart of accounts create and edit (no native account operation).
- Not connected: unmatched bank lines (not saved in the company file), class filter (postings carry no classes).

## Round 4 status (ui-missing-pages)
- Connected: Budgets (versions saved in the company file's records; variance from saved postings);
  Backup and restore (`aera.backup`; restores write a new file and never overwrite); Taxes (employer
  payroll tax estimate from the draft table, labelled "estimate, not for filing", user-entered wages).
- Not built: Assets and loans (the calculators exist but no record group stores them); Attachments
  (`aera.attachments` is in-memory only; the page lists transactions as "not stored").

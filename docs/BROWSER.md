# Browser edition (GitHub Pages)

The web app with its Python running inside the page (Pyodide, loaded from jsDelivr). Start a company, open the
example, or open a `.aera` file. Files stay in a private workspace in the page: nothing is uploaded. Save to a file
(File System Access API where the browser supports it) or download a copy when done.

- **Work files are never deleted by opening or creating another company.** Each company gets its own name in the
  workspace; a name collision gets a numbered name. A refused upload leaves the open company and its bytes intact.
- **Unsaved changes are protected.** Switching companies or closing the page with changes that are not in a file
  on disk asks: save to file, discard, or cancel. The page also warns before it closes.
- **Recovery copy.** The page keeps the latest company snapshot in IndexedDB on this device and offers to resume it
  after a reload. This is a recovery aid, **not a backup**: clearing site data or the browser's storage removes it.
  Keep exported `.aera` files.
- **Supported subset.** Books are written by `aera.xml_engine`, not by GnuCash. The browser edition accepts USD
  books with fraction 100, ordinary accounts and placeholder groups, balanced transactions, and reconciliation
  state and date. It refuses files that carry business subledgers (invoices, customers, vendors, employees, jobs,
  orders, bill terms, tax tables), lots, split slots, scheduled transactions, other currencies, or other currencies
  in the price list. It fails closed instead of silently dropping unsupported information. Tests compare it with
  the real engine after each kind of change (`tests/test_xml_engine.py`, with `AERA_RUN_NATIVE=1`).
- **Accounts and roles.** A company file with no users opens as a local admin (`You`). When a file has user
  accounts, the page asks each person to sign in, and the web routes check that user's role (`admin`, `manager` or
  `user`) on every request. The local admin token stops working as soon as the first user is added; that first user
  must be an admin (the setup route also creates an admin). Signing out, deactivating a user, or opening another
  company ends old sessions. A role change applies to a session that is already signed in.
  Limits: the browser edition runs inside this page. Role checks control what the app's screens and routes allow.
  They are not a boundary against a person who can use this device or page, inspect the page's memory or browser
  storage, or read the `.aera` file bytes. Files are protected at rest only when their optional encryption is on.
  If the only admin loses their password, this edition has no separate recovery path.
- Build: `python scripts/build_pages.py site`. Publish: the `pages` workflow, after Settings > Pages > Source is
  set to "GitHub Actions".
- Checked in Chromium/Pyodide on 2026-12-28 (`evidence/browser-chromium-2026-12-28.txt`): open, encrypted company
  create/open/sign-in, backups, the AI explanation screen and Reports in one 1280x900 window.
- Not checked: very large company files, phones other than a Chromium-sized window, every screen, live AI or bank
  feeds, and OCR in the browser. Live bank feeds are archived; OCR and real AI help need the desktop or server.

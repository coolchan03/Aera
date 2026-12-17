# Hard items reference: banking review, customers and vendors, native posting, Windows build

Status: research note, 2026-12-17. Base commit d4326250 on claude/adoring-johnson-3328wm.
Read-only research. No code under src/ or tests/ was changed.

## Sources and conventions

- **Aera** paths are relative to the repository root of this worktree (`src/aera/...`).
- **GnuCash** paths are relative to `third_party/gnucash/`. The submodule is not initialised in this worktree (the directory is empty). All GnuCash citations were read from the main checkout at `/home/user/Aera/third_party/gnucash`, whose HEAD is `0e302675fff4bf6dccf62ba876c7d306b7152d0e`, the pinned 5.17 revision recorded in `UPSTREAM_MANIFEST.json`. This was checked with `git rev-parse HEAD`.
- **SlowBooks** is read from the clone at `/home/user/vonholtencodes/slowbooks-pro-2026` (HEAD `bb2f2cd`). Its behaviour is summarised in our own words from `docs/features.md`. No SlowBooks code, text, markup or styles are reproduced.
- "Not verified" means the claim was not checked by reading code or running anything.
- No GnuCash build, Python binding import or native test was run for this document. Anything about runtime behaviour is marked as such.

## Summary of effort (rough, days, single engineer)

| Section | Effort | Main driver |
|---|---|---|
| A. Banking review and reconciliation | 10-15 days | A new native reconcile operation with read-back, plus the reconcile screen |
| B. Customers, vendors, invoices, bills, payments, histories | 30-45 days | Business entities are not yet in the native path, and there are many screens |
| C. Native posting of invoices, bills, payments, deposits | 25-40 days | Validator and read-back assume journals only; lots and owners are new |
| D. Windows build and test | 8-15 days | Toolchain bootstrap on P: is unverified; PySide6 is a separate track |

These are order-of-magnitude estimates, not commitments. Each is justified in its section.

---

## A. Banking review and reconciliation

### What SlowBooks does (own words)
SlowBooks treats reconciliation as a session against one bank or card account. The user enters the statement's beginning and ending balances. Ledger lines dated up to the statement date are listed and can be ticked as cleared. The session is complete only when the difference is zero, and the app says by how much when it is not. Bulk actions tick all lines, or all lines through a date. Lines dated after the statement date are never ticked. The statement balance or date can be corrected while a session is open. Completing the session locks the lines, and a reconciliation report is kept per account and statement date. Other parts of the banking area include a register where lines are typed in, a cleared mark that a bank-feed match sets, a review queue fed by a bank feed (with deduplication and matching), and a "possible duplicates" report. Source: `docs/features.md` lines 119-121, 145-151, 159, 182, 187 (read in full for these lines). The reconcile UI templates were not located: `app/templates/` contains no file named after reconciliation (checked with a file listing). A grep for "reconcil" finds the term in several `app/services/*.py` files, including `app/services/bank_register.py`. Those files were not read.

### What GnuCash provides, and where
- **Per-split reconcile state in the engine.** `libgnucash/engine/Split.h` declares `xaccSplitSetReconcile` (line 209), `xaccSplitGetReconcile` (line 211), `xaccSplitSetDateReconciledSecs` (line 215) and `xaccSplitGetReconciledBalance` (line 346). The implementations are in `libgnucash/engine/Split.cpp` (`xaccSplitSetReconcile` at line 1819, `xaccSplitSetDateReconciledSecs` at 1845, `xaccSplitGetReconcile` at 1976, `xaccSplitGetReconciledBalance` at 1334). Read in full at these lines.
- **The reconcile dialog and its logic are GUI code, not engine code.** `gnucash/gnome/window-reconcile.cpp` holds `startRecnWindow` (line 758), `recnRecalculateBalance` (328), `calculate_autoclear` (222), `recnFinishCB` (2419) and the statement-interval save `gnc_save_reconcile_interval` (694). `gnucash/gnome/reconcile-view.c` holds `gnc_reconcile_view_commit` (line 940), which calls `xaccSplitSetReconcile` (line 994) for each ticked split with the statement date. The UI description is in `gnucash/ui/gnc-reconcile-window.ui` and `gnucash/gtkbuilder/window-reconcile.glade`. The GUI sets flags through the engine API, so the engine is the write path and the dialog is the policy.
- **Reconcile report and schema settings** exist: `gnucash/report/reports/standard/reconcile-report.scm` and `gnucash/gschemas/org.gnucash.GnuCash.dialogs.reconcile.gschema.xml.in`. Not read.
- **Python bindings.** `bindings/python/gnucash_core.i` comments out `%include <Split.h>` (lines 188-190), but `bindings/engine-common.i` includes `Split.h` (line 39). `bindings/python/gnucash_core.py` declares `Split.add_methods_with_prefix('xaccSplit')` (line 1128), so `SetReconcile`, `GetReconcile`, `SetDateReconciledSecs` and `GetReconciledBalance` are exposed to Python. Account-level `GetReconciledBalance` is also exposed (`gnucash_core.py` around line 1176). Whether these calls work at runtime was **not verified** (no build).
- **The worker already reads reconcile state.** `src/aera/_gnucash_worker.py`, function `transaction_data`, reads `split.GetReconcile()` and `split.GetDateReconciled()` for each split. So the binding surface is already used for reads.

### What Aera has today
- `src/aera/engine.py`: the adapter exposes only `create`, `inspect`, `post` and the read-back path `_verify_saved`. There is no reconcile operation.
- `src/aera/_gnucash_worker.py`: operations are `create`, `inspect` and `post` (`execute`). Reconcile state is read but never written.
- `src/aera/validation.py` line 73: `command.kind != "journal"` is refused. Postings are journal-only.
- `src/aera/reconciliation.py`: pure Decimal logic. `reconcile()` computes the difference between ending balance and beginning plus cleared. `find_discrepancies()` reports items removed, changed or late against a reconciled snapshot. `tie_out()` checks statement to prior reconciled ending. It is not connected to the native book. The file says it "never forces a balance".
- `src/aera/matching.py`: competing-match detection (pure logic).
- `src/aera/bank_adapters.py` and `src/aera/feeds.py`: adapter interface, idempotent sync ledger, and a fake adapter. SimpleFIN and Plaid are stubs that fail closed (`NotImplementedError`), per the module docstring.
- `docs/architecture/v1-missing.md` line 30 lists "Banking review and reconciliation screens" as not built.
- `src/aera/ui/shell.py` mentions reconcile (grep only). The file was not read in full. Treat any shell banking screen as not verified.

### Gap
1. The native book cannot be told to mark a split reconciled. Nothing in the worker or engine writes reconcile flags or dates.
2. The statement interval that GnuCash stores (the GUI's `gnc_save_reconcile_interval`) is not read or written by Aera. Aera's `reconciliation.py` keeps no statement evidence.
3. The write has to follow Aera's rules. Reconciled state must be protected (MASTER_PLAN.md, "Require period locks, audit history, approved corrections and clear consequences for reconciled transactions"). Changing flags on a posted transaction is a mutation and must go through `CompanyService.post`-style staging, save and fresh-process reopen read-back (`src/aera/engine.py` `_verify_saved`).
4. There is no reconcile screen.

### Can the adapter call reconcile operations?
Yes in principle, but not today. The Python binding exposes the split methods (above), and the worker already imports `gnucash` and runs in a fresh process per operation. A new operation (for example `reconcile`) would need: a request that names split ids and a statement date; a staging book; `xaccSplitSetReconcile` and `xaccSplitSetDateReconciledSecs` on each named split; a read-back that compares every other split's flags and dates to the prior state; and the usual save and reopen check. Whether that path works on a real book was **not verified**.

### Effort: 10-15 days
- 2-3 days: extend `inspect` output with per-split reconcile flag and date, plus tests. Reason: the read side is already in `transaction_data`.
- 4-6 days: native `reconcile` operation with staging, exact read-back and refusal of changes to unrelated splits. Reason: new write operation with the same integrity rules as `post`.
- 4-6 days: reconcile screen and statement-balance entry. Reason: UI is not built and needs the design-system process (AGENTS.md, UI rules).
- Bank-feed review is separate and not included above.

---

## B. Customers and vendors: contacts, invoices, bills, payments and histories

### What SlowBooks does (own words)
Customers and vendors each have a list with search, a detail page, and an activity history. A customer can have sub-customers one level deep, so a property can roll up its tenants. Each customer shows its own balance, a billed balance that includes sub-customers billed to it, and a roll-up for parents. Credit limits are checked when an invoice is saved. Jobs belong to one customer.

Invoices can be drafted, sent, emailed as PDF, voided and duplicated. Creating an invoice posts to the books at once. "Mark sent" changes status and posts nothing more. Payments are applied across invoices, oldest first by default, with optional early-payment discounts and a discount account, and can be refunded. Credit memos work the same way. Bills mirror invoices. Bill statuses are draft, unpaid, partial, paid and void. Bill payments apply to bills and can be printed as checks in a batch. Purchase orders do not post. Each vendor has a page with its open bills, unapplied credits, a payment history (with a running total and CSV export) and a W-9 flag. The AP aging buckets are 1-30, 31-60 and over 60 days. Every document has an Activity panel listing who created, edited, voided, emailed or printed it. Sources: `docs/features.md` lines 46-55 (invoices and payments), 74-90 (accounts payable, bills, bill payments, POs, vendor page, W-9, AP aging), 541-577 (activity panel), 1039-1041 (sub-customers), 1042-1079 (jobs). Read in full for these ranges, with long lines summarised.

### What GnuCash provides, and where
The business module is in `libgnucash/engine/`:
- `gncCustomer.h`, `gncVendor.h`, `gncEmployee.h`, `gncJob.h`, `gncAddress.h`, `gncBillTerm.h`, `gncTaxTable.h` (entities and their terms, addresses and tax tables).
- `gncOwner.h` (the owner abstraction used for payments; `gncOwnerApplyPaymentSecs` at line 277, `gncOwnerGetBalanceInCurrency` at 321, `gncOwnerGetAccountTypesList` at 311).
- `gncInvoice.h` and `gncInvoice.c`: invoices and bills (`gncInvoiceAddEntry` at line 123, `gncInvoicePostToAccount` at 220, `gncInvoiceUnpost` at 236, `gncInvoiceAutoApplyPayments` at 244, `gncInvoiceApplyPayment` at 260, totals at 169-175).
- `gncEntry.h`: line items.
- `gncOrder.h`: orders (not read).

Python wrappers are in `bindings/python/gnucash_business.py`: `Customer`, `Vendor`, `Employee`, `Job`, `Address`, `BillTerm`, `TaxTable`, `Invoice`, `Bill` (a subclass of `Invoice`), `Entry`. Customer `ApplyPayment` maps to `gncOwnerApplyPaymentSecs` (line 251). Invoice `Unpost` maps to `gncInvoiceUnpost` (line 330). `PostToAccount` maps to `gncInvoicePostToAccount` (line 346). `bindings/python/tests/test_business.py` exists (not read). SWIG includes the business headers in `bindings/python/gnucash_core.i` lines 304-317.

Two notes from the engine:
- Each entity is a QOF instance with its own edit and commit (for example `gncInvoiceBeginEdit` is used at the start of `gncInvoicePostToAccount`).
- Payments are not a separate type. A payment is a transaction, linked to the owner's lot through `gncOwnerApplyPaymentSecs`. See section C.

### What Aera has today
- `src/aera/vendors.py`: `Vendor` dataclass (line 11), and W-9 request, receive and missing records (`w9_request`, `w9_receive`, `w9_mark_missing`, `vendors_needing_w9`). Pure Python.
- `src/aera/ar_ap.py`: `ReceivablesBook`, an in-memory book of AR and AP documents (`create`, `pay`, `credit`, `refund`, `deposit`, `summary`, `to_dict`, `from_dict`). Exact Decimal amounts. It never posts to a ledger (its module docstring says so).
- `src/aera/receivables.py`: settlement rules (`apply_payment`, `apply_credit`, `settle_with_fee`, `refund_payment`, `allocate_deposit` oldest-first, `party_center` aging buckets). Pure logic.
- `src/aera/matching.py`: competing-match detection.
- `src/aera/templates.py`: chart templates include `1100 Accounts receivable` (RECEIVABLE, line 18) and `2010 Accounts payable` (PAYABLE, line 21).
- No customer module was found in the `src/aera` listing. Not verified beyond that listing.
- `docs/architecture/v1-missing.md` line 32: "Customers, vendors, invoices, bills and payments screens" are not built.

### Can the native adapter use the business module?
Not today.
- `src/aera/_gnucash_worker.py` imports `gnucash` and `gnucash._sw_core_utils`, and uses `gnc.Session`, `gnc.Account`, `gnc.Transaction`, `gnc.Split` and `gnc.Query`. It does not import `gnucash_business`. Whether the business module is installed in the supported interpreter was **not verified**.
- `src/aera/validation.py` line 10-11: `POSTABLE_TYPES` is `{"BANK", "CASH", "ASSET", "LIABILITY", "CREDIT", "EQUITY", "INCOME", "EXPENSE"}`. RECEIVABLE and PAYABLE are not postable. The worker also refuses lot-bearing splits (`transaction_data` requires `split.GetLot() is None`).
- `src/aera/engine.py` has no operation that creates or reads customers, vendors, invoices or bills.

### Gap
1. No business entities (customer, vendor, invoice, bill, entry) exist in the native book. Aera's "records" live in the `.aera` envelope (`src/aera/company_records.py`, `records_store.py`; not read in full).
2. This creates a design question. The MASTER_PLAN says GnuCash owns accounting state, and the `.aera` envelope "must not become an independent ledger with alternative posted balances". Storing customer and vendor identity in the envelope is acceptable for contacts. Balances and open items for invoices and bills should come from the native book, otherwise the AR and AP balances would be duplicated.
3. Screens are not built.

### Effort: 30-45 days
- 4-6 days: native customer and vendor create, read and update (`gncCustomer`, `gncVendor`, `gncAddress`) with read-back. Reason: entities are simple, but identity and the envelope split need a decision first.
- 10-15 days: invoices and bills in the native book (create, entries, tax, post, unpost). Reason: depends on section C.
- 6-10 days: payments, credits and refunds applied to owners (`gncOwnerApplyPaymentSecs`). Reason: lot handling and overpayment rules.
- 10-15 days: screens for customer and vendor lists and pages, invoice and bill forms, payment screen, histories and aging. Reason: many screens; the UI design-system process applies.

---

## C. Native posting for invoices, bills, payments and deposits

### What GnuCash's invoice posting path requires
`gncInvoicePostToAccount(GncInvoice *invoice, Account *acc, time64 post_date, time64 due_date, const char *memo, gboolean accumulatesplits, gboolean autopay)` in `libgnucash/engine/gncInvoice.c` (line 1442; declaration in `gncInvoice.h` line 220). Read in part (lines 1442-1482, 1495-1530). From what was read:
- It returns NULL when the invoice is already posted (`gncInvoiceIsPosted`).
- It stabilises the billing term (`gncBillTermReturnChild`).
- It chooses the owner's end owner. For employees it can use a credit-card account.
- It creates a transaction with the owner's name as description, the invoice id (or type) as num, and the invoice currency (`xaccTransSetCurrency`). It sets date entered and date posted, and due date.
- It takes the invoice total and tax list. For customer credit notes and vendor documents the signs are flipped.
- It creates a **new lot** (`gnc_lot_new`, line 1484), attaches the invoice to that lot (`gncInvoiceAttachToLot`, line 1485), titles the lot "Type ID" (line 1491), and adds each posting split to the lot (`gnc_lot_add_split`, line 1706).
- The transaction is tagged `TXN_TYPE_INVOICE` and linked to the invoice by `gncInvoiceAttachToTxn` (`gncInvoice.c` lines 1256-1270, which sets the type and calls `gncInvoiceSetPostedTxn`).
- Postings go to the owner's account (`acc`), which must be a receivable or payable account by convention. The account types list is `gncOwnerGetAccountTypesList` (`gncOwner.h` line 311).

Payments: `gncOwnerApplyPaymentSecs(owner, preset_txn, lots, posted_acc, xfer_acc, amount, exch, date, memo, num, auto_pay)` in `gncOwner.h` (lines 277-279). It takes lots to pay and a transfer account (bank). The lots mechanism (`gnc-lot.h`, `gnc-lot.cpp`) is how an invoice and a payment are matched. `gncOwnerAutoApplyPaymentsWithLots` (line 263) applies payments to lots.

Unpost: `gncInvoiceUnpost(invoice, reset_tax_tables)` (`gncInvoice.h` line 236; implementation at `gncInvoice.c` line 1737, which detaches the lot from the invoice and re-attaches it to the owner). Partly read.

Deposits: GnuCash has no deposit business object in these headers. A deposit is an ordinary transaction between a bank account and the clearing or receivable account. Not verified in detail.

### What the native adapter would need to change
1. **Validator.** `POSTABLE_TYPES` (`src/aera/validation.py` line 10) excludes RECEIVABLE and PAYABLE. The invoice and bill accounts from the template (`src/aera/templates.py` lines 18 and 21) cannot be posted to today. The validator must allow them, but only when the posting carries an owner and lot.
2. **Worker read-back.** `transaction_data` refuses lot-bearing splits (`Native lot transactions are unsupported by this journal version.`). The read-back must accept lot membership and check that the lot's owner and invoice match the command. Otherwise the native posting will fail its own integrity check.
3. **Operation.** A new worker operation (for example `post_document`) that calls `gncInvoicePostToAccount` or `gncOwnerApplyPaymentSecs` inside the existing staging, save and fresh-process reopen pattern (`GnuCashEngine.post` and `_verify_saved` in `src/aera/engine.py`).
4. **Command model.** `PostingCommand` (`src/aera/models.py` line 31) has `kind` defaulting to "journal" and only splits. It needs owner, document, due date and lot fields, or a separate command type.
5. **Trading and multicurrency.** `state()` refuses trading accounts (`use_trading_accounts`). Multicurrency is out of scope (MASTER_PLAN.md, "The first implementation slice is deliberately limited to ordinary USD journals").

### What Aera has today
- `src/aera/company.py` `CompanyService.post` (line 102): posts through `engine.post`, which accepts journals only.
- `src/aera/postings.py`: records every accepted posting in the company file's `postings` group (`record_posting`). This is a record, not the ledger.
- `docs/architecture/v1-missing.md` lines 21-22: "Native posting of invoices, bills, payments and deposits: currently records in the company file only", and "Invoice payments and deposits do not post to the ledger (no AR or clearing account in the native path)".
- `src/aera/receivables.py` and `src/aera/ar_ap.py` produce the settlement and aging figures in pure Decimal, with no ledger link.

### Minimal design for Aera
Phase 1, invoices and bills (AR and AP only):
- Allow RECEIVABLE and PAYABLE accounts in the validator, but only in an `owner`-bearing document command.
- Add a `post_document` native operation that creates the entity (or reads it), adds entries, and calls `gncInvoicePostToAccount`.
- Extend read-back to accept the lot and check invoice id, owner, total and due date.
- Keep the existing journal path unchanged.

Phase 2, payments:
- Add a `post_payment` operation calling `gncOwnerApplyPaymentSecs` with explicit lots, a bank transfer account and the amount. Overpayment is refused unless an explicit credit is requested.
- Read-back checks that the lot balances match the payment.

Phase 3, deposits:
- A deposit is a journal entry: DR bank, CR the clearing account, with the merchant fee as its own split. This can use the existing journal path once the clearing account is allowed. Not verified against GnuCash deposit conventions.

### Open questions
1. Do lots and the invoice-to-lot link survive a save and a fresh-process reopen in the XML backend? Not verified. The read-back design depends on it.
2. Which owner does Aera's customer or vendor identity map to: a GnuCash `GncCustomer` or `GncVendor` created natively, or a key in the envelope? See section B.
3. Who owns invoice numbering: the native `gncInvoiceGetID` or Aera's sequence?
4. How are tax tables modelled: GnuCash `gncTaxTable` (native), or Aera's `src/aera/salestax.py` (not read)?
5. Does `gncInvoiceUnpost` (which detaches and re-attaches lots) satisfy the MASTER_PLAN rule that corrections keep the original source and review trail?
6. Period locks: GnuCash has no period lock in these headers. Aera's `closed_through` check (`validation.py` line 85) would need to run before any document posts.
7. Retried identical commands and idempotency: `CompanyService.post` already returns an existing receipt (`src/aera/company.py` line 111). The document path must do the same.

### Effort: 25-40 days
- 8-12 days: Phase 1 invoices and bills with validator, worker and read-back changes. Reason: lot handling is the new part.
- 6-10 days: Phase 2 payments and overpayment rules. Reason: `gncOwnerApplyPaymentSecs` has many arguments and lot cases.
- 3-5 days: Phase 3 deposits as journals.
- 4-6 days: native tests in the `AERA_RUN_NATIVE` gate. Reason: the gate is off and no native round trip has passed yet (`PROGRESS.md` line 203).
- 4-7 days: open-question investigation (lot persistence, tax, numbering). Reason: these need a native experiment first.

---

## D. Windows build and test

### What the repo says (verified)
- No `.github` directory, no CI workflow and no Windows CI config exist in this worktree. `git ls-files` finds only `scripts/aera.ps1` and `scripts/test-foundation.ps1` as Windows scripts.
- `scripts/aera.ps1` sets `PYTHONPATH` to `src`, redirects `TEMP` and `TMP` into `.runtime`, and runs `python -B -m aera`.
- `scripts/test-foundation.ps1` runs `python -B -m unittest discover -s tests -v`. With `-Native` it requires `AERA_GNUCASH_PYTHON` to be set, and sets `AERA_RUN_NATIVE=1`.
- `requirements-ui.txt` pins `PySide6==6.12.1` and `pytest-qt>=4.4`, and notes that PySide6 is LGPL v3 and must be dynamically linked.
- `docs/GNUCASH_BASELINE.md` describes a Windows plan: GnuCash 5.17 source at revision `0e302675`, the `gnucash-on-windows` master at `9e7588894098355f432eac05e3aa8ea13df4d467`, a dated MSYS2 base archive (`2026-11-20`, SHA256 `bd267f65...`), a P: install prefix, UCRT64 Python for the SWIG binding, `Python3_FIND_REGISTRY=NEVER`, `GNC_SHELL` and `MINGW64` set explicitly, and an isolated child environment. The baseline is "library-only": the GUI and documentation builds are outside the first configuration (line 9).
- `src/aera/_gnucash_worker.py`, function `runtime`, calls `os.add_dll_directory` for the interpreter and DLL folders on Windows, and checks the GnuCash version and revision before use.
- `src/aera/engine.py` passes `AERA_GNUCASH_PYTHON`, `AERA_GNUCASH_MODULE_PATH`, `AERA_GNUCASH_DLL_PATH` and `AERA_GNUCASH_BUILD_DIR` explicitly, and on Windows only inherits `SYSTEMROOT` and `WINDIR`.
- `PROGRESS.md` line 51: the MSYS2 extraction was stopped incomplete after "extreme P: file I/O latency". Line 52: a complete desktop GUI build remains an acceptance requirement. Line 342: "Windows is not verified".
- `README.md` line 31: native configuration, compilation, upstream tests, installation, Python-binding import and the native round trip were not attempted on Windows.
- `docs/GNUCASH_BASELINE.md` line 52: the project path contains spaces and the volume is exFAT. Compatibility "must be demonstrated by actual initialization, configuration, compilation, and tests".
- `UPSTREAM_MANIFEST.json`: `build_status` "not verified".

### What is known from other evidence (not verified by me)
- `PROGRESS.md` line 338 records a native build on Ubuntu 24.04 with SWIG 4.2.0, `WITH_GNUCASH=OFF`, `WITH_PYTHON=ON`, AqBanking and OFX off. I did not check the build directory, which is `.runtime/gnucash-build` and not committed.

### Unknowns
1. Whether GnuCash 5.17 configures and compiles under MSYS2 UCRT64 on a P: exFAT volume with spaces in the paths. Unknown; the baseline says it must be proved.
2. Whether the UCRT64 Python used for the SWIG binding imports `gnucash` on Windows, with the DLL directories set. Unknown.
3. Whether the GnuCash Python bindings (including `gnucash_business`) import on Windows. Unknown.
4. Whether PySide6 6.12.1 installs on the target Windows Python. Not checked. No Windows wheel check was run.
5. Whether the native tests pass on Windows. None have run on Windows.
6. Which Windows Python version the project targets. Not pinned in the repo (no `pyproject.toml` or `.python-version` was read in this worktree; not verified).
7. Packaging, signing and installer: no packaging scripts were found in this worktree. `docs/architecture/v1-missing.md` lists the Windows installer and signing as missing.

### Effort: 8-15 days
- 5-10 days: MSYS2 toolchain bootstrap and GnuCash 5.17 headless build with Python bindings on Windows. Reason: the extraction already stalled on P: I/O. The unknowns above could add days.
- 1-2 days: PySide6 install and smoke test on Windows, in a separate environment. Reason: separate from the native build.
- 2-3 days: enable the native test gate on Windows and record the evidence. Reason: `scripts/test-foundation.ps1 -Native` already exists, but no run is recorded.
- Installer and signing are not included.

---

## Items not verified in this document
- GnuCash runtime behaviour of any reconcile, lot or business call. Only source and binding declarations were read.
- SlowBooks UI reconciliation screen layout. Only `docs/features.md` was read.
- `src/aera/ui/shell.py`, `src/aera/company_records.py`, `src/aera/records_store.py`, `src/aera/salestax.py` and `src/aera/bank_feed` modules were not read in full.
- The `gnucash_business` module import on the supported interpreter.
- Windows PySide6 and MSYS2 behaviour.

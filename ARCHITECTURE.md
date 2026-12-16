# Aera architecture
Date: 2026-11-30. Direction authorized by the master assignment; completion requires evidence.

GnuCash is the sole ledger engine. Desktop owns a Python command service; future online runs that same service; mobile uses its authenticated API. Other accounting repositories are isolated references, never merged ledgers.

## Company persistence
A versioned SQLite .aera envelope stores an opaque native GnuCash XML snapshot, company metadata, drafts, audit and idempotency records. It has no alternative account balances or posting tables. A native worker opens disposable P: staging, applies a validated command and saves a candidate engine payload. Before create or post can publish that candidate, a second isolated native worker must reopen those exact saved bytes. Compare the complete supported logical snapshot (root/accounts, transactions/splits, exact balances and the company identity/currency contract) against the verified pre-save state; fail closed on any difference. Return the reopened view. This uses GnuCash itself, not an XML parser or a replacement ledger. An outer SQLite transaction then publishes the payload with its audit/receipt. Failure preserves the prior snapshot. Process isolation contains native crashes and closes native log handles.

Rollback journaling, FULL synchronous writes, busy timeout and expected-generation checks support portable local files. Never delete active recovery files. Multi-user access is through a single owning service, not shared-file concurrent engine writers. Default professional-data encryption is a separate required gate, covering staging and backups too. This foundation must identify plaintext development files honestly.

## Posting boundary
Immutable commands carry company/command IDs, ISO date, description, currency and exact decimal-string split values. Accounts are resolved from the native book. Reject missing/cross-company/root/placeholder/inactive/protected business accounts, floats/bools/nonfinite numbers, precision loss, native overflow, zero splits, insufficient splits and exact imbalance.

First slice: ordinary USD journals only. The transaction commodity and every Aera account commodity, including structural ROOT, must use namespace CURRENCY, mnemonic USD and commodity fraction 100. Every account must also have effective GetCommoditySCU() == 100; the internal SCUi field is not a substitute because it may legitimately be zero. Split amount and value must agree exactly in this scope. Inspection must reject unsupported existing units, unbalanced transactions and orphan splits before further posting or publication. Unsupported multicurrency/lots/trading/business subledgers fail explicitly. Drafts can be invalid but never affect balances. Estimates/purchase orders are nonposting. Validate before native mutation, verify exact native values and transaction commodity identity before and after CommitEdit, then verify resulting GUID/account/split sets and unchanged prior transactions before the saved-payload reopen gate. GnuCash commit may scrub imbalance; generated repairs cannot be accepted silently.

Period locks and generation checks are rechecked at publication. Future corrections use approved reversal/replacement with retained provenance. Every import/API/AI/Taxora/payroll route uses this boundary.

## Company management and reports
Starter charts cover business, HOA, nonprofit and governmental organizations without claiming GAAP/GASB/tax compliance. Validate company identity/settings/path, refuse overwrite and create the native book through GnuCash only. Missing bindings fail closed with no fake book.

Each report figure retains engine revision, report definition, basis policy, native split GUIDs and exact contributions. True cash/accrual needs settlement lineage, partial payments, credits, fees and policy; bank clearing dates are insufficient. Tax basis is separate. Universal report formulas are declarative and sandboxed.

UI UX Pro Max governs one navigation bar, compact accessible tables, themes/accent colors, keyboard shortcuts and saved workspaces. Optional Ollama/OpenClaw produces traceable proposals and permission-scoped tools; no silent financial mutations.

## Taxora
Post-v1 integration only; it is not a first-release dependency. Keep the draft
contract separate until Taxora can adopt and verify a shared version. When
implemented, versioned exports retain permanent IDs, year/basis/currency,
source revision/hashes, mappings, assets/placed-in-service/depreciable
classification, mileage and expense evidence, payroll and ownership. Returned
accounting AJEs need approval, stale-source checks and idempotency; tax-only
adjustments remain separate.

## Evidence references
- https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/engine/Account.cpp
- https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/engine/Transaction.cpp
- https://code.gnucash.org/docs/STABLE/Transaction_8cpp_source.html
- https://code.gnucash.org/docs/STABLE/gnc-xml-backend_8cpp_source.html
- https://wiki.gnucash.org/wiki/Python_Bindings
Verify APIs against pinned source rather than assuming online generated docs match. The architecture states required behavior, not completed acceptance: the real native create/post/save/reopen fixture remains unverified until M00-M01 pass.

# Aera architecture
Date: 2026-11-30. Direction authorized by the master assignment; completion requires evidence.

GnuCash is the sole ledger engine. Desktop owns a Python command service; future online runs that same service; mobile uses its authenticated API. Other accounting repositories are isolated references, never merged ledgers.

## Company persistence
A versioned SQLite .aera envelope stores an opaque native GnuCash XML snapshot, company metadata, drafts, audit and idempotency records. It has no alternative account balances or posting tables. A native worker opens disposable P: staging, applies a validated command, saves and returns the new engine payload. An outer SQLite transaction publishes the payload with its audit/receipt. Failure preserves the prior snapshot. Process isolation contains native crashes and closes native log handles.

Rollback journaling, FULL synchronous writes, busy timeout and expected-generation checks support portable local files. Never delete active recovery files. Multi-user access is through a single owning service, not shared-file concurrent engine writers. Default professional-data encryption is a separate required gate, covering staging and backups too. This foundation must identify plaintext development files honestly.

## Posting boundary
Immutable commands carry company/command IDs, ISO date, description, currency and exact decimal-string split values. Accounts are resolved from the native book. Reject missing/cross-company/root/placeholder/inactive/protected business accounts, floats/bools/nonfinite numbers, precision loss, native overflow, zero splits, insufficient splits and exact imbalance.

First slice: ordinary same-currency journals only. Unsupported multicurrency/lots/trading/business subledgers fail explicitly. Drafts can be invalid but never affect balances. Estimates/purchase orders are nonposting. Validate before native mutation, verify exact native values before CommitEdit, then verify resulting GUID/account/split sets before publication. GnuCash commit may scrub imbalance; generated repairs cannot be accepted silently.

Period locks and generation checks are rechecked at publication. Future corrections use approved reversal/replacement with retained provenance. Every import/API/AI/Taxora/payroll route uses this boundary.

## Company management and reports
Starter charts cover business, HOA, nonprofit and governmental organizations without claiming GAAP/GASB/tax compliance. Validate company identity/settings/path, refuse overwrite and create the native book through GnuCash only. Missing bindings fail closed with no fake book.

Each report figure retains engine revision, report definition, basis policy, native split GUIDs and exact contributions. True cash/accrual needs settlement lineage, partial payments, credits, fees and policy; bank clearing dates are insufficient. Tax basis is separate. Universal report formulas are declarative and sandboxed.

UI UX Pro Max governs one navigation bar, compact accessible tables, themes/accent colors, keyboard shortcuts and saved workspaces. Optional Ollama/OpenClaw produces traceable proposals and permission-scoped tools; no silent financial mutations.

## Taxora
Versioned exports retain permanent IDs, year/basis/currency, source revision/hashes, mappings, assets/placed-in-service/depreciable classification, mileage and expense evidence, payroll and ownership. Returned accounting AJEs need approval, stale-source checks and idempotency; tax-only adjustments remain separate.

## Evidence references
- https://code.gnucash.org/docs/STABLE/Transaction_8cpp_source.html
- https://code.gnucash.org/docs/STABLE/gnc-xml-backend_8cpp_source.html
- https://wiki.gnucash.org/wiki/Python_Bindings
Verify APIs against pinned source rather than assuming online generated docs match.

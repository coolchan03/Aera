# Unfinished work — Aera

This checkpoint is an active development snapshot, not a finished or production-ready release.

## Highest-priority unfinished work

- No milestone in MILESTONES.md is fully accepted.
- Complete the unchanged native GnuCash build, upstream tests, and real create/post/save/reopen round-trip evidence. A scratch diagnostic build compiled the native engine, XML/SQL backends, and Python bindings after local build-file workarounds, but full Scheme generation still fails when MSYS Guile loads the UCRT-built GnuCash Guile DLL. The Python binding suite ran 87 tests with 85 passing and two environment/platform errors. See `evidence/gnucash/native-build-diagnostic-20261209.json`; no native posting acceptance is established.
- Consolidate and review the surviving feature branches/worktrees without committing migration-caused mass deletions.
- Finish the production desktop UI redesign described in design-system/aera/REDESIGN_SPEC.md; the specification is not an implementation.
- Finish banking/import/reconciliation, AR/AP (customer/vendor centers, line-item estimate/order conversion, inventory receipt and matched-bill journals through the service, native GnuCash transaction acceptance, purchase tax, approval reminders, aging/collections/remittance, credits/refunds/prepayments, email/print/portal, provider workflows, crash-safe company-file and native post/reopen acceptance), payroll, sales tax (inventory catalog assignment, durable records, jurisdiction-specific return maps, native ledger tie-out/posting and e-filing), reporting, loans, assets, mileage, backups, recovery, permissions, and multiuser controls.
- Finish and jointly verify the versioned Aera–Taxora exchange and adjustment contracts.
- Complete the remaining security review for encrypted company-file key recovery, attachment/temp-file protection, encrypted backups, and authorization; opt-in authenticated company-file encryption is now implemented and tested.
- Resolve distribution licensing and packaging for GnuCash and every bundled dependency.
- Add release-grade accessibility, performance, migration/rollback, installer, signed-build, and restore testing.

## Known limits and cautions

- Current validated slices and synthetic tests do not establish a complete accounting application.
- Overhead allocation can consume approved time entries by job for labor-hour drivers; automatic item, revenue, customer and project-usage capture remains open.
- Import mapping templates, imported rows, accept/reject decisions, reviewed ledger-match selections, accepted-row posting commands/receipts, reversal receipts, and source-linked statement completeness checks can persist in optional SQLite stores and are checked on restart; partial reversals can resume with stable command IDs. SQLite transaction claims classify duplicate/conflicting imports across stale inbox instances. Content-based format recognition returns confidence/manual-review evidence and persists it on batches; same-amount postings within three days are flagged for explicit review. Searchable PDF parsing is now a declared runtime dependency. Authenticated server/multiuser coordination, payee-aware and broader conflict handling, scanned-page OCR, statement document extraction, complete format fixtures, and full native statement reconciliation remain open.
- AR/AP books can now persist source-linked documents, itemized bill and tax invoice lines, allocations, fees, review notes, reversals, posting intents, approval policies/history and company receipts through an optional SQLite snapshot store; customer-payment replay, stale-writer checks and interruption recovery survive restart. `CompanyService` routes invoice, vendor-bill, customer-payment and vendor-payment journals through the common posting boundary; bill posting and PO-to-bill conversion require separate approval. Itemized POs and a separate durable receipt coordinator now record approved partial receipts into durable inventory, with cumulative quantity checks and retry recovery; completed receipts can be allocated once to itemized vendor bills, including partial receipts, and bill creation recovers after interruption. Approved inventory receipt journals debit inventory/credit goods-received clearing, and verified receipt-linked bills clear that account against payables through `CompanyService`. AP policy configuration and review actions now enforce company-scoped roles and retain the configuring/reviewing users; see `PROGRESS.md`, 2026-12-09. Actual native GnuCash transaction acceptance/reopen, purchase tax, approval reminders and broader AP coverage remain open. AR/AP and company files remain separate stores; provider-backed settlement publication remains open. Invoice payment links and verified settlement/posting evidence can also use an optional SQLite store; real provider adapters/signatures remain open.
- Bank-feed comparisons now identify previously posted rows and tied statements affected by changed/deleted source activity; approved correction/reversal and durable discrepancy workflows remain open.
- Bank-feed sync batches, review decisions, native posting receipts, statement reconciliations and source-change discrepancy histories now have optional SQLite persistence with content-hash verification and restart-safe duplicate detection. Due schedules use atomic cross-process SQLite claims with expiring leases; lease renewal, worker supervision and end-to-end server/provider recovery remain open.
- Pure validation or SQLite tests do not satisfy the native GnuCash acceptance gate.
- Web and Android parity remain future work.
- Do not use client data, credentials, or proprietary reference workbooks in tests or commits.
- Some copied worktrees appear incomplete after migration and show large tracked-file deletions; those deletions were intentionally not committed.
- P: currently remains the historical source while D: is the verified migration target; update stale path documentation deliberately.

See MASTER_PLAN.md, MILESTONES.md, PROGRESS.md, ARCHITECTURE.md, and INTEGRATION_SPEC.md for detailed requirements and evidence.

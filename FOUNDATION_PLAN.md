# Aera foundation execution plan
Date: 2026-11-30. Spec: MASTER_PLAN.md, INTEGRATION_SPEC.md, ARCHITECTURE.md and the user master assignment.

## Constraints and interfaces
All files, caches, sources, worktrees and test data stay on D: (moved from P: on 2026-12-14). Synthetic fixtures only. Native GnuCash owns accounting. UI UX Pro Max is mandatory for interfaces. The user authorized direct implementation and isolated worktrees without further routine design approval.

PostingCommand + native-derived BookView -> validate_posting -> ValidatedPosting.
CompanyStore holds only opaque native payload, metadata, drafts, audit and receipts.
CompanyService invokes a NativeEngine worker, then atomically publishes through CompanyStore.
The native worker is a separate process so crashes and global native log handles cannot contaminate the service.
Native runtime absence fails closed; test doubles are confined to tests.

## Review focus
UUID aliases and duplicate retries; unsupported date/text/numeric inputs; cross-company account references; period locks and stale generations; crash atomicity across native bytes/audit/receipt/draft consumption.

## Ordered tasks
- [x] Inspect six required files, local git state and remote refs.
- [x] Create isolated foundation, baseline and upstream worktrees on P:.
- [x] Implement first strict-validator slice and observe 13 passing tests.
- [ ] Close independent reviewer findings with failing-then-passing regression tests.
- [ ] Complete SQLite envelope and on-disk draft/atomicity tests.
- [ ] Add company templates, native worker, company service and CLI; verify no-runtime failure and actual native integration separately.
- [ ] Acquire/hash/pin every manifest source; preserve license/notice evidence.
- [ ] Install UI UX Pro Max, generate/review Aera design system, evaluate REA.
- [ ] Build unchanged GnuCash and execute upstream tests; record precise remaining blockers.
- [ ] Complete all-requirement milestone matrix and Taxora boundary.
- [ ] Independent final review, applicable tests, PROGRESS update and verified commits.
- [ ] Safely initialize remote and publish development branch without overwriting concurrent work.

## Evidence ledger
Initial local commit: 82980c38d3e649585eca023ec0c318d5137c46ae. Remote git ls-remote succeeded with zero refs.
Validator RED: evidence/validation-red.txt. Initial GREEN: evidence/validation-green.txt (13 tests).
Storage RED: evidence/storage-red.txt. Storage implementation and regression run in progress.
Native baseline: no configure/build/test success yet; P: portable toolchain acquisition underway.
Ruling: use a SQLite envelope with native XML snapshots rather than direct writes to GnuCash SQL or an independent ledger. Cost: snapshot serialization overhead; measure before scaling.
Ruling: first posting slice permits ordinary same-currency journals only. Protected business accounts and unsupported operations remain blocked until native workflows pass.
Ruling: plaintext development envelope is explicitly identified; it cannot satisfy the professional-data encryption milestone.

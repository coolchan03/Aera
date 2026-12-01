# Progress
## 2026-11-30 foundation session
Verified local initial commit 82980c38d3e649585eca023ec0c318d5137c46ae and reachable empty remote. Read all six required files. Three isolated worktrees created under P:\AI Projects\Aera-workspaces.
Implemented immutable posting commands, exact decimal validation, canonical command IDs, native date/text limits, account ownership/status/commodity checks, inclusive period locks, nonposting rejection and deterministic request hashing.
Validation evidence: 17 tests passing after initial RED and independent-review regression RED/GREEN. See evidence/validation-red.txt, validation-green.txt, validation-boundaries-red.txt and validation-boundaries-green.txt.
Architecture: native GnuCash remains the sole engine; the .aera envelope stores opaque native snapshots plus application records, not an independent ledger.
In progress: transactional envelope/draft tests; simplified company/native adapter; complete source/license acquisition; UI UX Pro Max installation/design system; unchanged GnuCash build and upstream tests. None of those native/product gates is claimed complete yet.
Environment: P: small-file operations are unusually slow and New Tunnel intermittently times out. Work stays on P:. No filesystem repair, C: toolchain installation or global Git configuration change.


## Storage format v2 checkpoint

Date: 2026-11-30 (America/Chicago). This is a development checkpoint; no complete product milestone is accepted.

- Published foundation commit: 031e031c15041d5a522600f0e01b4f30e47d0359; remote main was verified at that exact commit.
- Implemented a SQLite envelope holding opaque GnuCash-produced bytes, metadata, drafts, audit events and command receipts. There is no secondary ledger. Format v2 retires posted draft identifiers permanently, preventing stale editors from reusing a consumed revision lifetime.
- Verified 17 strict-validator tests plus two real SQLite in-memory draft/rollback tests. A separate real-disk smoke test passed in 478.207 seconds and reopened the written company file after publication. Evidence and per-file SHA-256 values are recorded in evidence/storage-verification.json.
- The disk fixture contains explicitly synthetic opaque bytes. It proves envelope behavior only; native GnuCash creation, posting and serialized-book reopening are not yet verified. Full disk suite, process-crash/power-loss behavior, encryption and production multi-user acceptance remain open.
- Draft Taxora JSON contracts now distinguish financial transfers, availability states, approved adjustment proposals and tax-only overlays. These are draft interface artifacts; no end-to-end Taxora transfer is claimed. Cross-record and accounting validation are still required.
- P: filesystem operations are severely delayed: a focused disk test took approximately eight minutes and prior suites were stopped after extended I/O stalls. Durability settings were retained, and active recovery files were preserved. Root cause has not been established.
- GnuCash toolchain extraction, a complete native build, upstream tests and Python bindings remain blockers. Company service/CLI and upstream review work are developed in separate branches and require verified integration before they can be claimed available from main.

Exact files for this checkpoint: src/aera/storage.py; tests/test_storage.py; tests/test_storage_lifetime.py; tests/test_storage_memory.py; tests/test_storage_disk_smoke.py; evidence/storage-red.txt; evidence/storage-memory-red.txt; evidence/storage-memory-green.txt; evidence/storage-disk-smoke.txt; evidence/storage-verification.json; INTEGRATION_SPEC.md; schemas/taxora-transfer-v1.schema.json; schemas/taxora-adjustment-v1.schema.json; AGENTS.md; PROGRESS.md.

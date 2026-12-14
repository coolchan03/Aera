# Progress

## 2026-12-14 core bookkeeping session (branch claude/core-bookkeeping)

Engineering status: application-level bookkeeping modules implemented and unit-tested with synthetic data. No product acceptance gate is claimed; the pinned GnuCash 5.17 Windows build is still not verified.

- Fixed: two company tests crashed in a fresh checkout because the .runtime folder did not exist.
- Native check: the real-engine test (create, post, save, reopen, refused post keeps the book) passed 13 of 13 on GnuCash 5.5 on Linux through an explicit test-only version pin. This verifies the adapter against a real engine, not the pinned 5.17 build. See evidence/native-gnucash-5.5-linux.txt. The production CLI accepts only the pinned release.
- Storage format 3: additive records, append-only history, permanent hash-chained reconciliations and deduplicated documents, guarded by SQLite triggers. Format-2 files are read unchanged and upgraded only on their first write, after a verified pre-upgrade copy is kept.
- Pure modules with unit tests: eight entity-type charts with account roles; management and tax-basis reports; reconciliation change warnings; hidden autosave backups; documents; fixed assets, land/building split, depreciation and valuations; repairs warning; inventory costing; transaction rules; categorization from history; recurring labels.
- Test counts before the CLI work: 232 run, 231 passed, 1 native test skipped by default (pure, storage and memory suites); native suite 13 of 13 on GnuCash 5.5 when enabled. A skipped native test is not counted as passing.
- Code review of the branch found 10 issues; all were fixed with regression tests (regex rules that could hang, roles inferred from codes alone, tax treatment for a business with no tax type, silent format upgrade on read, document kind tied to the stored file, asset documents keyed wrongly, valuation ids shared across assets, unchecked tax figures, a CLI version-pin override, and this record).
- CLI commands for documents, assets, repairs check, reconciliation, inventory, rules and suggestions. Every write needs --actor; permanent or accepting steps (reconcile finish, accept a researched value) also need --approve. A second review found 10 CLI issues; all fixed with tests. Suite: 264 run, 263 passed, 1 native test skipped by default.
- Open: pinned 5.17 Windows build on P:, desktop interface, encryption, and crash acceptance.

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


## 2026-12-01 integrated foundation checkpoint

Engineering status: foundation implemented within the verification scope below. All 24 product acceptance gates remain open; no production accounting, native-build, payroll or jurisdictional coverage claim is made.

Source checkpoints retained for provenance:
- foundation: 24ef8478ffc8f597ed52ca7a2b9e3ced024de6fa
- upstream: 5048c2287e5519cb5e443d02d7693201aa70b8d9
- baseline: 35a8beba31a5a99c2aa47fb3c0c881ed7908a10f
- company: 4f94cca5426d92c2b1a82b59efb089f478ed1083

### Implemented and verified scope

- Strict journal validation rejects exact imbalance, unsupported/posting accounts, lossy numeric input, invalid native dates/text, stale company identity and locked periods. No imbalance account is generated by Aera.
- Storage format v2 atomically publishes opaque native book bytes with audit events, command receipts and exact draft consumption; retired draft identities prevent stale-editor reuse. GnuCash remains the sole authoritative ledger.
- Company service and CLI provide validated profiles, four zero-balance starter charts, company discovery, drafts, posting and period-lock commands. The native worker verifies the candidate logical state and a second isolated process reopens the exact saved bytes before publication. Actual native execution remains unverified.
- The fresh consolidated selection ran 38 tests: 37 passed and one real-native test was explicitly skipped. It covers 17 validator tests, two SQLite-memory tests, six company boundaries and 12 controlled native-adapter tests. The auxiliary acquisition/packed-checkpoint selection passed all 18 tests. CLI template output matched business 18, HOA 19, nonprofit 18 and government 18 accounts.
- Earlier unchanged-storage evidence includes one passing real-disk smoke test (478.207 seconds) using explicitly synthetic opaque bytes. It verifies envelope persistence and conflict behavior; it does not verify GnuCash accounting or power-loss recovery.
- All 21 listed primary source archives are downloaded, pinned to exact revisions and hash-verified. Complete archive bytes remain on P:. Notices and revision evidence are retained. Primary archive verification does not establish submodule/LFS completeness, dependency locking or license compatibility of a distributed product.
- UI UX Pro Max is pinned and installed: 50 original skill files are hash-verified, its supported generator completed, and Aera token checks passed 30 contrast cases. The preserved generator seed has documented desktop/theme overrides. No rendered application UI is claimed.
- REA has a source-only interoperability/security review. No proprietary target or REA runtime was executed. Powerful host tools and optional HTTP MCP exposure require isolated, authenticated, permission-scoped use.
- Architecture, the full product plan and 24 milestone gates cover Aera Desktop/Online/Mobile, reports and traceability, banking/imports, customers/vendors, loans, assets/mileage, payroll/tax jurisdictions, storage/security, AI/MCP and Taxora. Draft Taxora schemas distinguish financial records, approved adjustment proposals and tax-only overlays; executable shared transfers are not implemented.
- Build runners now resolve evidence paths from their current checkout rather than a retired worktree. The four synthetic build-environment tests pass; they do not run the native compiler or GnuCash tests.

### Remaining blockers and limits

- MSYS2 extraction was stopped incomplete after measured extreme P: file I/O latency. Verified downloads and partial extraction remain intact. Native configure, compilation, installation, upstream tests, bindings import and real create/post/save/reopen have not run.
- The prepared GnuCash 5.17 plan is for a headless engine/SQL/Python foundation. A complete desktop GUI build and a locked reproducible rebuild remain acceptance requirements.
- Fourteen full company workflow tests, the full storage disk suite, crash/power-loss recovery, encrypted company/staging/backup files and production multi-user authorization remain unverified. Development company envelopes are plaintext.
- National payroll/tax coverage, genuine cash/accrual reports, imports/bank feeds, report designer, loan/asset/payroll engines and a usable desktop/online/mobile UI are later implementation gates, not completed features.
- Whole-application licensing and packaging remain unresolved. The provisional untracked packaging file is excluded from the checkpoint. No unrelated accounting engine was merged.
- Native worker and verification subprocesses use controlled environment values; tests use synthetic credentials. Affected historical diagnostic material is excluded from the commit.
- All project/source/build artifacts remain on P:. No recovery files were deleted, no filesystem repair was performed and no global Git safe-directory exception was added.

Exact incoming checkpoint paths, prepared document/path edits, source SHA-256 values and complete observed test records are in evidence/integration-verification.json. The integration changes exactly these paths (including this progress record and its verification artifact):

- .agents/.gitattributes
- .agents/skills/ui-ux-pro-max/LICENSE
- .agents/skills/ui-ux-pro-max/SKILL.md
- .agents/skills/ui-ux-pro-max/data/app-interface.csv
- .agents/skills/ui-ux-pro-max/data/catalog-summary.json
- .agents/skills/ui-ux-pro-max/data/charts.csv
- .agents/skills/ui-ux-pro-max/data/colors.csv
- .agents/skills/ui-ux-pro-max/data/data-provenance.json
- .agents/skills/ui-ux-pro-max/data/google-font-licenses.json
- .agents/skills/ui-ux-pro-max/data/google-fonts.csv
- .agents/skills/ui-ux-pro-max/data/icons.csv
- .agents/skills/ui-ux-pro-max/data/landing.csv
- .agents/skills/ui-ux-pro-max/data/motion.csv
- .agents/skills/ui-ux-pro-max/data/phosphor-icons-upstream.json
- .agents/skills/ui-ux-pro-max/data/products.csv
- .agents/skills/ui-ux-pro-max/data/react-performance.csv
- .agents/skills/ui-ux-pro-max/data/stacks/angular.csv
- .agents/skills/ui-ux-pro-max/data/stacks/astro.csv
- .agents/skills/ui-ux-pro-max/data/stacks/avalonia.csv
- .agents/skills/ui-ux-pro-max/data/stacks/flutter.csv
- .agents/skills/ui-ux-pro-max/data/stacks/html-tailwind.csv
- .agents/skills/ui-ux-pro-max/data/stacks/javafx.csv
- .agents/skills/ui-ux-pro-max/data/stacks/jetpack-compose.csv
- .agents/skills/ui-ux-pro-max/data/stacks/laravel.csv
- .agents/skills/ui-ux-pro-max/data/stacks/nextjs.csv
- .agents/skills/ui-ux-pro-max/data/stacks/nuxt-ui.csv
- .agents/skills/ui-ux-pro-max/data/stacks/nuxtjs.csv
- .agents/skills/ui-ux-pro-max/data/stacks/pyside6-qss.csv
- .agents/skills/ui-ux-pro-max/data/stacks/react-native.csv
- .agents/skills/ui-ux-pro-max/data/stacks/react.csv
- .agents/skills/ui-ux-pro-max/data/stacks/shadcn.csv
- .agents/skills/ui-ux-pro-max/data/stacks/svelte.csv
- .agents/skills/ui-ux-pro-max/data/stacks/swiftui.csv
- .agents/skills/ui-ux-pro-max/data/stacks/threejs.csv
- .agents/skills/ui-ux-pro-max/data/stacks/uno.csv
- .agents/skills/ui-ux-pro-max/data/stacks/uwp.csv
- .agents/skills/ui-ux-pro-max/data/stacks/vue.csv
- .agents/skills/ui-ux-pro-max/data/stacks/winui.csv
- .agents/skills/ui-ux-pro-max/data/stacks/wpf.csv
- .agents/skills/ui-ux-pro-max/data/styles.csv
- .agents/skills/ui-ux-pro-max/data/typography.csv
- .agents/skills/ui-ux-pro-max/data/ui-reasoning.csv
- .agents/skills/ui-ux-pro-max/data/ux-guidelines.csv
- .agents/skills/ui-ux-pro-max/references/pro-rules.md
- .agents/skills/ui-ux-pro-max/references/quick-reference.md
- .agents/skills/ui-ux-pro-max/scripts/core.py
- .agents/skills/ui-ux-pro-max/scripts/design_system.py
- .agents/skills/ui-ux-pro-max/scripts/preview.py
- .agents/skills/ui-ux-pro-max/scripts/reasoning_contract.py
- .agents/skills/ui-ux-pro-max/scripts/search.py
- .agents/skills/ui-ux-pro-max/scripts/validate_data.py
- ARCHITECTURE.md
- COMPANY_WORKFLOW.md
- MASTER_PLAN.md
- MILESTONES.md
- PROGRESS.md
- README.md
- UPSTREAM_MANIFEST.json
- design-system/.gitattributes
- design-system/aera/MASTER.md
- design-system/aera/README.md
- design-system/aera/aera-tokens.json
- design-system/aera/pages/desktop-workspace.md
- docs/GNUCASH_BASELINE.md
- docs/PACKED_CHECKPOINT.md
- docs/REA_REVIEW.md
- docs/UPSTREAM_REVIEW.md
- evidence/company-foundation-verification.json
- evidence/gnucash/acquisition-url-correction.json
- evidence/gnucash/baseline-preparation.json
- evidence/gnucash/build-environment-tests.txt
- evidence/gnucash/msys-extraction-progress.json
- evidence/gnucash/superseded-process-recheck.json
- evidence/integration-verification.json
- evidence/upstream/.gitattributes
- evidence/upstream/PROGRESS_FRAGMENT.md
- evidence/upstream/archive-verification.log
- evidence/upstream/completion-result.json
- evidence/upstream/design-system-generation-retry.log
- evidence/upstream/design-system-generation.log
- evidence/upstream/design-token-check.log
- evidence/upstream/design-token-contrast.json
- evidence/upstream/focused-verification.json
- evidence/upstream/index-byte-verification.json
- evidence/upstream/licenses/actualbudget--actual/LICENSE.txt
- evidence/upstream/licenses/frappe--erpnext/attributions.md
- evidence/upstream/licenses/frappe--erpnext/license.txt
- evidence/upstream/licenses/frappe--frappe/LICENSE
- evidence/upstream/licenses/frappe--frappe/attributions.md
- evidence/upstream/licenses/frappe--hrms/license.txt
- evidence/upstream/licenses/gnucash-pocket--gnucash-android/LICENSE
- evidence/upstream/licenses/intuitdeveloper--qbxml_sdk_samples/LICENSE
- evidence/upstream/licenses/intuitdeveloper--qbxml_sdk_samples/NOTICE
- evidence/upstream/licenses/intuitdeveloper--sampleapp-quickbooksv3api-python/LICENSE
- evidence/upstream/licenses/intuitdeveloper--sampleapp-quickbooksv3api-python/NOTICE
- evidence/upstream/licenses/intuitdeveloper--sampleapp-quickbooksv3api-python/NOTICE.txt
- evidence/upstream/licenses/joshuabach--gnucash-web/LICENSE
- evidence/upstream/licenses/modelcontextprotocol--python-sdk/LICENSE
- evidence/upstream/licenses/morluto--rea/LICENSE
- evidence/upstream/licenses/morluto--rea/THIRD_PARTY_NOTICES.md
- evidence/upstream/licenses/nextlevelbuilder--ui-ux-pro-max-skill/LICENSE
- evidence/upstream/licenses/ollama--ollama/LICENSE
- evidence/upstream/licenses/openclaw--openclaw/LICENSE
- evidence/upstream/licenses/openclaw--openclaw/THIRD_PARTY_NOTICES.md
- evidence/upstream/licenses/paddlepaddle--paddleocr/LICENSE
- evidence/upstream/licenses/payroll-engine--payrollengine/LICENSE
- evidence/upstream/licenses/plaid--plaid-python/LICENSE
- evidence/upstream/licenses/sdementen--piecash/LICENSE
- evidence/upstream/packed-helper-tests.json
- evidence/upstream/review-result.json
- evidence/upstream/snapshot-result.json
- evidence/upstream/ui-skill-files.json
- evidence/upstream/unit-tests.log
- evidence/upstream/upstream-lock.json
- evidence/upstream/verify-result.json
- scripts/aera.ps1
- scripts/check_design_tokens.py
- scripts/gnucash-build-runner.py
- scripts/gnucash-prefetch-archives.py
- scripts/gnucash-prepare.py
- scripts/gnucash-test-build-environment.py
- scripts/install_ui_skill.py
- scripts/packed_checkpoint.py
- scripts/test-foundation.ps1
- scripts/upstream_sources.py
- src/aera/__main__.py
- src/aera/_gnucash_worker.py
- src/aera/cli.py
- src/aera/company.py
- src/aera/engine.py
- src/aera/templates.py
- tests/test_company.py
- tests/test_native.py
- tests/test_packed_checkpoint.py
- tests/test_upstream_sources.py

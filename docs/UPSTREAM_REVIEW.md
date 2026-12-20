# Supplemental upstream source and reuse review

## Scope and evidence

This review covers the 18 supplemental repositories in [upstream-lock.json](../evidence/upstream/upstream-lock.json). GnuCash core, its Windows build project, and its documentation are covered by the separate baseline review. The lock records exact commits, source URLs, archive SHA256 values, detected license/notice files, and acquisition status. The snapshot-result.json and verify-result.json files are the authoritative acquisition and integrity results. A downloaded candidate is not evidence of a successful build or production suitability.

Complete source ZIPs remain isolated under P:\AI Projects\Aera\upstream\archives. Root license/notice texts are retained in evidence/upstream/licenses. Nested texts remain byte-for-byte in the archives, with detected notice files individually hashed. This inventory does not claim that every source header, dependency grant, trademark, or model license has been cleared. Source ZIPs do not obtain submodule contents or external Git LFS payloads; recorded metadata must be resolved before using those components.

## Integration decision

GnuCash remains the intended sole accounting calculation engine. An Aera SQLite envelope may retain an opaque GnuCash XML snapshot and application metadata; it must not become a competing ledger. No supplemental accounting engine or direct SQL writer has been merged into Aera.

The only copied operational source is UI UX Pro Max, used as a project-local development tool. Its 50 copied files are unmodified, its MIT license is retained, and [ui-skill-files.json](../evidence/upstream/ui-skill-files.json) records every source path and content hash. No standalone accounting, payroll, OCR, bank-feed, or REA snippet was copied into Aera runtime code.

## Candidate disposition

Top-level declarations are starting points for review. Bundled components, dependencies, hosted-service terms, and a future combined distribution require their own assessment.

| Repository | Top-level declaration | Present use and unresolved boundary |
| --- | --- | --- |
| GnuCash-Pocket/gnucash-android | Apache-2.0 | Isolated mobile companion. No code is copied into Aera. The `android-build` workflow builds its development debug APK from pinned upstream commit `3e8a9a976a0aa8d20c8d0edb1fe7c0dbaf950501` (3.3.1) as a separate `gnucash-pocket-android` artifact with the license text; see [architecture/android-gnucash.md](architecture/android-gnucash.md). Not integrated with Aera and not a GnuCash ledger engine. |
| joshuabach/gnucash-web | GPL-3.0-or-later in README | Isolated web workflow reference; piecash/direct-database posting is not an approved Aera path. Submodules retain separate terms. |
| sdementen/piecash | MIT | Isolated SQL-format reference. Its README points development to another maintained fork; retain this requested pin and do not bypass engine validation. |
| frappe/erpnext | GPL-3.0 text | Isolated ERP workflow reference. No accounting engine copied; exact grants, distribution compatibility, and jurisdiction-specific rules remain pending. |
| frappe/hrms | GPL-3.0 text | Isolated HR/payroll reference. Effective dates, jurisdictions, and rule coverage need independent authoritative evidence and tests. |
| frappe/frappe | MIT | Isolated framework reference. Its persistence/permissions are not automatically Aera architecture; preserve bundled attributions. |
| Payroll-Engine/PayrollEngine | MIT | Isolated payroll schema/example/testing reference; configurability does not establish verified US federal/state/local rules. |
| actualbudget/actual | MIT | Isolated local-first budgeting/import reference; its personal-finance model is not adopted as the professional ledger. |
| simplefin/simplefin-example | Explicit grant must be established | Reference only. If no grant is present, do not copy code; use documented protocol behavior and separately reviewed service access. |
| plaid/plaid-python | MIT | Uninstalled adapter candidate. SDK licensing does not supply service access, consent, or approval to post imports. |
| IntuitDeveloper/QBXML_SDK_Samples | Apache-2.0 and NOTICE | Isolated interoperability samples. README identifies older 32-bit samples and developer-service terms; no installers or sample workbooks executed/imported. |
| IntuitDeveloper/SampleApp-QuickBooksV3API-Python | Apache-2.0 and notices | Isolated OAuth/API example. README limits production applicability; security and data handling are not adopted wholesale. |
| nextlevelbuilder/ui-ux-pro-max-skill | MIT | Project-local development tool, with attribution/hashes and successful generator execution. Reviewed Aera overrides address unsuitable catalog output. |
| morluto/rea | MIT for its own code; third-party terms | Source-only evaluation; see [REA_REVIEW.md](REA_REVIEW.md). No runtime or analysis provider installed or executed. |
| PaddlePaddle/PaddleOCR | Apache-2.0 | Isolated OCR candidate. Dependencies, model weights, language assets, and their specific terms remain unselected. |
| ollama/ollama | MIT for server source | Isolated local AI candidate. Model licenses are separate; no service/models installed. Future model/cache locations must remain on P:. |
| openclaw/openclaw | MIT for project source | Isolated agent candidate. Use permission-scoped operations; model output cannot authorize posting or override validation. |
| modelcontextprotocol/python-sdk | MIT | Isolated transport candidate. Protocol compatibility does not provide authentication, audit, permissions, or financial approval. |

The source repository URL and immutable commit URL for every row are in the lock. Root license texts and the archived source are the evidence for these declarations. Compatibility remains pending for future runtime reuse; identifying a top-level license is not a blanket approval to combine engines.

## Reproduce and verify

Run from a P: checkout, with PYTHONDONTWRITEBYTECODE=1 and TEMP/TMP directed to the project's P: temporary directory. No global Git configuration or software installation is required.

    python scripts/upstream_sources.py snapshot --manifest UPSTREAM_MANIFEST.json --source-root "P:\AI Projects\Aera\upstream" --lock evidence/upstream/upstream-lock.json
    python scripts/upstream_sources.py fetch --source-root "P:\AI Projects\Aera\upstream" --lock evidence/upstream/upstream-lock.json
    python scripts/upstream_sources.py verify --source-root "P:\AI Projects\Aera\upstream" --lock evidence/upstream/upstream-lock.json

Snapshot explicitly creates missing pins; existing pins are reused. Fetch reconstructs missing exact-revision archives and rejects hash mismatches. Verify checks identity, archive hashes, notice inventories, and retained root texts. Incomplete or duplicated expected repository sets must fail.

The helper rejects non-P: outputs and unsafe member paths. It does not execute downloaded source or install dependencies. The source-acquisition tests exercise tampering, path escape, identity mismatch, lock completeness, symlinks, and submodule disclosure without network access. Git attributes preserve hashed source/notice bytes across Windows line-ending settings.

## Before further reuse

Record each copied file/snippet's exact source revision, original/copied hashes, license/notice, modifications, and intended Aera boundary. Preserve applicable notices and review combined-distribution obligations before integrating code. Do not infer GPL/Apache compatibility from a repository badge.

For imports, payroll, OCR, AI, and bank feeds, use synthetic contract fixtures, source IDs/hashes, idempotent retries, explicit unsupported cases, deterministic validation, and required human approval. Do not introduce a second posting engine to simplify an adapter.

No proprietary application assets, client credentials, or reference workbooks are tracked as Aera deliverables. Source acquisition and UI generation are verified separately from application builds and upstream test suites. This review does not claim unexecuted suites pass.

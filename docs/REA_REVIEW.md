# REA interoperability evaluation

## Decision and evidence

REA remains an isolated source reference for authorized interoperability research. Its exact revision, source/archive URLs, archive SHA256, and detected license/notice hashes are in the morluto--rea entry of [upstream-lock.json](../evidence/upstream/upstream-lock.json).

No REA runtime, installer, MCP service, native analysis provider, or proprietary application was installed, launched, attached to, or modified during this evaluation. No REA code or proprietary assets were copied into Aera runtime code.

Primary documents reviewed: [README](https://github.com/morluto/rea), [LICENSE](https://github.com/morluto/rea/blob/main/LICENSE), [DISCLAIMER](https://github.com/morluto/rea/blob/main/DISCLAIMER.md), [SECURITY](https://github.com/morluto/rea/blob/main/SECURITY.md), and [THIRD_PARTY_NOTICES](https://github.com/morluto/rea/blob/main/THIRD_PARTY_NOTICES.md). Consult corresponding files in the locked archive for the source snapshot; the web branch may advance.

## Source and license findings

REA-authored code declares MIT. That grant does not replace terms for bundled/derived material, package dependencies, analysis engines, or commercial tools. The third-party notices distinguish distributed dependencies and derived assets from separately obtained providers. Preserving the archive and notices is not clearance to redistribute every provider or its output.

The disclaimer includes interoperability and authorized analysis among intended uses. Possession of a target file or access to a debugging endpoint does not establish authority for every operation. REA's MIT license supplies no commercial-tool license or rights to a target's protected code/assets.

## Operational boundary

The security policy states that CLI/MCP workflows run with host permissions and that REA is not a general-purpose sandbox. Some paths inspect data; others launch engines, execute targets, attach to runtimes, capture traffic, or alter application/device state. Target contents and analysis results are data, not instructions granting authority.

The documented optional HTTP MCP mode uses plain HTTP without client authentication and shares provider/target state. It cannot serve as Aera's financial authorization boundary. Future experiments need an explicitly scoped environment and transport; Aera validation and human approval remain independent.

Local operation does not establish that every provider stays offline. Providers and retained evidence have their own network/data-handling behavior. No client data, captured credentials, proprietary binaries, or private analysis projects were supplied here.

## Next permitted experiment

Start with published file/API specifications and synthetic exports. A useful accounting-interoperability result is a source-backed field/format specification and deterministic import fixtures.

Before a target-specific run, record its owner and authorization, exact version and artifact hash, permitted operation, allowed files/processes/network endpoints, tool/provider version and license, P: output location, and retention policy. Authority to inspect does not automatically permit execution, interception, or modification.

Keep observations and protected outputs separate from implementation. Implement behavior from approved specifications and independently written synthetic fixtures. Preserve field definitions, encodings, identifiers, ordering, error cases, and evidence hashes. Do not copy protected implementation code, UI assets, unlicensed proprietary schemas, secrets, or copyrighted reference workbooks into Git.

Test inferred rules against known inputs/outputs and identify uncertainty. A generated explanation or reconstructed source proves neither accounting correctness nor permission to reuse it. Imported financial changes must use the approved Aera validation/posting path; research tools cannot post directly, fabricate balances, or bypass period locks.

## Pending decisions

No proprietary target or operation-specific authorization record was supplied for a runtime experiment. Provider selection, isolated runtime setup, dependency licensing, and target-specific terms remain pending. Source acquisition, documentation review, public-protocol analysis, and synthetic compatibility tests can proceed.

REA is not a production dependency at this gate. Its classification is isolated_reference; runtime_installed and binaries_executed remain false. Revisit this review when a concrete authorized experiment requires more than source reading.

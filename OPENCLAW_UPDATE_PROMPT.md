# OpenClaw update prompt — Aera

Work on the Aera repository at `D:\AI Projects\Aera`. The verified migration target is D:, not P:.

## Required reading before changing code

Read `AGENTS.md`, `UNFINISHED_WORK.md`, `PROGRESS.md`, `MASTER_PLAN.md`, `MILESTONES.md`, `ARCHITECTURE.md`, and `INTEGRATION_SPEC.md`. For interface work also read `design-system/aera/README.md`, its page override, and `design-system/aera/REDESIGN_SPEC.md`.

Inspect Git status, the current branch, recent commits, worktrees, and open differences before editing. Do not assume parallel worktree changes are merged. Never commit migration-caused mass deletions, client data, credentials, proprietary workbooks, downloaded binaries, caches, or generated build products.

## Update workflow

1. Create a new branch from the latest reviewed Aera branch; do not develop directly on `main`.
2. Use `D:\AI Projects\_Scratch\Aera-OpenClaw` only for disposable downloads, generated analysis, and temporary files.
3. Select a specific unfinished item from `UNFINISHED_WORK.md` and the milestone documents. State its acceptance criteria before implementation.
4. Preserve the single authoritative ledger and native GnuCash boundary. Do not fabricate balances, tax rules, passing results, or native-integration evidence.
5. Implement the smallest coherent production change, update tests, and use synthetic fixtures only.
6. Run focused tests, then the broadest relevant regression suite available. Distinguish passing, failing, skipped, unavailable-native, and unrun checks.
7. Update `PROGRESS.md` and `UNFINISHED_WORK.md` accurately. Remove an unfinished item only when its documented acceptance evidence passes.
8. Review `git diff`, run `git diff --check`, scan staged files for secrets and unintended binaries, then commit with a descriptive message.
9. Push the branch to `origin`. Report the branch, commit hash, tests, failures, skipped checks, changed files, and remaining blockers. Do not claim a release unless every applicable gate passes.
10. After the push and verification, delete only `D:\AI Projects\_Scratch\Aera-OpenClaw`; never delete the repository, worktrees, evidence, recovery files, or shared scratch root.

If GitHub authentication, native dependencies, or project state blocks a safe update, preserve all work on a named branch and report the exact blocker rather than bypassing controls.

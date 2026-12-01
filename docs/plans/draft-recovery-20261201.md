# Draft recovery discovery implementation plan

Date: 2026-12-01
Base: 314d20a4bc537608112f3b1ffacbf6ae7ba8c4b3
Scope: one verified M03 increment; M03 remains open.

## Contract

Users must be able to find incomplete drafts after restarting without remembering an ID.
Add CompanyStore.list_drafts(*, limit=100, offset=0), returning only draft_id,
revision and updated_at. Order by updated_at descending and draft_id ascending
for ties. Use parameterized LIMIT/OFFSET. Accept exact integers only:
limit 1..1000; offset 0..9223372036854775807. Validate before opening a file.
Empty and out-of-range pages return [].

Add aera draft-list COMPANY [--limit N] [--offset N]. Existing draft-show reads the
selected payload and draft-save continues with its returned revision. These
operations work without native GnuCash. Listing does not mutate accounting,
drafts, receipts or audit state. Each page reflects the current data; concurrent
autosaves can reorder pages. No schema, accounting engine or permission change.

Authority: MASTER_PLAN.md companies/drafts section, MILESTONES.md M03,
COMPANY_WORKFLOW.md, and the user's explicit authorization to continue implementation.

## Execution

1. Verify the clean base; isolate on dev/draft-recovery-20261201. Run existing
   validator and SQLite-memory tests. Write focused storage and CLI recovery
   tests first; record their missing-feature failure.
2. Implement the bounded storage query and CLI command. Verify exact ordering,
   pagination, metadata-only output, unchanged state, consumed-draft exclusion,
   invalid pagination and list/show/save recovery. Include a real .aera restart
   test using opaque synthetic payload bytes, explicitly not native accounting.
3. Run the focused regressions and feasible project suite, review the whole diff
   independently, update user documentation and PROGRESS.md with exact scope,
   actual results and native blockers, then commit verified work.

## Review focus

Inspect read/write separation, SQL parameter binding, strict integer bounds,
data returned by listing, CLI error behavior, and whether any claim confuses
synthetic envelope recovery with native accounting or crash/power-loss recovery.
Check that existing revision, consumption and posting checks remain intact.

## Execution decisions

- Use an isolated branch in the existing clean checkout. The user allows
  branches or worktrees; this avoids another large checkout on P: while old
  worktree registrations and their recovery data remain untouched. Root is the
  only source/Git writer. Native diagnostics use a distinct ignored build path.
- Keep this plan's execution ledger and logs in an ignored P: .tmp directory.
  The skill's POSIX workspace helper is unavailable on this Windows connection;
  use the equivalent explicit ledger without installing tools on C:.
- No native build or full M03 acceptance is implied by this increment.

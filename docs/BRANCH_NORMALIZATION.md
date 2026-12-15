# Aera branch normalization record

Captured 2026-12-15 from the linked worktrees and local Git refs.

## Canonical development line

`codex/aera-consolidation` is the canonical line for the native accounting backend in `src/aera/`. It descends from the requested `dev/draft-recovery-20261201` head `d8c53e0b` and `main` head `314d20a4`. The previous native-journal branch `codex/backend-native-journals` is also an ancestor of this line; its latest commit `cff49f21` is already included.

## Setup and reporting lanes

| Ref | Head | Relationship |
| --- | --- | --- |
| `agent/aera-setup-backend` | `c68d19f4` | FastAPI/SQLAlchemy app tree under `app/`; draft payroll employee and deduction routes |
| `agent/aera-reporting-backend` | `565836b3` | FastAPI app tree; vendor 1099 route wiring |
| `merge/aera-setup-reporting` | `bc5df56e` | Older combined workspace; it does not contain the newest setup/reporting lane heads |
| `codex/aera-normalized-lanes` | `c5251194` | Contains merge commits `753b7ccd` (setup) and `1ee04dc7` (reporting), so both lane heads are consolidated here |
| `codex/aera-accounting-backend` | `2fc201c2` | Separate FastAPI app tree, with no common Git base with the native backend line |

The lane branches and the native backend line have no common Git merge base. Their root trees are separate application implementations: the lane branch has `app/`, while the canonical backend has `src/aera/`. A Git merge with unrelated histories would join both application trees without integrating their data models, transaction boundaries, or runtime. That is not a normalized product state.

## Integration policy and current mapping

Keep one canonical backend line and port applicable behavior into its native services with the acceptance evidence in `BACKEND_CHECKLIST.md`. Preserve the separate lane refs and worktrees as source history; do not delete or wholesale merge them.

- Payroll employees, effective-dated pay, benefits, approval, corrections, wage evidence, and ledger reconciliation are implemented in the native payroll service and tracked under M16/M17. Statutory and authoritative fixture gaps remain open.
- Sales-tax persistence, ledger reconciliation, jurisdiction/location reports and filing exports are implemented in native sales-tax services and tracked under M17. Jurisdictional completeness and native runtime tie-out remain open.
- Check numbering, positive-pay reconciliation, printable checks, and source-linked attachment export/restore have native implementations tracked under M18. Printer, transmission, and bundled backup gaps remain open.
- M08.04 native W-9/1099 eligibility records are accepted at the core gate; the legacy FastAPI endpoint itself is not part of this backend line.

## Worktree preservation

At capture, the original `D:\AI Projects\Aera` worktree on `dev/draft-recovery-20261201` had two changed paths and remains separate. The reporting lane worktree had one changed path; setup was clean. Other independent worktrees were also dirty. Those contents are preserved and were not merged, reset, or cleaned during normalization.

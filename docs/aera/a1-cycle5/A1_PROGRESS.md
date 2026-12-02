# A1 financial features - cycle 5

## Reused foundation and cumulative state

- SlowBooks 2.32.0, recovered Aera base e54fd31044f106c6f4d38bb81ebf16ee567410c6.
- Reused the cycle-4 loan, mileage and asset recovery branch at c6796862d635efc04c8c3f2019b76e6839d9b2a5 (tree e9fbe1fbda7a958d7850115fbc4935b8ee4d72ba).
- The prior P: cumulative reporting and recovery merge was confirmed at 80ca2c8655520e61c7d60353c6b86f7e6c002807. This feature branch changes loan files and small shared registration points, not reporting code. An isolated cumulative merge is needed to retain both histories.

## Implemented

- Saved company-local loan profiles with lender, optional original principal and commencement date, forecast balance date, exact Decimal terms, notes and optional dedicated liability account.
- Immutable revision history and archive/reactivate workflows. Expected revision prevents lost updates. Unique UUID retries and unique active account claims prevent duplicates. Account identities are checked against the live chart before use.
- Historical schedule regeneration with saved calculation-format identifier and SHA-256 forecast fingerprint; changed calculation is explicitly flagged. Reuses the existing amortization planner rather than maintaining a new ledger.
- Lender statement checks preserve the independent stated principal, as-of accrual GL principal, count of ledger lines, source reference, note, operator and revision. Reopening a check compares the historical observation with a current GL reading and reports changes. Neither check nor forecast posts a journal.
- Optional conservative A2 bank-payment proposal: current profile/revision, forecast fingerprint, unmatched withdrawal, exact due date and cash amount, exact prior-day ledger principal, and absence of same-day liability movements. Proposal always requires human lender verification; it is not a bank match or posting instruction.
- Native page controls for profile list/load, create, revise, archive/reactivate, read-only saved schedule view, CSV output, statement comparison and history. Guard stale company/route replies and disable controls while requests are in progress.

## Verification

73 Python tests passed, including previous loan calculations/precision, saved profile API, independent SQLite concurrent sessions, company isolation and the additive migration test. 26 Node tests passed, including seven new profile and UI-state contracts and prior planner/payment-review regressions. Three Chromium page cases skipped because the runner administrator blocked browser navigation. Python tests use actual FastAPI routes and disposable SQLite companies, not a mocked accounting ledger. The route-only harness excludes the upstream authentication middleware because full-app dependencies are incomplete; full authenticated, encrypted-company, PostgreSQL, packaged desktop and real browser verification remain required. Existing ledger row preservation and nonposting behavior were asserted.

Migration a84c5d62f9a7 creates three additive tables after a83c4d51f8e6. Empty downgrade/re-upgrade succeeds; a populated downgrade refuses without deleting saved evidence. Coordinate the chain with Codex; never migrate production data during recovery. No other agent workspace or production company data was modified.

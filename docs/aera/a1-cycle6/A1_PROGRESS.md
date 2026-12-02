# A1 development cycle 6 — reviewed book fixed-asset workflows

Base feature commit: `0fcaf64a3895a847075fb99d76c4f2debbc3e0b2` (cycle 5). Its verified P: cumulative counterpart is `41b61ec19e338ca2fe83dc39ac13e04c2966cc19`. This cycle changes only the existing fixed-asset feature, additive migration, tests and A1 documentation.

## Delivered

- Explicit book-depreciable/nondepreciable asset types. The additive migration defaults existing types to depreciable, preserving their behavior. Existing used types cannot have their classification flipped; a new category is required. Nondepreciable assets skip book charges and may be retired without depreciation-account mappings.
- Native book depreciation preview with exact-cent amounts, current register and linked-journal evidence, and a review digest. The user-facing posting form requires review; legacy callers retain the optional token for compatibility. Posting rechecks evidence, mappings, closing dates and the token under native write/row locks. A cutoff behind a linked charge, unsupported accumulated depreciation or incompatible journal evidence blocks overlapping charges.
- Disposal preview, zero-proceeds retirement and optional final book depreciation. The user can review proceeds, carrying value and gain/loss. Any final depreciation and disposal journals post atomically, with rollback on failure. The existing API's no-catch-up default remains for compatibility; the new depreciable-asset UI selects catch-up by default. The native gain/loss account is checked for collisions rather than silently reusing an unrelated account.
- Book history displays linked acquisition, opening balance, depreciation and disposal journals, separates opening from actually posted annual depreciation, and exposes voided or incompatible source evidence. JSON export and journal drill-down are available. Historical amounts are not fabricated from the current rate.
- Read-only forward book depreciation forecast for monthly, quarterly or annual runs, up to 120 scheduled cutoffs. Uses the native calculation on an in-memory copy of the current register, including salvage caps and cadence effects. Annual totals, per-run carrying values and JSON export; no journals or tax records are created.
- Register-to-accrual-GL reconciliation, shared account mappings grouped once, disposed assets excluded from current carrying value, unavailable balances and account conflicts reported explicitly. This is a current-register/all-posted-dates control, including future-dated journals, not historical as-of reconciliation or proof of individual assets.
- Exact-cent input boundaries for API/CSV; nonfinite, overprecision and out-of-range import amounts refused independently, preserving valid neighboring rows. Source identity distinguishes asset opening journals from unrelated opening-balance entries.

## Verification

Final focused verification in the temporary isolated source copy, using real native routes, migrated synthetic SQLite companies, real journal writer, and request-scoped database sessions:

| Suite | Passed |
| --- | ---: |
| Asset workflow, legacy fixed-assets and tax-evidence tests | 80 |
| Classification migration and two competing-request tests | 3 |
| Legacy acquisition, service dates and import regressions | 24 |
| JavaScript review/forecast contracts and original service-date test | 11 |
| Total | 118 |

There were no failures in the final isolated runs. An earlier combined run timed out; the migration/concurrency suite was subsequently rerun separately and passed. The legacy harness adapted only fixture imports/source path and mounted the actual additional routers, avoiding unavailable full-app Stripe dependencies. The browser tests are Node VM contract tests, not a live browser. The migration test verifies all preexisting row data, foreign keys, schema alignment for the changed table, empty downgrade and refusal to downgrade populated nondepreciable evidence. Concurrency tests use two independent requests/connections against a file-backed migrated database.

## Remaining

No statutory federal or state tax depreciation, MACRS, recapture, automatic improvement-basis allocation or Taxora transfer is introduced here. Existing tax workpapers remain independent. Native whole-calendar-month straight-line/declining-balance policies remain unchanged; forecasts are sensitive to selected run dates. A legacy unlinked purchase remains a review warning, not invented evidence or an automatic posting refusal. Changing historical mappings may require manual ledger review; no automated remediation. Full authenticated app, actual browser, PostgreSQL, encryption and desktop verification remain outstanding. No production data changed, no central release or integration, no other agent workspace changes.

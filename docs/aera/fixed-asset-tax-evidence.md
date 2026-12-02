# Fixed asset tax workpapers and improvement components

Aera extends the SlowBooks fixed asset register, not its ledger. SlowBooks Pro 2026 — originally created by Trent Von Holten. The original license remains unchanged. Pinned upstream: `9b7ae33a87ba53f60f84426cc2724f3b99b56637`; prerequisite candidate tree: `82d13709c5efb5ff52d73f2dac5594eb8ead8bf8` (mileage checkpoint `4963016e3c799871e3ea25f9cf26114dcd605bca`).

## Operator workflow

Open **Fixed Assets → Tax evidence…** on an asset row. Existing book cost, accumulated depreciation, book value, acquisition and service dates remain visible. The new controls are available to the existing authorized daily-books roles; locked roles can view and export. Server permissions remain those of the normal fixed asset router and application middleware. The browser suppresses write controls for locked roles.

For each calendar year and jurisdiction enter an explicitly reviewed tax workpaper. Supported identifiers are `US-FED` and US state/DC postal codes prefixed with `US-`; these identifiers do not imply the application's knowledge of statutory eligibility or rates. Record classification (depreciable or nondepreciable), supporting reason, business-use percentage, opening adjusted tax basis, increases, decreases other than depreciation, and the reviewed depreciation/expensing amount. Enter exact decimal strings with at most two fractional digits. All amounts are already tax-basis/business-use adjusted by the workpaper preparer. The application does not apply the percentage again. In an initial acquisition year, enter the original adjusted cost either in opening basis or as an increase from zero, not both. Amounts are limited to 9,999,999,999,999.99 in the existing USD-cent scope.

Arithmetic only:

```
basis before depreciation = opening basis + increases - decreases
remaining adjusted basis  = basis before depreciation - entered depreciation
```

Nondepreciable or zero-business-use records cannot include positive business depreciation. Explain adjustments and cite the reviewed source. In a disposal year, remaining basis is the basis immediately before disposal, excluding proceeds; no tax gain, recapture, credit, or return is calculated. The recorded book placed-in-service year and ownership dates bound new records. Records with revised book source facts display a warning; prior revisions are not rewritten. An immediately preceding active record in the same jurisdiction is checked for opening-basis continuity; mismatches and intervening missing years are displayed, not silently corrected. This does not enforce completeness of a statutory schedule.

Use **Revise** to append a new version, **Withdraw** for erroneous year/jurisdiction evidence, and **History** to inspect older versions. Withdrawn evidence remains in the report's separate withdrawn section and history; it is not current basis evidence. Explicit replacement requires the current withdrawn revision. There is no DELETE for these records. Changes within a closed calendar year follow the existing closing-date/override policy.

For a capital improvement, first register and account for the improvement as a separate asset through the existing workflow. Then use **Link registered component** from the original asset's evidence dialog. A single-level parent/component relation does not capitalize costs or alter the parent's depreciation. The component has its own acquisition, service date, book and tax records; do not repeat its cost in another asset's basis simply because it is linked. One active parent per component; self links, earlier acquisitions, nested groups and linking disposed assets are refused. Retire an erroneous link without deleting its history. Disposing of one asset does not automatically dispose of another. A change to linked book source attributes is flagged. This is grouping evidence, not an assertion that the acquisition journal has been verified or that every component is eligible for tax treatment.

Export current evidence JSON through the view. The API marks the format `aera.fixed-asset-evidence.v1`, `tax_calculated=false`, `ledger_posted=false`. It includes latest active and withdrawn tax revisions, book values and source token, and current/retired component references. Prior tax revisions are retrieved through the history route. This is a provisional evidence format, not the approved production Taxora exchange. It does not include attachment bytes or a global company identity contract.

## Source locations and migration

- `app/models/fixed_asset_evidence.py`: two additive company-local tables. Tax amounts are integer cents; percentage is integer hundredths of a percent. A unique asset/year/jurisdiction/revision and series/revision retain immutable application history. Component active claim is unique. Neither table holds posted journal balances.
- `app/schemas/fixed_asset_evidence.py`: strict inputs; no JSON floats, exponent notation, overprecision, invalid classification or unsupported jurisdiction keys.
- `app/services/fixed_asset_evidence.py`: exact calculation, source snapshot/token, per-asset write lock and sorted two-asset locking, closing date checks, continuity and source-change warnings.
- `app/routes/fixed_asset_evidence.py`: nested router included by `app/routes/fixed_assets.py`, using `get_db` and the existing request authorization boundary.
- `app/static/js/fixed_asset_evidence.js`, `fixed_assets.js`, `index.html`: existing modal, API wrapper, theme and register action. Guards against delayed results after navigation or company switching. Reuses previously generated UI UX Pro Max guidance; fresh upstream skill generation was not performed here.
- `migrations/versions/a83c4d51f8e6_fixed_asset_evidence.py`: additive revision after `a82b3c40e7d5`. Refuses a downgrade if either evidence table is populated. Take and verify a pre-migration backup; restore that backup for rollback of real populated books. Do not drop the tables manually.
- `tests/test_asset_tax_evidence.py`: route regressions, exact cents, accounting independence, source-token checks and separate-connection races.

## API

All paths are beneath `/api/fixed-assets`, with the existing company and permissions middleware when running the full application.

| Method and suffix | Behavior |
|---|---|
| GET `/{asset_id}/tax-evidence` | Current book snapshot and `book_source_token`, active/withdrawn records, continuity and component evidence |
| PUT `/{asset_id}/tax-evidence/{year}/{jurisdiction}` | Append record; require `expected_revision` (0 for a new series) and `expected_asset_source` from the report, all explicit workpaper fields |
| POST `/{asset_id}/tax-evidence/{year}/{jurisdiction}/withdraw` | Append withdrawal with `expected_revision`, `expected_asset_source`, and `reason` |
| GET `/{asset_id}/tax-evidence/{year}/{jurisdiction}/history?offset=0&limit=100` | Newest-first revision history; bounded page size 1–200 |
| POST `/{asset_id}/components` | Link existing `component_asset_id` and reviewed `note` |
| POST `/{asset_id}/components/{link_id}/retire` | Retire link with `reason`; identical retirement retry returns the existing result |

Conflicting or stale writes return 409; invalid inputs 422; closed-period refusal uses the existing 403/override behavior. Tax saves with an already-consumed revision are refused rather than creating another version. The source token is a review-version guard, not a signature or access token.

## Actual verification and open gates

- 33 new route-level SQLite tests passed; six existing fixed asset register regression tests passed in the same limited harness. One initial red test reproduced the missing route. Synthetic posted acquisition, depreciation and disposal demonstrated separate book and tax values.
- Eleven isolated Chromium checks passed using the production register/modal/API/JS/CSS with real migrated DB routes via TestClient. No page errors. Keyboard Escape/focus return, read-only controls, correction, withdrawal, export, component history and nonposting behavior were exercised. This is not a full authenticated browser session.
- Six migration checks passed, including all 121 preexisting table contents, ORM column match, empty downgrade/re-upgrade and populated downgrade refusal. SQLite integrity checks passed.
- Full app startup and auth tests remain unrun in this environment: `slowapi` is unavailable. PostgreSQL concurrency, encrypted company files, production Windows packaging, and Taxora round trip remain open. The code stores manually reviewed tax amounts; no tax rates, elections, recovery periods, MACRS, bonus depreciation, Section 179 or state conformity rules are calculated. The existing book depreciation engine has not been changed; a separate explicit book-nondepreciable flag and automated capital-improvement/disposal accounting remain outstanding. Book-source tokens compare register facts, not the complete GL journal or document attachments. Single-level links and calendar-year evidence only. No code has been written to the live P: project or pushed upstream.

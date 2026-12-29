# Aera-Taxora integration v1

Status: Aera implements the v1 Taxora contract. `src/aera/taxora_export.py` builds the export
package, `src/aera/taxora_import.py` validates and imports the sealed return package, and the
JSON schemas below define the wire formats. Synthetic round-trip tests cover export, return,
approval, idempotent retry, changed-content refusal and tax-only overlays. The external Taxora
application is not present in this repository, so interoperability with a real Taxora build is
**not verified**. Both products must adopt the same schema version and pass M20 shared-fixture
acceptance before interoperability is claimed.

The schemas are `schemas/taxora-transfer-v1.schema.json` (export package),
`schemas/taxora-adjustment-v1.schema.json` (one financial-book or tax-only proposal) and
`schemas/taxora-return-v1.schema.json` (sealed return package carrying both kinds). The
repository validator `src/aera/taxora_schema.py` is deliberately fail-closed: unsupported schema
keywords and invalid formats are errors, and semantic checks run in addition to JSON Schema.

## Changes from the 2026-12-01 draft

The earlier draft (`aera-taxora/1.0-draft`) is superseded. It is not accepted by the v1
importer or validator; regenerate the export with the current version. Breaking changes:

- Schema versions moved from `aera-taxora/1.0-draft` to `aera-taxora/1.0` and the schema `$id`
  values from `urn:aera:taxora:transfer:1-draft` / `urn:aera:taxora:adjustment:1-draft` to
  `urn:aera:taxora:transfer:1` / `urn:aera:taxora:adjustment:1`.
- The export envelope replaces `package_id` with `export_id` and removes `taxora_client_id`;
  `company_id` remains the permanent company identity. The sealed return package carries
  `package_id`.
- `currency` is fixed to `USD` for v1, and `accounting_basis` accepts only `cash` or `accrual`.
  The draft's `tax` basis is removed; tax-only data uses a `tax_only` overlay proposal.
- Sections changed from per-section record envelopes with `available` / `not_applicable` /
  `unavailable` status to top-level typed lists plus compact `{status, count, reason?}` summaries
  with only `available` or `unavailable` (an unavailable section requires a reason). `assets`
  replaces the draft `fixed_assets` section, and `trips` and `depreciation_schedule` are new.
- The export now requires `id_version` (`aera-id/1`), `export_id`, `source_revision`,
  top-level `trial_balance`, `adjusted_trial_balance`, `accounts`, `tax_mappings`,
  `transactions`, `assets`, `vehicles`, `trips`, `mileage`, `actual_vehicle_expenses`,
  `payroll`, `ownership`, `supporting_records`, `profit_and_loss`, `balance_sheet`, seeded
  `sections`, source counts/hashes and `export_sha256`. The `source` block adds
  `source_revision`, `transaction_count`, `split_count`, `records_sha256` and `id_version`.
- The draft adjustment schema was rewritten from section/record shapes to a single
  `adjustment_proposal`: `scope` is `financial_book` (requires a balanced `journal`) or
  `tax_only` (requires an `overlay` and carries no journal). The sealed return package schema
  `schemas/taxora-return-v1.schema.json` is new.

## Envelope and trust

Each export identifies its version, permanent company ID, export ID, tax year, currency,
accounting basis, period, committed company generation, native book hash, app/engine versions,
source revision and generation time. IDs and exact decimal strings retain precision. Native
transaction/account/split GUIDs are preserved, not regenerated during export.

A section summary marks data `available` (possibly a legitimately empty list, with an exact
count) or `unavailable` with a reason. Missing asset/payroll/ownership records never become
invented zero amounts. Unsupplied lists remain `[]` for older readers while their summary is
`unavailable`. The typed record shapes are the implemented v1 shapes; they are a structural and
semantic boundary, and accounting precision, identity linkage, cross-record checks and
source/basis consistency are also enforced by code and synthetic fixtures.

## Required sections

| Section | Contract |
|---|---|
| Trial balance / adjusted trial balance | Account IDs/names, signed debit-positive exact balances, period/basis and contributing split IDs; tie to the same committed source snapshot. |
| Accounts and tax mappings | Native IDs/types/paths and versioned approved tax mappings; retain unmapped accounts visibly. |
| Transactions | Native transaction/split IDs, accounting dates, currencies, exact values/quantities, dimensions, source references and correction links. |
| Fixed assets and depreciation | Acquisition and placed-in-service dates, depreciable/nondepreciable flag and reason, cost/improvements, business use, dispositions, book basis/depreciation and separate tax attributes. |
| Vehicles, trips and mileage | Stable vehicle/trip IDs, odometers, date, distance/unit, business/personal/commuting/other purposes and business-purpose evidence. |
| Actual vehicle expenses | Exact expenses and source evidence separately from mileage; prevent a source expense from silently supporting duplicate deductions. |
| Payroll and ownership | Effective-dated payroll/wage/tax/liability records and owner/member/shareholder information with source IDs; unavailable data remains explicit. |
| Supporting records | Content hashes, native-object links, evidence type and authorized transfer locations; no credentials or connection secrets. |

## Returning adjustments

Taxora returns a sealed package containing proposals identified by company, source package/hash,
proposal ID, tax year and scope. Aera verifies the company, export source, checksum, freshness,
source generation and changed proposal content, and records local explicit approval before
building an ordinary posting command. Financial-book adjustments go through the common posting
boundary with the same deterministic validator, period locks, expected-generation checks and
idempotency rules.

A `tax_only` proposal is stored as a separate overlay in the company file's `taxora_overlays`
records group. It never enters the ledger and cannot mutate financial accounting merely because
Taxora marked it approved. Overlays are included in company-file backup, encryption and reopen.
Converting a tax-only item into a book adjustment requires a separately reviewed `financial_book`
proposal and local approval. A remote approval field never grants Aera authority by itself.

An identical retry returns the prior accepted result without a second posting or overlay.
Reusing a `command_id` or proposal ID with changed content fails before any posting or overlay
write. All adjustments preserve original source/proposal IDs, approval actor/time/reason and
resulting native transaction/split IDs.

## Acceptance before enabling exchange

Validate schema version, required sections, precision, identity uniqueness, account references,
source hashes, dates and period/basis consistency. Reconcile totals and preserve provenance
through export/import. Test stale-source rejection, mixed-company input, missing mappings,
duplicate retry, changed-content collision, closed periods, refused approval, tax-only
segregation, backup/encryption reopen and round-trip attachments. Neither package construction
nor this schema alone proves correct financial/tax treatment.

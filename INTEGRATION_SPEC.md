# Aera-Taxora integration v1
Status: deferred post-v1 draft contract, not an implemented Taxora round trip. Aera's first release does not depend on Taxora. Both products must adopt the same schema version and pass M20 acceptance before interoperability is claimed.

The export envelope schema is schemas/taxora-transfer-v1.schema.json. The return-proposal schema is schemas/taxora-adjustment-v1.schema.json. Existing consumer behavior must not be changed implicitly; this draft preserves the original integration requirements and makes source identity/missing-data/approval semantics explicit.

## Envelope and trust
Each package identifies its version, permanent package/company/client IDs, tax year, currency, accounting basis, period, committed company generation, native book hash, app/engine versions and generation time. IDs and exact decimal strings retain precision. Native transaction/account/split GUIDs are preserved, not regenerated during export.

A section distinguishes available data (possibly a legitimately empty list), not applicable, and unavailable data with a reason. Missing asset/payroll/ownership records must never become invented zero amounts. The draft schemas are a structural boundary, not an enabled exchange. Trial balance, fixed-asset, mileage and returned journal records have typed draft shapes. Other section record shapes remain provisional and must be finalized with Taxora. A JSON Schema implementation must enable format validation; accounting precision, numeric ranges, identity linkage, cross-record validation and source/basis consistency still require code and shared fixtures before release.

## Required sections
| Section | Contract |
|---|---|
| Adjusted trial balance | Account IDs/names, signed debit-positive exact balances, period/basis and contributing split IDs; tie to the same committed source snapshot. |
| Accounts and tax mappings | Native IDs/types/paths and versioned approved tax mappings; retain unmapped accounts visibly. |
| Transactions | Native transaction/split IDs, accounting dates, currencies, exact values/quantities, dimensions, source references and correction links. |
| Fixed assets | Acquisition and placed-in-service dates, depreciable/nondepreciable flag and reason, cost/improvements, business use, dispositions, book basis/depreciation and separate tax attributes. |
| Vehicles and mileage | Stable vehicle/trip IDs, odometers, date, distance/unit, business/personal/commuting/other purposes and business-purpose evidence. |
| Actual vehicle expenses | Exact expenses and source evidence separately from mileage; prevent a source expense from silently supporting duplicate deductions. |
| Payroll and ownership | Effective-dated payroll/wage/tax/liability records and owner/member/shareholder information with source IDs; unavailable data remains explicit. |
| Supporting records | Content hashes, native-object links, evidence type and authorized transfer locations; no credentials or connection secrets. |

## Returning adjustments
Taxora sends proposals identified by company, source package/hash, proposal ID, tax year and scope. Aera verifies the company and export source, detects stale books and changed proposal content, and records local explicit approval before building an ordinary posting command. The same deterministic validator, period locks, expected-generation checks and idempotency apply.

A tax_only proposal is stored as a separate tax overlay. It cannot mutate financial accounting merely because Taxora marked it approved. Converting a tax-only item into a book adjustment requires a separately reviewed financial_book proposal and local approval. A remote approval field never grants Aera authority by itself.

An identical retry returns the prior accepted result. Reusing an ID with changed content fails. All adjustments preserve original source/proposal IDs, approval actor/time/reason and resulting native transaction/split IDs.

## Acceptance before enabling exchange
Validate schema version, required sections, precision, identity uniqueness, account references, source hashes, dates and period/basis consistency. Reconcile totals and preserve provenance through export/import. Test stale-source rejection, mixed-company input, missing mappings, duplicate retry, changed-content collision, closed periods, refused approval, tax-only segregation and round-trip attachments. Neither package construction nor this schema alone proves correct financial/tax treatment.

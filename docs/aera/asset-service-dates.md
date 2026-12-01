# Fixed asset purchase and service dates

In **Fixed Assets → Register Asset**, enter the date you bought the asset in **Purchase Date**. If you first placed it in service later, enter that date in **Placed in Service**. Leaving the field blank uses the purchase date. The register displays both dates.

### Depreciation and acquisition entries

The existing straight-line and declining-balance methods use full elapsed months. The first month accrues on the one-month anniversary of the service date. After a posted run, the next run counts months from that run's date. Acquiring an asset and placing it in service are separate events. An acquisition paid from a bank or card posts on its purchase date. Capitalization from an existing bill or expense keeps that document's journal date.

For example, equipment purchased January 15 for $12,000 and placed in service April 20 has no charge through May 19. With a $2,400 salvage value and a five-year straight-line life, a run on May 20 posts $160 to depreciation expense and accumulated depreciation. Running May 20 again leaves those balances unchanged.

An **opening balance** can precede the service date if depreciation already taken is zero. In that case the books start depreciating the asset from the service date. If the books begin later, they use the opening cutoff. Opening depreciation entered by the user is retained in the accumulated amount.

### API, CSV, and corrections

The register API accepts `placed_in_service_date` as an ISO date on create and update. The CSV importer accepts the same optional column. Missing or blank CSV values use `purchase_date`. Service before purchase is rejected. A bad CSV date is reported against its row.

Before a purchase is posted or depreciation recorded, a purchase-date-only API correction moves both dates together when they were equal. If the dates differed, the service date stays as entered. An explicit update may set both dates at once. The API locks both dates once the asset has a posted acquisition entry, opening cutoff or depreciation history. Disposed assets remain read-only. An unchanged date can accompany an allowed descriptive edit on a registered asset.

### Company files

Alembic revision `a81b2f39d6c4` follows `c1128e5a7d0f`. Existing registered and disposed assets receive their purchase date as the service date. The migration preserves the acquisition date, accumulated depreciation, previous run date, disposal fields, journal headers and journal lines. A downgrade removes the separate service date. Keep a backup from the feature-enabled version if you need those dates after a downgrade.

This change uses the existing book ledger, whole-month conventions and asset-type mappings. Separate tax schedules, nondepreciable classifications and mileage tracking remain outside this change.

SlowBooks Pro 2026 was originally created by Trent Von Holten. See the repository LICENSE for governing terms.

# Tax basis overlay design (M10.05)

## Goal
Keep tax-only adjustments separate from Aera's financial journal while producing a reproducible tax-basis report tied to the exact source book.

## Approaches
- Post tax-only adjustments into the financial ledger: rejected because it changes book-basis reports and violates the existing Taxora boundary.
- Keep an in-memory approval overlay: rejected because it cannot survive restart or provide reliable audit history.
- Store a company-scoped, integrity-checked durable overlay with explicit accountant approval, immutable history, and source generation/hash checks: selected because it preserves the ledger and supports reproducible tax reports.

## Behavior
A validated `tax_only` proposal can be reviewed and approved into a separate durable TaxOverlayBook. Approval requires the authorized company, actor, and a proposal whose source generation and book hash match the current company snapshot. Repeating the identical approval is idempotent; reusing its proposal ID with changed content fails. Every accepted overlay adds the proposal's dated, balanced splits only to a tax-basis report. Accrual and cash reports ignore overlays. A report fails closed if any overlay is for another company, is not approved, or is stale against the requested source snapshot.

## Verification
Use independent exact-decimal expected values to compare book-basis and tax-basis trial balance/income totals. Reopen the overlay store and reproduce identical output; verify approval history, idempotency, stale-book rejection, company isolation, and unchanged native journal generation/payload.

# Agent 2 — banking, receivables, payroll and tax

Planning basis: 8–12 weeks total, with parallel capacity and stable core APIs.
Week bands are estimates, not delivery claims. GnuCash native posting is
unaccepted; all 109 product checks remain open.

## P0 — essential cash and filing correctness

1. **Bank imports, feeds, review and reconciliation** — **Weeks 2–5; Open.**
   Depends on Agent 1's posting/service boundary. Consent, schedules and some
   review state are partial or in-memory. Acceptance: supported CSV/OFX/QFX/
   QBO/IIF and feed rows retain source hashes, detect duplicates, reconcile
   statement balances, and create idempotent approved native postings with
   durable audit receipts; consent revocation and restart are safe.
2. **Sales-tax filing and location report** — **Weeks 3–6; Open.** Depends on
   sale taxability, assigned locations, jurisdiction rules and native posting.
   Acceptance: selected-period report by location/jurisdiction shows total
   sales, taxable sales and estimated tax; includes travel/mobile sales, drills
   to source transactions, flags missing locations and unsupported rules, and
   reconciles returns/payments to liability without inventing rates.
3. **Payroll calculations and statutory workflow** — **Weeks 4–8; Open.**
   Depends on employee/time records, sourced effective-dated rules and native
   posting. Acceptance: balanced reversible payroll entries; check/payment,
   W-2/W-3/W-4/W-9, 1099/1096, 940/941/944 and state withholding/unemployment
   workflows have jurisdiction/version fixtures, correction handling and
   explicit unsupported coverage.

## P1 — customer and vendor operations

1. **AR/AP lifecycle** — **Weeks 3–6; Open.** Depends on counterparties and
   native posting. Acceptance: invoices, bills, credits, refunds, deposits,
   partial/multiple payments, fees, aging and collections reconcile to control
   accounts with provenance and idempotent reversals.
2. **Processor-independent invoice payment links** — **Weeks 5–8; Open.**
   Depends on P1.1 and provider-event security. Acceptance: token-scoped Stripe,
   PayPal and Square links record signed, idempotent receipts/fees to the right
   invoice and ledger with settlement evidence, without Intuit Payments.

## P2 — industry and operational expansion

1. **Contractor and payroll-adjacent workflows** — **Weeks 8–10; Open.**
   Depends on AR/AP, jobs and payroll. Acceptance: worker/vendor
   classification, W-9/1099 eligibility, time, job-cost and reports reconcile.
2. **Broader jurisdictions and e-file/e-pay connectors** — **Weeks 9–12; Open.**
   Depends on sourced rules and P0 reports. Acceptance: only supported
   jurisdiction/version combinations are enabled; opt-in filing retains
   approval, request/response and receipt; no unsupported nationwide claim.

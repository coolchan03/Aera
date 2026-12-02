# Guided loan payment allocation

## Goal and scope

Extend SlowBooks' existing imported-bank-withdrawal workflow with an explicit,
reviewed allocation to loan principal, interest, fees and escrow. The existing
journal, bank statement link, editing, voiding, audit and reports remain the
accounting authority. This is a lender-statement allocator, not a loan servicing
or interest estimation engine.

Base: `dd41abce4db679776d6b186788db10fe0f6f717b`, layered on SlowBooks v2.32.0
`9b7ae33a87ba53f60f84426cc2724f3b99b56637`. Work is isolated in cloud; native P:
writes remain paused because of the previously recorded filesystem errors.

## Binding constraints

- No second ledger, database replacement, new dependency, schema migration,
  inferred interest rate, artificial balancing account, or automatic posting.
- Principal must use an active, non-bank, non-control liability account; escrow
  an active, non-bank, non-control asset account; interest and fees active
  non-bank expense accounts. Accounts are selected explicitly.
- Use finite, nonnegative Decimal amounts within Numeric(15,2), rejecting
  sub-cent inputs. Optional components default to zero. Principal is exactly
  the bank payment less interest, fees and escrow. Zero principal is permitted
  for an interest-only payment; negative principal is refused.
- Validate the expected statement date, positive payment amount and ledger
  account against the imported line. Only unmatched withdrawals from active
  bank asset accounts can use this action.
- Preview is read-only. Record explicitly posts through `bank_matching.add` and
  `post_bank_entry`, retains `source_type=bank_entry` and statement source ID,
  and finishes the existing idempotency reservation before the same commit.
- Keep period locks, permissions, dimensions, source text, attachments, edit
  and void behavior. Failed validation/posting must leave no financial changes.
- Statement mutation routes and bulk consumers must use the same existing
  `with_for_update` mechanism; candidate/preview reads remain nonlocking.
- UI extends the existing banking page and modal. Use UI UX Pro Max guidance,
  semantic theme tokens, visible labels, keyboard focus, persistent errors,
  loading feedback, review-before-record, safe retry and stale-dialog guards.
- Preserve upstream notices and licenses; no external accounting code copied.

## API contract

`GET /api/banking/loan-payment-accounts` returns `principal_accounts`,
`expense_accounts`, `escrow_accounts`; each list contains `{id, name,
account_number}`. The same server eligibility policy validates posting.

`POST /api/banking/transactions/{id}/loan-payment/preview` and
`POST /api/banking/transactions/{id}/loan-payment` share this body:

```json
{
  "account_id": 1,
  "statement_date": "2026-09-15",
  "payment_amount": "600.00",
  "principal_account_id": 9,
  "interest_account_id": 10,
  "interest_amount": "60.00",
  "fee_account_id": null,
  "fee_amount": "0.00",
  "escrow_account_id": 11,
  "escrow_amount": "40.00"
}
```

The existing review fields `class_id`, `job_id`, `customer_id`, `vendor_id`,
`payee`, `memo` are optional and retained from saved picks when omitted.
An account is required for every positive optional component. Any supplied
account is validated even if its amount is zero. Extra fields are rejected.

Preview returns `statement_id`, `account_id`, `account_name`, `statement_date`,
`payment_amount`, `principal_amount`, `interest_amount`, `fee_amount`,
`escrow_amount`, and `allocations`. An allocation is `{component, label,
account_id, account_name, amount}`; only positive amounts appear. All money is
fixed-point text. Record returns the existing `BankTransactionResponse` and
supports `Idempotency-Key` with the established replay contract. Payload
identity includes the statement ID.

## Tasks and ownership

1. Root: add failing API/integration tests, schema and service using existing
   Decimal/account/dimension utilities, then routes and statement locks.
   Files: `app/schemas/loan_payments.py`, `app/services/loan_payments.py`,
   `app/routes/banking.py`, `app/services/bank_matching.py`,
   `tests/test_loan_payment_review.py`, concurrency tests as needed.
2. UI implementer: banking review action/modal and targeted executable JS
   regressions. Files: `app/static/js/banking.js`,
   `tests/js/loan_payment_review.test.cjs` only. Root owns every other file.
3. Root: run focused bank/loan regression suites, independent accounting
   expectations and retry/race cases; verify edited UI behavior. Review the
   complete change independently, resolve material findings, update PROGRESS,
   commit, rehearse patch application and package with actual test evidence.

## Acceptance and review focus

- Independently expected payment: DR loan 500, DR interest 60, DR escrow 40,
  CR bank 600. A second case includes fees. Expense is interest plus fees on
  both report bases; principal and escrow stay on the balance sheet.
- Reject wrong/inactive/control accounts, invalid money, excessive components,
  stale source identity, nonwithdrawals, excluded/posted lines and closed dates.
- Preserve original bank metadata and selected dimensions. Same-key retry
  returns the original result; changed body/key or a competing bank action
  never creates a second posting. Late failure rolls back all posting effects.
- Existing register edit and void paths can reopen/reverse the resulting
  ordinary split payment; no new edit engine is needed.
- UI tests cover the actual module: request shape, labels, negative-line-only
  action, explicit preview then record, changed-input invalidation, same-key
  retry, double-submit guard, stale async results and persistent failures.

## Decisions

- The legacy loan patch was not located in the bounded P: inspection. Its
  absence and license compatibility are not assumed. This cycle reuses the
  functioning public SlowBooks split implementation and independent synthetic
  accounting values; no private archive or GPL source is incorporated.
- Interest comes from the lender statement. Rate schedules, compound interest,
  amortization, saved loan terms, lender balance reconciliation and current /
  long-term reclassification remain future requirements.
- Existing generic register editing remains the correction interface. A
  dedicated loan editing form is outside this bounded cycle.

## Execution result

All implementation tasks above are complete in the isolated candidate. The final
gate passed 555 Python tests (one PostgreSQL-dependent skip), 55 JavaScript tests
and 12 live HTTP/SQLite checks. Three independent review findings were fixed and
re-reviewed: company identity on internal password retries, explicit visible
review-pick clearing after failed saves, and consistent bulk row-lock order.
`PROGRESS.md` and `loan-payment-review.md` record exact scope and limitations.

The branch and worktree are preserved for later application; no upstream push
or native integration was performed. Browser rendering could not run because
the installed Chromium launcher lacks its binary. Windows, PostgreSQL and the
complete product gate remain open. No full-application or local-installation
completion is implied by finishing these implementation tasks.

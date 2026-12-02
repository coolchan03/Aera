# Guided loan payment review

This enhancement extends the imported bank withdrawal workflow in SlowBooks
v2.32.0 (`9b7ae33a87ba53f60f84426cc2724f3b99b56637`) after Aera candidate
`dd41abce4db679776d6b186788db10fe0f6f717b`. It is a lender-statement allocator;
interest is supplied by the operator, not estimated from an assumed loan rate.

## Using the feature

Open a bank register and select **Loan payment…** beside an unmatched withdrawal
in **To review**. Select the principal liability account. Enter the interest,
servicing fees and escrow shown by the lender and choose the corresponding
expense or asset accounts. Unused amounts can remain blank. The original bank
amount, date and account cannot be changed in this dialog.

**Preview allocation** asks the server to validate the source and accounts and
calculate the remaining principal. It creates no journal or request-key row.
**Record payment** explicitly approves that preview. Editing a component
invalidates it; a new preview is required. Errors retain the entered values.
An unchanged retry in the same dialog carries the same request key.

For example, a $600 payment with $60 interest, $10 servicing fee and $40 escrow
produces precisely these existing-ledger lines:

| Account | Debit | Credit |
| --- | ---: | ---: |
| Loan liability | 490.00 | 0.00 |
| Interest expense | 60.00 | 0.00 |
| Servicing fee expense | 10.00 | 0.00 |
| Escrow asset | 40.00 | 0.00 |
| Bank | 0.00 | 600.00 |

On the synthetic company's $10,000 original loan and bank balances, this leaves
bank $9,400, loan liability $9,510 and escrow $40. Expense is $70 on either
report basis for this direct cash payment. The no-fee example is principal
$500, interest $60, escrow $40. These independent expected amounts are permanent
API and live-workflow assertions. They do not establish every other cash-basis
behavior of the application.

The existing register **Edit** action reopens the resulting split entry and the
existing **Void** path reverses it. No second bank payment is created for an
ordinary allocation correction. The dedicated form covers imported withdrawals;
manually entered payments can already use the register's split editor.

## Accounting and integrity boundaries

- Principal uses an active non-bank, non-control liability account. Interest and
  servicing fees use active non-bank expense accounts. Escrow uses an active
  non-bank, non-control asset account. The server enforces these rules even if a
  request bypasses the UI or an account changes after preview.
- Money is a finite nonnegative decimal string (up to two decimal places), or a whole integer, within the existing Numeric(15,2)
  limit. Sub-cent values are rejected. Principal is the exact cent remainder;
  zero principal is permitted and negative principal is refused. Zero components
  produce no journal lines. Supplied accounts are checked even for zero amounts.
- The expected source date, amount and ledger account are checked again at
  record time. Deposits, card charges, inactive bank feeds/accounts and lines
  no longer awaiting review are refused.
- The single authoritative journal is still built by `bank_matching.add` →
  `post_bank_entry` → `create_journal_entry`. Its source stays `bank_entry` with
  the imported statement ID. Original bank text and import identity remain.
- Existing audit hooks, period locks, closing-date overrides, role permissions,
  company access rules, attachments, reconciliation marks and correction paths
  remain in use. The new action creates no special balance table or migration.
- Journal, statement link and retry response commit atomically. The existing
  seven-day request-key retention applies. A changed payload using the same key
  is refused. Request identity includes whether review fields were omitted
  (inherit) or explicitly cleared. After retention expires, the posted statement
  check still refuses another claim of that line.
- All single-line banking mutation routes now lock and refresh the statement
  before checking it. Bulk Add, Auto-match and Exclude acquire statement locks in
  the same date/ID order. Existing SQLite `BEGIN IMMEDIATE` and PostgreSQL
  `FOR UPDATE` mechanisms are reused.
- The API wrapper pins the company for all attempts of a request. A company
  switch while a closing-password prompt is open aborts the retry before sending
  the password or payment to the newly selected company.
- The loan form sends explicit values, including nulls, for visible review
  controls. Failed background saves cannot resurrect a visibly cleared class or
  memo. Controls absent from the row continue to inherit their saved dimensions.

## Developer entry points

| Concern | File / interface |
| --- | --- |
| Input schema and precision bounds | `app/schemas/loan_payments.py`, `LoanPaymentAllocation` |
| Eligible accounts and split preparation | `app/services/loan_payments.py`, `eligible`, `account_choices`, `prepare` |
| Read eligible account lists | `GET /api/banking/loan-payment-accounts` |
| Read-only allocation preview | `POST /api/banking/transactions/{id}/loan-payment/preview` |
| Explicit recording and request replay | `POST /api/banking/transactions/{id}/loan-payment` |
| Shared statement locking | `app/routes/banking.py`, `_statement_line`; `app/services/bank_matching.py`, `add_all` |
| Review form and state guards | `app/static/js/banking.js`, `showLoanPayment`, `previewLoanPayment`, `recordLoanPayment` |
| Company-safe transport retry | `app/static/js/api.js`, `API.request` |
| Financial/API regressions | `tests/test_loan_payment_review.py` |
| Real SQLite competing sessions | `tests/test_loan_payment_concurrency.py` |
| Executable UI/transport regressions | `tests/js/loan_payment_review.test.cjs`, `tests/js/api_company_retry.test.cjs` |
| Isolated live workflow | `scripts/verify_loan_payment_browser.py` |

The implementation plan contains the exact JSON request and response contract.
The two POST bodies are identical; recording supports `Idempotency-Key` and
returns the existing `BankTransactionResponse`.

## Reproducing focused verification

From the prepared candidate and its existing Python environment:

```sh
python -m pytest tests/test_loan_payment_review.py tests/test_loan_payment_concurrency.py -q
node --test tests/js/loan_payment_review.test.cjs tests/js/api_company_retry.test.cjs
```

The live script uses a separate Python with httpx/cryptography and, for browser
mode, Playwright. Its `--app-python` must name the application's environment.
Every run requires a new `--evidence` directory. On Windows, put that directory,
the application environment, and any browser installation on an authorized,
healthy P: workspace. Example for the current cloud environment:

```sh
python scripts/verify_loan_payment_browser.py --api-only --app-python /path/to/aera/venv/bin/python --evidence /path/to/new/verification-directory
```

Omit `--api-only` and supply `--browser-executable` for the prepared Chromium
workflow. Browser evidence explicitly distinguishes attempted startup from
completed browser validation. The current environment has a Chromium launcher
but lacks its binary; the UI's real-browser layout and focus checks have not
passed. The live HTTP/SQLite workflow has passed. PostgreSQL concurrency and
native Windows packaging remain separate unverified gates.

## Remaining loan requirements

Saved loan definitions, rates, simple/compound interest calculations, variable
rate history, amortization schedules, automatic scheduled allocation, lender
balance reconciliation, beginning balance entry and current/long-term
reclassification remain open. This form does not capitalize origination costs,
calculate tax deductions, or claim to identify a duplicate independently
entered payment with a different statement identity. Match an already recorded
payment through the existing matching workflow.

No private legacy loan code was located with adequate provenance in the bounded
read-only inspection. No unavailable patch was represented as transferred. No
GPL/AGPL accounting source or extra accounting dependency was incorporated.
SlowBooks' license and notices are retained. UI UX Pro Max was used as the
existing MIT development tool, not added as a runtime dependency.

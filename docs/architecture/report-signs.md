# Report sign convention

Status: verified against a real GnuCash book (native, Linux, GnuCash 5.17 build) and mirrored by a controlled-engine test.

## Convention

- Split amounts (`reports.Split.amount`) are debit-positive and credit-negative. This matches the native GnuCash `value` and `amount` fields.
- Native GnuCash stores each account's balance in its own normal direction, not in a fixed debit-positive sign. Income is credit-normal, so a posted receipt leaves the income account with a negative balance. Expenses are debit-normal, so they are positive.
- The P&L presents income as a positive figure: `income = -sum(split amounts)` per income account (`reports.profit_and_loss`).
- The P&L presents expenses as a positive figure: `expense = sum(split amounts)` per expense account.
- Net income = total income - total expenses.
- A reversal of income (a debit to an income account) lowers the positive income figure.

Worked example (synthetic):

| Entry | Split | Amount (debit +) | Report figure |
|---|---|---|---|
| Receipt 125.25 | cash | +125.25 | (balance sheet) |
| | income | -125.25 | income 125.25 |
| Expense 40.00 | expense | +40.00 | expense 40.00 |
| | cash | -40.00 | (balance sheet) |
| Net income | | | 85.25 |

## Evidence

- Native (real GnuCash book): `tests/test_native_pl_signs.py`. It posts the receipt and expense through `CompanyService.post`, reads the native balances (income `-125.25`, expense `40.00`), builds report splits from the saved native transactions, and checks the report shows income 125.25, expense 40.00 and net 85.25. Run with `scripts/run-native-gate.sh .runtime/gnucash-build`.
- Controlled engine: `tests/test_report_signs.py`. The same numbers with synthetic splits, a reversal case, and split-ID drill-down. It does not use the native runtime.

## Limits

- Only INCOME and EXPENSE accounts appear in the P&L. Balance-sheet accounts are excluded.
- The check covers ordinary same-currency USD journals. Multicurrency and lots are out of scope (rejected by the validator).
- The sign mapping was checked on one GnuCash build (Linux). Windows is not verified.

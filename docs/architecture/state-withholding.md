# State income-tax withholding (2026)

Recorded 2026-12-20. Source: `src/aera/state_withholding.py`, tests
`tests/test_state_withholding.py`.

## What is built

`payroll_v1.py` now withholds state income tax for states whose 2026 employer withholding
formula was read from an official state source. Each rule records the source URL and read
date. A state that is not in the table still refuses the pay run; its withholding is never
assumed to be zero. The nine confirmed no-wage-tax states (AK, FL, NV, NH, SD, TN, TX, WA,
WY) still withhold zero.

| State | 2026 rule | Source read 2026-12-20 |
| --- | --- | --- |
| CO | 4.40% x (annual wages - filing-status annual deduction) / pay periods; deduction $5,500 ($11,000 married filing jointly or qualifying surviving spouse) | Colorado DR 1098 2026 Withholding Worksheet for Employers |
| ID | 5.3% x (annual wages - filing-status standard deduction) / pay periods, rounded to the nearest whole dollar; deduction $16,100 single or head of household, $32,200 married | Idaho State Tax Commission computing withholding page |
| IL | 4.95% x (wages - ((IL-W-4 line 1 allowances x $2,925 + line 2 allowances x $1,000) / pay periods)) | IDOR IL-700-T (R-12/25) and the 2026 IL-700-T page |
| KY | 3.5% x (annual wages - $3,360 standard deduction) / pay periods | Kentucky 2026 Withholding Tax Formula (42A003, 10-2025) |
| LA | 3.09% x (annual wages - standard deduction) / pay periods; standard deduction $12,875 single or married filing separately, $25,750 married joint, qualifying surviving spouse or head of household | Louisiana R-1210 (1/26) Withholding Tax Formula Method |
| MI | 4.25% x (wages - ($5,900 x exemption count / pay periods)) | 2026 Michigan Income Tax Withholding Guide (Form 446, Rev. 02-26) |
| MS | Annual wages minus filing-status deduction and exemption; 0% on the first $10,000 of taxable income, 4.0% on the excess, divided by pay periods | Mississippi 2026 withholding tables and employer instructions (revised 2026-01-13) |
| NC | 4.09% x (annual wages - withholding standard deduction - $2,500 per allowance) / pay periods, rounded to the nearest whole dollar | NCDOR NC-30 page (the page now serves the 2027 edition) and the 2026 NC-30 / NCDOR 2025 Personal Taxes Bulletin |
| PA | 3.07% of compensation, no allowance | Pennsylvania Department of Revenue Employer Withholding page |

Mississippi filing-status amounts (standard deduction + exemption): single $2,300 + $6,000;
head of household $3,400 + $9,500; married $4,600 + $12,000. North Carolina withholding
standard deduction: $12,750 single or married; $19,125 head of household. Colorado uses
$5,500 otherwise and $11,000 married filing jointly or qualifying surviving spouse; Idaho
uses $16,100 single or head of household and $32,200 married; Louisiana uses $12,875 single
or married filing separately and $25,750 for the other statuses. Michigan uses the allowance
count as the number of $5,900 personal and dependency exemptions.

## Inputs and rounding

- State withholding uses the same wage base as federal income tax (gross pay minus pre-tax
  deductions). The caller supplies the state allowance count (`state_allowances`, and for
  Illinois `state_line2_allowances`); both default to 0. A state whose stated formula has no
  allowance refuses a non-zero count instead of ignoring it.
- Amounts are rounded half-up to cents, except North Carolina and Idaho, which the states
  tell employers to round to the nearest whole dollar per pay period. The Colorado, Louisiana
  and Michigan sources do not state a separate rounding rule; Aera rounds those half-up to
  cents and records that limit in each rule note. Colorado DR 0004 additional amounts,
  Louisiana R-1300 deductions/credits and Michigan extra withholding are not modeled.
- `employee_result` subtracts the state tax in net pay, and the approved pay-run journal
  includes it in the existing withholding payable line. No new account role is needed.

## Not built

- The other wage-tax states (for example CA, NY, NJ, GA, MA, UT, IN, AZ, OK) still
  refuse the pay run. A sourced rule is needed for each before it can run.
- State unemployment tax (SUTA), PFML/SDI and workers' compensation are still not applied to
  pay runs. The separate 2026 estimator (`state_payroll_taxes.py`) remains estimate-only.
- Local city/county withholding, reciprocal-state certificates, nonresident rules, and
  year-end state reconciliation are not built.

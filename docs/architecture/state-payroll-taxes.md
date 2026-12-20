# State payroll taxes: SUTA, state W-4 forms, PFML/SDI and workers' compensation

Built 2026-12-20. Source: `src/aera/state_payroll_taxes.py` and the new section on the State tax
payments page (`src/aera/ui/state_tax_page.py`).

## What the reference table holds

51 rows (50 states and the District of Columbia), each with official source URLs and the checked
date 2026-12-20:

- **SUTA taxable wage base for 2026** and the published **new-employer SUTA rate**. Where the
  state publishes a separate construction new-employer rate it is kept. Where the state has no
  single new-employer percentage (industry-rated, payroll-size, or a mid-year change), the rate
  field is empty and the note says what to use instead. The source note is always shown with a
  calculation.
- **State employee withholding certificate**: the form code (for example DE 4, IT-2104, MW507,
  NC-4) and the official page, or "Federal W-4" when the state has no separate form. 38
  jurisdictions have their own form and 13 use the federal W-4 in this table (AK, FL, ND, NH, NM,
  NV, PA, SD, TN, TX, UT, WA, WY).
- **Disability and paid family leave (PFML/SDI)** programs active in 2026: employee and employer
  rates, the annual wage cap, published annual employee maximums (NY DBL and PFL, HI TDI), and
  published small-employer rules (WA, CO, OR, MA, ME, DE). States with no statewide payroll
  program found in the reviewed official sources are marked "none"; states where absence could
  not be confirmed from a primary source are marked "unconfirmed"; Virginia (2028) and Maryland
  (2027) are marked "starts after 2026".
- **Workers' compensation**: agency name, official page, and coverage status (required, required
  with employee-count or industry conditions, or not required for most private employers). No
  premium rate is built in because rates come from the insurer or state fund for each employer
  classification.

The table is a reference for 2026 only. Rates and wage bases change every year. An employer's own
rate notice controls, and the calculator shows a warning with the state note for every result.

## What the calculator does

On the State tax payments page, choose a state, enter an employee id and annual 2026 wages, and
optionally:

- a SUTA rate percent from your rate notice (otherwise the researched new-employer rate is used
  when the state publishes one);
- the construction employer box (uses the researched construction rate when one exists);
- the employer size (standard, small or exempt) for the published small-employer PFML rules;
- a workers' compensation rate in dollars per $100 of payroll from your policy.

The calculation (all Decimal, rounded to cents with ROUND_HALF_UP) is:

- SUTA tax = min(annual wages, 2026 wage base) x rate / 100. For example California at $60,000
  with the researched new-employer rate: $7,000 x 3.4% = $238.00.
- Each leave program:
  - employee tax = min(annual wages, wage cap) x employee rate / 100, then capped by the annual
    employee maximum when one is published;
  - employer tax = min(annual wages, employer wage cap or wage cap) x employer rate / 100, using
    the small or exempt rule when selected.
- Workers' compensation = annual wages x rate per $100 / 100. When no rate is typed it is shown
  as 0.00 and a warning says it is not included.
- Employer total = SUTA tax + employer leave/PFML + workers' compensation.

The estimate is shown in a table with totals and warnings, can be saved to CSV, and is not saved
in the company file and not posted. The full 51-row reference can also be exported to CSV.

## Limits

- Pay runs (`aera.payroll_v1`) still calculate only federal taxes and no state tax. The worksheet
  and pay runs are unchanged; this calculator is separate and does not change saved pay runs.
- State income tax withholding is **not** calculated. Which state W-4 form the employee completes
  is listed, but the state withholding brackets and tables are not built.
- SUTA rates are the published new-employer rates where one exists. Experience-rated employers,
  industry-rated states (WA, UT, LA, MN, MT, NM, MD, VT, WV, WY), Pennsylvania's separate 0.60%
  Additional Contributions tax and similar add-ons need the employer's own rate or notice.
- PFML/SDI rules depend on employer size, employee count and sometimes location (for example
  New York MCTMT or local taxes). The calculator applies the published state rates and the
  selected employer-size rule only.
- Workers' compensation premium uses a typed rate per $100; it does not apply experience
  modifiers, minimum premiums, taxes or fees.
- Not a tax form or filing. Verify with the agency page and your rate notice before paying.

## Tests

`tests/test_state_payroll_taxes.py` (table shape, own-form and federal-W-4 lists, CSV, SUTA,
leave/PFML caps and small-employer rules, workers' compensation, estimate and validation) and the
new cases in `tests/ui/test_state_tax_page.py` (reference display, calculation, CSV export and
refusals). Synthetic wages only; no state agency was contacted by the tests.

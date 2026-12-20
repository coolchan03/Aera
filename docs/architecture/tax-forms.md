# Tax form drafts (W-2, W-3, 1099-NEC, 1099-MISC)

Built 2026-12-19. `src/aera/tax_forms.py` and the Tax forms screen (`src/aera/ui/tax_forms_page.py`).

## What this does

It produces **draft worksheets** as PDF from saved Aera records. Every PDF says: "DRAFT
worksheet, not an official form and not for filing. A self-printed Copy A is not scannable. File
through IRS or SSA e-file (for example SSA Business Services Online or IRS IRIS) or use official
forms." The owner supplied blank IRS forms as reference (W-2 2026, W-3 2027, 1099-NEC Rev.
12-2026, 1099-MISC Rev. 12-2026, W-9 Rev. 3-2024). Those PDFs are not stored in Git. The box
labels here are facts taken from them.

Nothing is saved to the ledger, nothing is filed and no e-file format is produced.

## Form setup (`tax_form_info` records group)

Employer name (required), address, EIN (required, 9 digits stored as `NN-NNNNNNN`), state ID,
contact name, phone and email. Saved in the company file, validated on save and on load. Damaged
saved data raises `TaxFormError` and is not used.

## W-2 draft

Rows come from saved pay-run results for the calendar year, grouped by employee ID. Formulas
(also in the module docstring):

| Box | Value |
|---|---|
| 1 Wages, tips, other compensation | sum(gross) - sum(pretax) |
| 2 Federal income tax withheld | sum(income_tax) |
| 3 Social security wages | min(sum(fica_wages), sourced Social Security wage base for the year) |
| 4 Social security tax withheld | sum(ss_employee) |
| 5 Medicare wages and tips | sum(fica_wages) |
| 6 Medicare tax withheld | sum(medicare_employee + additional_medicare) |
| 15 State | employee's state code if one state all year; `MULTI` if more than one |
| 16 State wages, tips, etc. | Box 1 (stated assumption); blank when Box 15 is `MULTI` |
| 17 State income tax | sum(state_income_tax); blank when Box 15 is `MULTI` |

- Box 3 uses `tax_rules.get_year(year).ss_wage_base` (2026: 184,500.00, sourced). For a year with
  no sourced wage base, Box 3 is not capped and the PDF says so. No wage base is invented.
- Boxes 7, 8, 10, 11, 12a-12d, 13, 14, 14b, 18, 19 and 20 are **not tracked in this version** and
  are shown with that label, never as zero.
- Employee SSN (or other TIN) and address are typed on the screen for the PDF and are **not
  saved** in the company file.

## W-3 draft

Totals from the W-2 rows: number of Forms W-2 and sums of Boxes 1-6, 16 and 17. Employees with
`MULTI` state are left out of the state box totals and a note says so. Control number, kind of
payer, establishment number, other EIN, Boxes 7-14 and local boxes are not tracked.

## 1099-NEC draft

Rows come from saved vendor records: only vendors with `eligible_1099` true in the vendor tax
records and a positive paid total for the year. Paid total is the saved vendor bill payments and
paid-now expenses for the year from `vendor_tax_store.paid_by_vendor`. No threshold is applied.

- Box 1a Nonemployee compensation = paid total.
- Boxes 1b, 1c, 1d, 2, 3 and 4 are not tracked in this version and are marked, not shown as zero.
- Boxes 5 (state tax withheld), 6 (state/payer's state no.) and 7 (state income) come from values
  typed at PDF time; blank when not entered.
- Recipient name, address and TIN are typed at PDF time and are not saved.

## 1099-MISC draft

Nothing in Aera classifies payments into 1099-MISC boxes, so the user types the recipient name
(required), address, TIN and each box amount. Box labels and allowed keys: 1 Rents, 2 Royalties,
3 Other income, 4 Federal income tax withheld, 5 Fishing boat proceeds, 6 Medical and health care
payments, 7 Payer made direct sales of $5,000 or more, 8 Substitute payments in lieu of dividends
or interest, 9 Crop insurance proceeds, 10 Gross proceeds paid to an attorney, 11 Fish purchased
for resale, 12 Section 409A deferrals, 13a Cash tips, 13b TTOC, 14 Overtime compensation,
15 Nonqualified deferred compensation, 16 State tax withheld, 17 State/Payer's state no.,
18 State income.

Amounts must be zero or positive with at most two decimals; 13b and 17 are text. Unknown box
numbers, negative amounts and non-money values are refused. Boxes left empty are omitted.

## Official forms

Official IRS PDFs are now filled by separate modules (`irs_form_941.py`, `irs_form_940.py`,
`irs_form_w2.py`, `irs_form_1099.py`, shared `irs_forms.py`); see `official-forms.md`. The draft
worksheets on this page are still available.

## Not built

- Scannable Copy A.
- E-filing (SSA EFW2/BSO, IRS IRIS/FIRE), corrections (W-2c, W-3c, 1099 corrections) and year-end
  reconciliation.
- Boxes 12 codes, dependent care, nonqualified plans, local wages/tax, 1099-NEC boxes 1b-4, and
  1099-MISC payment classification. These need data Aera does not track yet.
- Form W-9 is now filled from typed fields (official-forms.md); it is not generated from vendor records.
- Printing on pre-printed form stock; alignment is not claimed.

## Checks

Focused run of `tests/test_tax_forms.py`, `tests/ui/test_tax_forms_page.py`,
`tests/test_payroll_summary.py` and `tests/test_vendor_tax_store.py`: 30 passed, exit 0. The
screen was not viewed on a real display. PDFs were checked for the DRAFT wording and box values
with pypdf text extraction in tests. No native GnuCash run was needed (the module only reads saved
records).

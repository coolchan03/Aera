# Official IRS forms (filled PDFs)

Aera fills the official IRS fillable PDFs from saved records. The blank forms are not stored in
Git. Aera downloads each form from irs.gov on first use, checks the revision text, and keeps a
cached copy. It then fills the AcroForm fields with pypdf and verifies the written values.

The Tax forms screen has buttons for each form next to the existing draft worksheet buttons.
Form 941 and Form 940 are on the "941 and 940" tab. Form W-9 is on the "W-9" tab.

## Cache and download

- Cache folder: `AERA_IRS_FORM_DIR` when set, else `%APPDATA%/Aera/irs_forms` on Windows or
  `~/.config/aera/irs_forms` on Linux (`irs_forms.default_cache_dir()`).
- Source: `https://www.irs.gov/pub/irs-pdf/` (`f941.pdf`, `f940.pdf`, `fw2.pdf`, `fw3.pdf`,
  `f1099nec.pdf`, `f1099msc.pdf`, `fw9.pdf`, `fw4.pdf`, `f1096.pdf`, `f944.pdf`, `fw2c.pdf`). For
  the 2026 W-2 and W-3, `irs_form_w2.py` uses `https://www.irs.gov/pub/irs-prior/fw2--2026.pdf`
  and `fw3--2026.pdf`.
- Before filling, the PDF text must contain the supported revision marker (`irs_forms.FORMS`).
  If the IRS changes the form, filling is refused and no file is written. Delete the cached file
  to fetch the current official form.
- A download or read failure gives a clear message with the URL and the cache path. No partial
  PDF is left behind; output is written to a temporary file and moved into place after readback.

## Shared fill helper

`src/aera/irs_forms.py`:

- `fill_form(key, values, output, folder=None, fetch=None)`: `values` maps full AcroForm field
  names to text, or `/1` etc. for checkboxes. Unknown fields and checkbox values that are not
  allowed are refused before anything is written.
- Field names that repeat on different pages (for example `f1_1[0]` on Form 941 pages 1, 2 and 3)
  are filled page by page. A repeated short name on one page is refused.
- `check_form`, `form_path`, `form_text`, `form_url`, `default_cache_dir`, `FORMS`,
  `IrsFormError`.

## Forms

### Form 941 (2026, Rev. March 2026), `irs_form_941.py`

- One quarter of one year (2026 only), from saved pay runs dated in that quarter.
- Lines: 1 (employees in the quarter), 2 (wages, tips and other compensation), 3 (federal income
  tax withheld), 5a/5b/5c (Social Security, Medicare, additional Medicare), 5d, 6, 8, 10, 12, 13,
  14, 15 (balance due / overpayment from typed deposits), month 1-3 liabilities, quarter checkbox,
  schedule checkbox, Part 2 deposit schedule, and Part 5 printed signer name/title/phone.
- Line 1 is the count of distinct employees with a saved pay run in that quarter, not a
  snapshot at one date.
- Untracked lines (for example 4, 7, 9, 11, 15e adjustments, sick/family leave, fractions of
  cents) stay blank and are listed as warnings. Signatures and dates stay blank.
- Optional typed inputs: deposits, line 12 schedule choice, signer printed fields. The
  `941-V` payment voucher page is part of the PDF but is not filled.

### Form 940 (2026), `irs_form_940.py`

- Lines 3-8 from saved pay runs for the calendar year: line 3 gross, line 4 pretax wages with a
  warning, line 5 excess FUTA wages above the sourced 2026 wage base of $7,000, line 6 = 4 + 5,
  line 7 = 3 - 6, line 8 = line 7 x 0.006 checked against saved employer FUTA.
- 2026 instructions: only California is a credit reduction state. State contributions paid on
  time and credit reduction amounts are typed inputs, not calculated. Lines that need typed
  state inputs stay blank with warnings.
- Part 7 printed signer fields and Part 6 designee fields are typed at fill time. Signatures and
  dates stay blank.
- Year must be 2026 (whole number).

### Form W-2 and Form W-3 (2026 and 2027), `irs_form_w2.py`

- W-2 fills one employee row from `tax_forms.w2_rows`: boxes 1-6, 15-17, employee/employer names,
  EIN, control number and year.
- Copies filled: Copy 1, Copy B, Copy C, Copy 2 and Copy D (top form on each page). The bottom
  form on each page stays blank. Signature areas stay blank.
- Copy A is NOT filled. A self-printed Copy A is not scannable and is not accepted by the SSA.
  Use SSA Business Online, another e-file option, or official preprinted Copy A.
- Untracked boxes (box 12 codes, box 13 checkboxes, box 7 indicators, box 14, local boxes) stay
  blank with warnings, never shown as zero.
- W-3 fills from `tax_forms.w3_summary` with the same tracked boxes and copies.
- SSN, address, control number and name overrides are typed at fill time; they are not saved.

### Form 1099-NEC and Form 1099-MISC (Rev. December 2026), `irs_form_1099.py`

- 1099-NEC box 1a comes from the saved paid total for a vendor marked 1099 eligible.
- 1099-MISC box amounts are typed by the user and checked by `tax_forms.validate_misc_boxes`.
- Copies filled: Copy 1, Copy B and Copy 2. Copy A is left blank and refused. Signatures stay
  blank. Box 7 on 1099-MISC is a checkbox: a typed amount above zero checks it, with a warning.
- Untracked boxes stay blank with warnings: 1099-NEC boxes 1b (tips), 1c (TTOC), 1d (overtime),
  2, 4 and other untracked boxes; 1099-MISC boxes not typed.
- Recipient TIN, street, city, state, ZIP, country, account number and state boxes 5-7 (NEC) are
  typed. A saved vendor address is placed in the street box as one block with a warning if no
  street is typed.

### Form W-9 (Rev. March 2024), `irs_form_1099.py`

- Typed fields: name lines, business name, federal tax classification, LLC code, address,
  city/state/ZIP, SSN/EIN, requester, account numbers.
- Signature and date stay blank; the vendor signs and dates it. Nothing is saved in the company
  file.

### Form W-4 (2027), `irs_form_w4.py`

- Typed fields: Step 1 personal information and filing status, Step 2 multiple-jobs checkbox,
  Step 3 credits (3a, 3b and total), Step 4a-4c amounts and the exempt checkbox.
- Values are typed at fill time and are not saved; Aera keeps no W-4 certificate copy. Step 2(b),
  worksheets, employer-only boxes, signatures and dates stay blank. Exempt cannot be combined
  with Step 3 or Step 4 amounts.

### Form 1096 (2026), `irs_form_1096.py`

- Typed fields: filer name/address/contact, EIN or SSN, boxes 1-5, one box 6 form type
  (`1099-nec`, `1099-misc`, `1099-int`, `1099-div`, `1099-r`, `1099-k`, `w-2g` or `1098`) and
  the title in the signature block.
- Transmittal totals are typed, not calculated from saved 1099 forms. Signatures and dates stay
  blank.

### Form 944 (2026), `irs_form_944.py`

- 2026 saved pay runs give lines 1-2 and 4a-4e (wages, income tax withheld, Social Security and
  Medicare wages/tax and additional Medicare). Line 4b tips and line 4d column 1 wages are not
  tracked and stay blank with warnings.
- Line 6 adjustments and line 8 research credit are not tracked and stay blank; lines 7 and 9
  equal line 5. Optional typed deposits go to lines 10-12; bank details are filled only for a
  typed refund choice and are validated.
- Part 2 line 13 checks `under $2,500` or monthly; monthly liability 13a-13l comes from saved
  pay dates and must match line 9. Printed signer name/title/phone are typed. Final-date,
  designee sections, signatures and dates stay blank; the payment voucher is not filled.

### Form W-2c (Rev. 1-2026), `irs_form_w2c.py`

- Typed header (employer name/address, EIN, tax year, employee SSN/name/address, previous SSN
  and name, corrected SSN/name flag) and boxes 1-8 and 10-11 previous/correct amounts.
- Copies 1, B, C, 2 and D are filled with the same values. Copy A is left blank because a
  self-printed Copy A is not scannable; boxes 9 and 12-20, box 13 checkboxes, signatures and
  dates stay blank. Values are not saved.

## Shared rules and limits

- Figures come only from saved records (`tax_forms.py`, `tax_rules.py`). No tax value or rule is
  invented. Typed amounts are used only where stated.
- Nothing is e-filed. No Copy A, no separate 1099 correction form, no year-end
  reconciliation, no 1099-NEC boxes 1b-4 tracking, no 1099-MISC payment classification.
- W-4, 1096, 944 and W-2c fills are wired to their own tabs on the Tax forms page. Their limits
  above still apply: W-4 employer boxes/worksheets stay blank; 1096 totals are typed, not
  calculated; 944 untracked lines and voucher stay blank; W-2c Copy A and boxes 9/12-20 stay
  blank.
- Forms are filled on Linux in tests. Appearance in Adobe Reader, other viewers and print
  alignment were not viewed. Readback is checked with pypdf.
- The frozen Windows build installs `requirements-ui.txt` (which includes `pypdf==6.17.0`);
  filling from the frozen exe was not run here.

## Tests

- `tests/test_irs_forms.py`: per-page repeated field names, unknown field refusal, bad checkbox
  value, revision mismatch, download once then cache, non-PDF download refusal, unknown form key.
- `tests/test_irs_form_941.py`, `tests/test_irs_form_940.py`, `tests/test_irs_form_w2.py`,
  `tests/test_irs_form_1099.py`, `tests/test_irs_forms_m17.py`: mapping, refusals and real
  official PDF fills (skipped when the PDFs are not in the cache).
- `tests/ui/test_official_forms_page.py`: Tax forms page fills 941, 940, W-2, W-3, 1099-NEC,
  1099-MISC and W-9 into a temporary cache, plus no-company and bad-quarter notices.
- `tests/ui/test_additional_forms_page.py`: W-4, 1096, 944 and W-2c tabs fill PDFs from widget
  values and refuse bad input without writing a file.
- The test PDFs live in `/tmp/irs` and `/tmp/irs2026` on the test machine only and are not in
  Git. Tests that need them skip when they are absent.

"""Fill the official IRS Form 1099-NEC, Form 1099-MISC and Form W-9 PDFs.

The official PDFs are not shipped with Aera. ``aera.irs_forms`` downloads the form from irs.gov
once into a local cache folder and checks the revision text before anything is filled.

Supported revisions (checked against the PDF on irs.gov):
- Form 1099-NEC (Rev. December 2026), 6 pages.
- Form 1099-MISC (Rev. December 2026), 6 pages.
- Form W-9 (Rev. March 2024), 6 pages.

1099 copies filled: Copy 1 (state tax department), Copy B (recipient) and Copy 2 (recipient's
state return). **Copy A is left blank on purpose**: a self-printed Copy A is not scannable and the
IRS says not to file it. File with IRS e-file or IRIS, or use official printed forms. Every
figure must be reviewed by the user before filing; Aera is not a tax preparer and does not e-file.

Field names below come from each PDF's own AcroForm and are tied to those revisions. The 1099
copies reuse the same short widget names on different pages, so this module fills each copy page
by page instead of calling ``irs_forms.fill_form`` (which refuses duplicate short names). The
W-9 has unique field names and uses ``irs_forms.fill_form``.

1099-NEC rows come only from ``aera.tax_forms.nec_rows`` (vendors marked 1099 eligible with a
positive paid total). Only box 1a is filled from saved data. Boxes 1b, 1c, 1d, 2, 3 and 4 are not
tracked by Aera; they are left blank (never shown as zero). State boxes 5 to 7 are filled only
from values typed at PDF time. Recipient TIN, address parts and account number are typed at PDF
time and are NOT saved; the party name and address come from the saved vendor record.

1099-MISC boxes are typed by the user and checked with ``tax_forms.validate_misc_boxes``. Box 7 is
a checkbox on the form: a positive typed amount checks it and zero leaves it blank. Box 13b TTOC
holds up to two code cells; the typed text is split on spaces or commas. Box 17 is text (state
number) in its own row. Row 2 of state boxes 16-18 comes from the optional ``state`` mapping.
Boxes not typed are left blank.

W-9 fields are typed by the user. TIN digits are split into the form's SSN boxes (3-2-4) or EIN
boxes (2-7); nothing is saved by this module. The signature and date are left blank for the
signer. Classification checkboxes are validated against the form's export values; the box 3b
foreign-partner box is accepted only for Partnership, Trust/estate or LLC with code P.
"""
import logging
import os
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

from aera import irs_forms
from aera.irs_forms import IrsFormError
from aera.tax_forms import TaxFormError, load_form_info, nec_rows, validate_misc_boxes

YEAR = 2026
FORM_NAME_NEC = "Form 1099-NEC (Rev. December 2026)"
FORM_NAME_MISC = "Form 1099-MISC (Rev. December 2026)"
FORM_NAME_W9 = "Form W-9 (Rev. March 2024)"
COPIES_FILLED = ("Copy1", "CopyB", "Copy2")
COPY_A_NOTE = ("Copy A (IRS copy) is left blank: a self-printed Copy A is not scannable. File "
               "with IRS e-file or IRIS, or use official printed forms.")
NOT_SAVED = "Values typed for the recipient and TIN are not saved in the company file."

# semantic key -> full AcroForm field name, for copies filled (Copy A is not mapped)
FIELD_MAP_NEC = {'Copy1.account_number': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_19[0]',
 'Copy1.box_1a': 'topmostSubform[0].Copy1[0].RightCol[0].f2_20[0]',
 'Copy1.box_1b': 'topmostSubform[0].Copy1[0].RightCol[0].Box1b_ReadOrder[0].f2_21[0]',
 'Copy1.box_1c_code_1': 'topmostSubform[0].Copy1[0].RightCol[0].f2_22[0]',
 'Copy1.box_1c_code_2': 'topmostSubform[0].Copy1[0].RightCol[0].f2_23[0]',
 'Copy1.box_1d': 'topmostSubform[0].Copy1[0].RightCol[0].f2_24[0]',
 'Copy1.box_2_checkbox': 'topmostSubform[0].Copy1[0].RightCol[0].c1_3[0]',
 'Copy1.box_3': 'topmostSubform[0].Copy1[0].RightCol[0].f2_25[0]',
 'Copy1.box_4': 'topmostSubform[0].Copy1[0].RightCol[0].f2_26[0]',
 'Copy1.box_5_row_1': 'topmostSubform[0].Copy1[0].RightCol[0].Box5_ReadOrder[0].f2_27[0]',
 'Copy1.box_5_row_2': 'topmostSubform[0].Copy1[0].RightCol[0].Box5_ReadOrder[0].f2_28[0]',
 'Copy1.box_6_row_1': 'topmostSubform[0].Copy1[0].RightCol[0].Box6_ReadOrder[0].f2_29[0]',
 'Copy1.box_6_row_2': 'topmostSubform[0].Copy1[0].RightCol[0].Box6_ReadOrder[0].f2_30[0]',
 'Copy1.box_7_row_1': 'topmostSubform[0].Copy1[0].RightCol[0].f2_31[0]',
 'Copy1.box_7_row_2': 'topmostSubform[0].Copy1[0].RightCol[0].f2_32[0]',
 'Copy1.calendar_year': 'topmostSubform[0].Copy1[0].PgHeader[0].CalendarYear[0].f2_1[0]',
 'Copy1.corrected': 'topmostSubform[0].Copy1[0].PgHeader[0].c2_1[1]',
 'Copy1.payer_city': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_5[0]',
 'Copy1.payer_country': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_8[0]',
 'Copy1.payer_name': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_2[0]',
 'Copy1.payer_room': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_4[0]',
 'Copy1.payer_state': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_7[0]',
 'Copy1.payer_street': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_3[0]',
 'Copy1.payer_telephone': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_6[0]',
 'Copy1.payer_tin': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_10[0]',
 'Copy1.payer_zip': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_9[0]',
 'Copy1.recipient_apt': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_14[0]',
 'Copy1.recipient_city': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_15[0]',
 'Copy1.recipient_country': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_17[0]',
 'Copy1.recipient_name': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_12[0]',
 'Copy1.recipient_state': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_16[0]',
 'Copy1.recipient_street': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_13[0]',
 'Copy1.recipient_tin': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_11[0]',
 'Copy1.recipient_zip': 'topmostSubform[0].Copy1[0].LeftCol[0].f2_18[0]',
 'Copy1.void': 'topmostSubform[0].Copy1[0].PgHeader[0].c2_1[0]',
 'Copy2.account_number': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_19[0]',
 'Copy2.box_1a': 'topmostSubform[0].Copy2[0].RightCol[0].f2_20[0]',
 'Copy2.box_1b': 'topmostSubform[0].Copy2[0].RightCol[0].Box1b_ReadOrder[0].f2_21[0]',
 'Copy2.box_1c_code_1': 'topmostSubform[0].Copy2[0].RightCol[0].f2_22[0]',
 'Copy2.box_1c_code_2': 'topmostSubform[0].Copy2[0].RightCol[0].f2_23[0]',
 'Copy2.box_1d': 'topmostSubform[0].Copy2[0].RightCol[0].f2_24[0]',
 'Copy2.box_2_checkbox': 'topmostSubform[0].Copy2[0].RightCol[0].c1_3[0]',
 'Copy2.box_3': 'topmostSubform[0].Copy2[0].RightCol[0].f2_25[0]',
 'Copy2.box_4': 'topmostSubform[0].Copy2[0].RightCol[0].f2_26[0]',
 'Copy2.box_5_row_1': 'topmostSubform[0].Copy2[0].RightCol[0].Box5_ReadOrder[0].f2_27[0]',
 'Copy2.box_5_row_2': 'topmostSubform[0].Copy2[0].RightCol[0].Box5_ReadOrder[0].f2_28[0]',
 'Copy2.box_6_row_1': 'topmostSubform[0].Copy2[0].RightCol[0].Box6_ReadOrder[0].f2_29[0]',
 'Copy2.box_6_row_2': 'topmostSubform[0].Copy2[0].RightCol[0].Box6_ReadOrder[0].f2_30[0]',
 'Copy2.box_7_row_1': 'topmostSubform[0].Copy2[0].RightCol[0].f2_31[0]',
 'Copy2.box_7_row_2': 'topmostSubform[0].Copy2[0].RightCol[0].f2_32[0]',
 'Copy2.calendar_year': 'topmostSubform[0].Copy2[0].PgHeader[0].CalendarYear[0].f2_1[0]',
 'Copy2.corrected': 'topmostSubform[0].Copy2[0].c2_1[1]',
 'Copy2.payer_city': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_5[0]',
 'Copy2.payer_country': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_8[0]',
 'Copy2.payer_name': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_2[0]',
 'Copy2.payer_room': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_4[0]',
 'Copy2.payer_state': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_7[0]',
 'Copy2.payer_street': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_3[0]',
 'Copy2.payer_telephone': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_6[0]',
 'Copy2.payer_tin': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_10[0]',
 'Copy2.payer_zip': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_9[0]',
 'Copy2.recipient_apt': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_14[0]',
 'Copy2.recipient_city': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_15[0]',
 'Copy2.recipient_country': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_17[0]',
 'Copy2.recipient_name': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_12[0]',
 'Copy2.recipient_state': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_16[0]',
 'Copy2.recipient_street': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_13[0]',
 'Copy2.recipient_tin': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_11[0]',
 'Copy2.recipient_zip': 'topmostSubform[0].Copy2[0].LeftCol[0].f2_18[0]',
 'Copy2.void': 'topmostSubform[0].Copy2[0].c2_1[0]',
 'CopyB.account_number': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_19[0]',
 'CopyB.box_1a': 'topmostSubform[0].CopyB[0].RightCol[0].f2_20[0]',
 'CopyB.box_1b': 'topmostSubform[0].CopyB[0].RightCol[0].Box1b_ReadOrder[0].f2_21[0]',
 'CopyB.box_1c_code_1': 'topmostSubform[0].CopyB[0].RightCol[0].f2_22[0]',
 'CopyB.box_1c_code_2': 'topmostSubform[0].CopyB[0].RightCol[0].f2_23[0]',
 'CopyB.box_1d': 'topmostSubform[0].CopyB[0].RightCol[0].f2_24[0]',
 'CopyB.box_2_checkbox': 'topmostSubform[0].CopyB[0].RightCol[0].c1_3[0]',
 'CopyB.box_3': 'topmostSubform[0].CopyB[0].RightCol[0].f2_25[0]',
 'CopyB.box_4': 'topmostSubform[0].CopyB[0].RightCol[0].f2_26[0]',
 'CopyB.box_5_row_1': 'topmostSubform[0].CopyB[0].RightCol[0].Box5_ReadOrder[0].f2_27[0]',
 'CopyB.box_5_row_2': 'topmostSubform[0].CopyB[0].RightCol[0].Box5_ReadOrder[0].f2_28[0]',
 'CopyB.box_6_row_1': 'topmostSubform[0].CopyB[0].RightCol[0].Box6_ReadOrder[0].f2_29[0]',
 'CopyB.box_6_row_2': 'topmostSubform[0].CopyB[0].RightCol[0].Box6_ReadOrder[0].f2_30[0]',
 'CopyB.box_7_row_1': 'topmostSubform[0].CopyB[0].RightCol[0].f2_31[0]',
 'CopyB.box_7_row_2': 'topmostSubform[0].CopyB[0].RightCol[0].f2_32[0]',
 'CopyB.calendar_year': 'topmostSubform[0].CopyB[0].PgHeader[0].CalendarYear[0].f2_1[0]',
 'CopyB.corrected': 'topmostSubform[0].CopyB[0].c2_1[0]',
 'CopyB.payer_city': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_5[0]',
 'CopyB.payer_country': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_8[0]',
 'CopyB.payer_name': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_2[0]',
 'CopyB.payer_room': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_4[0]',
 'CopyB.payer_state': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_7[0]',
 'CopyB.payer_street': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_3[0]',
 'CopyB.payer_telephone': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_6[0]',
 'CopyB.payer_tin': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_10[0]',
 'CopyB.payer_zip': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_9[0]',
 'CopyB.recipient_apt': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_14[0]',
 'CopyB.recipient_city': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_15[0]',
 'CopyB.recipient_country': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_17[0]',
 'CopyB.recipient_name': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_12[0]',
 'CopyB.recipient_state': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_16[0]',
 'CopyB.recipient_street': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_13[0]',
 'CopyB.recipient_tin': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_11[0]',
 'CopyB.recipient_zip': 'topmostSubform[0].CopyB[0].LeftCol[0].f2_18[0]'}

FIELD_MAP_MISC = {'Copy1.account_number': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_19[0]',
 'Copy1.box_1': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_20[0]',
 'Copy1.box_10': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_28[0]',
 'Copy1.box_11': 'topmostSubform[0].Copy1[0].RightColumn[0].Box11_ReadOrder[0].f2_29[0]',
 'Copy1.box_12': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_30[0]',
 'Copy1.box_13a': 'topmostSubform[0].Copy1[0].RightColumn[0].Box13a_ReadOrder[0].f2_31[0]',
 'Copy1.box_13b_code_1': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_32[0]',
 'Copy1.box_13b_code_2': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_33[0]',
 'Copy1.box_14': 'topmostSubform[0].Copy1[0].RightColumn[0].Box14_ReadOrder[0].f2_34[0]',
 'Copy1.box_15': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_35[0]',
 'Copy1.box_16_row_1': 'topmostSubform[0].Copy1[0].Box16_ReadOrder[0].f2_36[0]',
 'Copy1.box_16_row_2': 'topmostSubform[0].Copy1[0].Box16_ReadOrder[0].f2_37[0]',
 'Copy1.box_17_row_1': 'topmostSubform[0].Copy1[0].Box17_ReadOrder[0].f2_38[0]',
 'Copy1.box_17_row_2': 'topmostSubform[0].Copy1[0].Box17_ReadOrder[0].f2_39[0]',
 'Copy1.box_18_row_1': 'topmostSubform[0].Copy1[0].f2_40[0]',
 'Copy1.box_18_row_2': 'topmostSubform[0].Copy1[0].f2_41[0]',
 'Copy1.box_2': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_21[0]',
 'Copy1.box_3': 'topmostSubform[0].Copy1[0].RightColumn[0].Box3_ReadOrder[0].f2_22[0]',
 'Copy1.box_4': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_23[0]',
 'Copy1.box_5': 'topmostSubform[0].Copy1[0].RightColumn[0].Box5_ReadOrder[0].f2_24[0]',
 'Copy1.box_6': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_25[0]',
 'Copy1.box_7_checkbox': 'topmostSubform[0].Copy1[0].RightColumn[0].Box7_ReadOrder[0].c2_4[0]',
 'Copy1.box_8': 'topmostSubform[0].Copy1[0].RightColumn[0].f2_26[0]',
 'Copy1.box_9': 'topmostSubform[0].Copy1[0].RightColumn[0].Box9_ReadOrder[0].f2_27[0]',
 'Copy1.calendar_year': 'topmostSubform[0].Copy1[0].CopyHeader[0].CalendarYear[0].f2_1[0]',
 'Copy1.corrected': 'topmostSubform[0].Copy1[0].CopyHeader[0].c2_1[1]',
 'Copy1.payer_city': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_5[0]',
 'Copy1.payer_country': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_8[0]',
 'Copy1.payer_name': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_2[0]',
 'Copy1.payer_room': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_4[0]',
 'Copy1.payer_state': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_7[0]',
 'Copy1.payer_street': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_3[0]',
 'Copy1.payer_telephone': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_6[0]',
 'Copy1.payer_tin': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_10[0]',
 'Copy1.payer_zip': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_9[0]',
 'Copy1.recipient_apt': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_14[0]',
 'Copy1.recipient_city': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_15[0]',
 'Copy1.recipient_country': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_17[0]',
 'Copy1.recipient_name': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_12[0]',
 'Copy1.recipient_state': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_16[0]',
 'Copy1.recipient_street': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_13[0]',
 'Copy1.recipient_tin': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_11[0]',
 'Copy1.recipient_zip': 'topmostSubform[0].Copy1[0].LeftColumn[0].f2_18[0]',
 'Copy1.second_tin': 'topmostSubform[0].Copy1[0].LeftColumn[0].c2_2[0]',
 'Copy1.void': 'topmostSubform[0].Copy1[0].CopyHeader[0].c2_1[0]',
 'Copy2.account_number': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_19[0]',
 'Copy2.box_1': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_20[0]',
 'Copy2.box_10': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_28[0]',
 'Copy2.box_11': 'topmostSubform[0].Copy2[0].RightColumn[0].Box11_ReadOrder[0].f2_29[0]',
 'Copy2.box_12': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_30[0]',
 'Copy2.box_13a': 'topmostSubform[0].Copy2[0].RightColumn[0].Box13a_ReadOrder[0].f2_31[0]',
 'Copy2.box_13b_code_1': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_32[0]',
 'Copy2.box_13b_code_2': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_33[0]',
 'Copy2.box_14': 'topmostSubform[0].Copy2[0].RightColumn[0].Box14_ReadOrder[0].f2_34[0]',
 'Copy2.box_15': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_35[0]',
 'Copy2.box_16_row_1': 'topmostSubform[0].Copy2[0].Box16_ReadOrder[0].f2_36[0]',
 'Copy2.box_16_row_2': 'topmostSubform[0].Copy2[0].Box16_ReadOrder[0].f2_37[0]',
 'Copy2.box_17_row_1': 'topmostSubform[0].Copy2[0].Box17_ReadOrder[0].f2_38[0]',
 'Copy2.box_17_row_2': 'topmostSubform[0].Copy2[0].Box17_ReadOrder[0].f2_39[0]',
 'Copy2.box_18_row_1': 'topmostSubform[0].Copy2[0].f2_40[0]',
 'Copy2.box_18_row_2': 'topmostSubform[0].Copy2[0].f2_41[0]',
 'Copy2.box_2': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_21[0]',
 'Copy2.box_3': 'topmostSubform[0].Copy2[0].RightColumn[0].Box3_ReadOrder[0].f2_22[0]',
 'Copy2.box_4': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_23[0]',
 'Copy2.box_5': 'topmostSubform[0].Copy2[0].RightColumn[0].Box5_ReadOrder[0].f2_24[0]',
 'Copy2.box_6': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_25[0]',
 'Copy2.box_7_checkbox': 'topmostSubform[0].Copy2[0].RightColumn[0].Box7_ReadOrder[0].c2_4[0]',
 'Copy2.box_8': 'topmostSubform[0].Copy2[0].RightColumn[0].f2_26[0]',
 'Copy2.box_9': 'topmostSubform[0].Copy2[0].RightColumn[0].Box9_ReadOrder[0].f2_27[0]',
 'Copy2.calendar_year': 'topmostSubform[0].Copy2[0].CopyHeader[0].CalendarYear[0].f2_1[0]',
 'Copy2.corrected': 'topmostSubform[0].Copy2[0].CopyHeader[0].c2_1[0]',
 'Copy2.payer_city': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_5[0]',
 'Copy2.payer_country': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_8[0]',
 'Copy2.payer_name': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_2[0]',
 'Copy2.payer_room': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_4[0]',
 'Copy2.payer_state': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_7[0]',
 'Copy2.payer_street': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_3[0]',
 'Copy2.payer_telephone': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_6[0]',
 'Copy2.payer_tin': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_10[0]',
 'Copy2.payer_zip': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_9[0]',
 'Copy2.recipient_apt': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_14[0]',
 'Copy2.recipient_city': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_15[0]',
 'Copy2.recipient_country': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_17[0]',
 'Copy2.recipient_name': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_12[0]',
 'Copy2.recipient_state': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_16[0]',
 'Copy2.recipient_street': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_13[0]',
 'Copy2.recipient_tin': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_11[0]',
 'Copy2.recipient_zip': 'topmostSubform[0].Copy2[0].LeftColumn[0].f2_18[0]',
 'Copy2.second_tin': 'topmostSubform[0].Copy2[0].LeftColumn[0].c2_2[0]',
 'CopyB.account_number': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_19[0]',
 'CopyB.box_1': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_20[0]',
 'CopyB.box_10': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_28[0]',
 'CopyB.box_11': 'topmostSubform[0].CopyB[0].RightColumn[0].Box11_ReadOrder[0].f2_29[0]',
 'CopyB.box_12': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_30[0]',
 'CopyB.box_13a': 'topmostSubform[0].CopyB[0].RightColumn[0].Box13a_ReadOrder[0].f2_31[0]',
 'CopyB.box_13b_code_1': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_32[0]',
 'CopyB.box_13b_code_2': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_33[0]',
 'CopyB.box_14': 'topmostSubform[0].CopyB[0].RightColumn[0].Box14_ReadOrder[0].f2_34[0]',
 'CopyB.box_15': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_35[0]',
 'CopyB.box_16_row_1': 'topmostSubform[0].CopyB[0].Box16_ReadOrder[0].f2_36[0]',
 'CopyB.box_16_row_2': 'topmostSubform[0].CopyB[0].Box16_ReadOrder[0].f2_37[0]',
 'CopyB.box_17_row_1': 'topmostSubform[0].CopyB[0].Box17_ReadOrder[0].f2_38[0]',
 'CopyB.box_17_row_2': 'topmostSubform[0].CopyB[0].Box17_ReadOrder[0].f2_39[0]',
 'CopyB.box_18_row_1': 'topmostSubform[0].CopyB[0].f2_40[0]',
 'CopyB.box_18_row_2': 'topmostSubform[0].CopyB[0].f2_41[0]',
 'CopyB.box_2': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_21[0]',
 'CopyB.box_3': 'topmostSubform[0].CopyB[0].RightColumn[0].Box3_ReadOrder[0].f2_22[0]',
 'CopyB.box_4': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_23[0]',
 'CopyB.box_5': 'topmostSubform[0].CopyB[0].RightColumn[0].Box5_ReadOrder[0].f2_24[0]',
 'CopyB.box_6': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_25[0]',
 'CopyB.box_7_checkbox': 'topmostSubform[0].CopyB[0].RightColumn[0].Box7_ReadOrder[0].c2_4[0]',
 'CopyB.box_8': 'topmostSubform[0].CopyB[0].RightColumn[0].f2_26[0]',
 'CopyB.box_9': 'topmostSubform[0].CopyB[0].RightColumn[0].Box9_ReadOrder[0].f2_27[0]',
 'CopyB.calendar_year': 'topmostSubform[0].CopyB[0].CopyHeader[0].CalendarYear[0].f2_1[0]',
 'CopyB.corrected': 'topmostSubform[0].CopyB[0].CopyHeader[0].c2_1[0]',
 'CopyB.payer_city': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_5[0]',
 'CopyB.payer_country': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_8[0]',
 'CopyB.payer_name': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_2[0]',
 'CopyB.payer_room': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_4[0]',
 'CopyB.payer_state': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_7[0]',
 'CopyB.payer_street': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_3[0]',
 'CopyB.payer_telephone': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_6[0]',
 'CopyB.payer_tin': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_10[0]',
 'CopyB.payer_zip': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_9[0]',
 'CopyB.recipient_apt': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_14[0]',
 'CopyB.recipient_city': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_15[0]',
 'CopyB.recipient_country': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_17[0]',
 'CopyB.recipient_name': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_12[0]',
 'CopyB.recipient_state': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_16[0]',
 'CopyB.recipient_street': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_13[0]',
 'CopyB.recipient_tin': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_11[0]',
 'CopyB.recipient_zip': 'topmostSubform[0].CopyB[0].LeftColumn[0].f2_18[0]',
 'CopyB.second_tin': 'topmostSubform[0].CopyB[0].LeftColumn[0].c2_2[0]'}

FIELD_MAP_W9 = {'account_numbers': 'topmostSubform[0].Page1[0].f1_10[0]',
 'address': 'topmostSubform[0].Page1[0].Address_ReadOrder[0].f1_07[0]',
 'c_corp': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].c1_1[1]',
 'city_state_zip': 'topmostSubform[0].Page1[0].Address_ReadOrder[0].f1_08[0]',
 'ein_1': 'topmostSubform[0].Page1[0].f1_14[0]',
 'ein_2': 'topmostSubform[0].Page1[0].f1_15[0]',
 'exempt_code': 'topmostSubform[0].Page1[0].f1_05[0]',
 'fatca_code': 'topmostSubform[0].Page1[0].f1_06[0]',
 'foreign_partners': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].c1_2[0]',
 'individual': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].c1_1[0]',
 'llc': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].c1_1[5]',
 'llc_code': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].f1_03[0]',
 'name1': 'topmostSubform[0].Page1[0].f1_01[0]',
 'name2': 'topmostSubform[0].Page1[0].f1_02[0]',
 'other': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].c1_1[6]',
 'other_text': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].f1_04[0]',
 'partnership': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].c1_1[3]',
 'requester': 'topmostSubform[0].Page1[0].f1_09[0]',
 's_corp': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].c1_1[2]',
 'ssn_1': 'topmostSubform[0].Page1[0].f1_11[0]',
 'ssn_2': 'topmostSubform[0].Page1[0].f1_12[0]',
 'ssn_3': 'topmostSubform[0].Page1[0].f1_13[0]',
 'trust_estate': 'topmostSubform[0].Page1[0].Boxes3a-b_ReadOrder[0].c1_1[4]'}

W9_CHECKBOX_VALUE = {
    "individual": "/1", "c_corp": "/2", "s_corp": "/3", "partnership": "/4",
    "trust_estate": "/5", "llc": "/6", "other": "/7",
}
W9_CLASSIFICATIONS = tuple(W9_CHECKBOX_VALUE)
W9_TYPED_KEYS = ("name1", "name2", "classification", "llc_code", "other_text", "exempt_code",
                 "fatca_code", "address", "city_state_zip", "requester", "account_numbers",
                 "ssn", "ein", "foreign_partners")
NEC_RECIPIENT_KEYS = ("tin", "street", "apt", "city", "state", "country", "zip", "account_number")
MISC_RECIPIENT_KEYS = ("name",) + NEC_RECIPIENT_KEYS
NEC_STATE_KEYS = ("state_tax_withheld", "payer_state_no", "state_income")
MISC_BOX_SEMANTICS = {
    "1": "box_1", "2": "box_2", "3": "box_3", "4": "box_4", "5": "box_5", "6": "box_6",
    "8": "box_8", "9": "box_9", "10": "box_10", "11": "box_11", "12": "box_12",
    "13a": "box_13a", "14": "box_14", "15": "box_15",
    "16": "box_16_row_1", "17": "box_17_row_1", "18": "box_18_row_1",
}


class Irs1099Error(ValueError):
    """Refused with a reason. Nothing was written."""


def _year(year):
    if isinstance(year, bool):
        raise Irs1099Error("Year must be a whole number.")
    try:
        number = int(str(year).strip())
    except (TypeError, ValueError):
        raise Irs1099Error("Year must be a whole number.") from None
    if str(year).strip() != str(number) or number != YEAR:
        raise Irs1099Error(f"Only tax year {YEAR} is supported for Forms 1099-NEC and 1099-MISC "
                           f"(the revisions this version fills). Got {year!r}.")
    return number


def _text(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise Irs1099Error(f"{label} must be text.")
    clean = value.strip()
    if required and not clean:
        raise Irs1099Error(f"{label} is required.")
    if len(clean) > limit:
        raise Irs1099Error(f"{label} must be at most {limit} characters.")
    return clean


def _money(value, label):
    if isinstance(value, bool) or value is None or (isinstance(value, str) and not value.strip()):
        raise Irs1099Error(f"{label} is required as an amount.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise Irs1099Error(f"{label} is not a money amount.") from None
    if not number.is_finite() or number < 0:
        raise Irs1099Error(f"{label} must be zero or more.")
    return f"{number.quantize(Decimal('0.01')):.2f}"


def _tin(value, label, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise Irs1099Error(f"{label} is required.")
        return ""
    if not isinstance(value, str):
        raise Irs1099Error(f"{label} must be text.")
    text = value.strip()
    digits = text.replace("-", "").replace(" ", "")
    if not digits.isdigit() or len(digits) != 9:
        raise Irs1099Error(f"{label} must have 9 digits (dashes are allowed).")
    return text


def _payer(form_info):
    if not isinstance(form_info, dict):
        raise Irs1099Error("Form setup must be saved first (employer name and EIN are required).")
    name = _text(form_info.get("employer_name"), "Employer name", 120, required=True)
    ein = _tin(form_info.get("employer_ein"), "Employer EIN", required=True)
    address = _text(form_info.get("employer_address"), "Employer address", 300)
    warnings = []
    if address:
        warnings.append("The payer address from form setup is placed in the street box as one "
                        "block. Split it into street, city, state and ZIP on the PDF if needed.")
    return name, ein, address, warnings


def _put(values, form_map, semantic, value, field_map):
    if value is None or value == "":
        return
    values[field_map[semantic]] = str(value)


def _put_copies(values, field_map, semantic, value):
    if value is None or value == "":
        return
    for copy in COPIES_FILLED:
        key = f"{copy}.{semantic}"
        if key in field_map:
            values[field_map[key]] = str(value)


def _split_ttoc(text):
    tokens = [part for part in text.replace(",", " ").split() if part]
    if len(tokens) > 2:
        raise Irs1099Error("Box 13b TTOC allows at most two codes (separate them with a space).")
    for token in tokens:
        if len(token) > 20:
            raise Irs1099Error("Each TTOC code in box 13b must be at most 20 characters.")
    return tokens


def _correction_flags(corrected, void):
    if type(corrected) is not bool or type(void) is not bool:
        raise Irs1099Error("corrected and void flags must be true or false.")
    if corrected and void:
        raise Irs1099Error("A 1099 cannot be marked both corrected and void.")
    return corrected, void


def _put_correction_flags(values, field_map, corrected, void):
    if corrected:
        _put_copies(values, field_map, "corrected", "/1")
    if void:
        _put_copies(values, field_map, "void", "/1")


def fields_nec(row, form_info, year, recipient=None, state=None, *, corrected=False, void=False):
    """Semantic values for one official Form 1099-NEC (2026), filled on Copy 1, B and 2."""
    _year(year)
    corrected, void = _correction_flags(corrected, void)
    if not isinstance(row, dict):
        raise Irs1099Error("The 1099-NEC row must come from tax_forms.nec_rows.")
    name = _text(row.get("name"), "Recipient name", 120, required=True)
    paid = _money(row.get("box_1a"), "Box 1a nonemployee compensation")
    saved_address = _text(row.get("address"), "Recipient address", 300)
    payer_name, payer_ein, payer_address, warnings = _payer(form_info)
    typed = {} if recipient is None else recipient
    if not isinstance(typed, dict):
        raise Irs1099Error("Recipient fields must be a mapping.")
    unknown = sorted(set(typed) - set(NEC_RECIPIENT_KEYS))
    if unknown:
        raise Irs1099Error(f"Unknown recipient field(s): {', '.join(unknown)}.")
    tin = _tin(typed.get("tin"), "Recipient TIN")
    street = _text(typed.get("street"), "Recipient street", 100)
    if not street:
        street = saved_address
        if saved_address:
            warnings.append("The saved vendor address is placed in the recipient street box as "
                            "one block. Split it into street, city, state and ZIP on the PDF if "
                            "needed.")
        else:
            warnings.append("Recipient street address is blank.")
    if not tin:
        warnings.append("Recipient TIN is blank. Enter it before filing.")
    recipient_values = {
        "recipient_name": name,
        "recipient_tin": tin,
        "recipient_street": street,
        "recipient_apt": _text(typed.get("apt"), "Recipient apt", 30),
        "recipient_city": _text(typed.get("city"), "Recipient city", 60),
        "recipient_state": _text(typed.get("state"), "Recipient state", 30),
        "recipient_country": _text(typed.get("country"), "Recipient country", 40),
        "recipient_zip": _text(typed.get("zip"), "Recipient ZIP", 20),
        "account_number": _text(typed.get("account_number"), "Account number", 40),
    }
    state_values = {}
    if state is not None:
        if not isinstance(state, dict):
            raise Irs1099Error("State fields must be a mapping.")
        unknown = sorted(set(state) - {"row_1", "row_2"})
        if unknown:
            raise Irs1099Error(f"Unknown state field(s): {', '.join(unknown)}.")
        for row_key in ("row_1", "row_2"):
            data = state.get(row_key)
            if data is None:
                continue
            if not isinstance(data, dict):
                raise Irs1099Error(f"State {row_key} must be a mapping.")
            unknown = sorted(set(data) - set(NEC_STATE_KEYS))
            if unknown:
                raise Irs1099Error(f"Unknown {row_key} field(s): {', '.join(unknown)}.")
            withheld = _money(data["state_tax_withheld"], f"{row_key} state tax withheld") \
                if data.get("state_tax_withheld") not in (None, "") else ""
            state_no = _text(data.get("payer_state_no"), f"{row_key} state number", 40)
            income = _money(data["state_income"], f"{row_key} state income") \
                if data.get("state_income") not in (None, "") else ""
            state_values.update({"box_5_" + row_key: withheld, "box_6_" + row_key: state_no,
                                 "box_7_" + row_key: income})
    values = {}
    _put_copies(values, FIELD_MAP_NEC, "calendar_year", str(YEAR))
    _put_copies(values, FIELD_MAP_NEC, "payer_name", payer_name)
    _put_copies(values, FIELD_MAP_NEC, "payer_street", payer_address)
    _put_copies(values, FIELD_MAP_NEC, "payer_tin", payer_ein)
    for semantic, value in recipient_values.items():
        _put_copies(values, FIELD_MAP_NEC, semantic, value)
    _put_copies(values, FIELD_MAP_NEC, "box_1a", paid)
    for semantic, value in state_values.items():
        _put_copies(values, FIELD_MAP_NEC, semantic, value)
    _put_correction_flags(values, FIELD_MAP_NEC, corrected, void)
    warnings = warnings + [
        COPY_A_NOTE,
        "The corrected or void checkbox is filled only when you set that typed flag; check it "
        "against the official 1099 instructions before filing." if (corrected or void) else
        "Neither the corrected nor the void checkbox was set.",
        "Boxes 1b (cash tips), 1c (TTOC), 1d (overtime compensation), 2 (direct sales), 3 "
        "(excess golden parachute payments) and 4 (federal income tax withheld) are not tracked "
        "by Aera and are left blank.",
        "State boxes 5 to 7 are filled only from the state values you type.",
        NOT_SAVED,
    ]
    return values, warnings


def fill_nec_pdf(row, form_info, year, output, *, recipient=None, state=None, corrected=False,
                 void=False, folder=None):
    """Write a filled copy of the official Form 1099-NEC to output. Returns the output Path."""
    values, warnings = fields_nec(row, form_info, year, recipient, state, corrected=corrected,
                                  void=void)
    return _fill_copies("1099nec", values, output, folder)


def fields_misc(form_info, year, recipient, boxes, state=None, *, corrected=False, void=False):
    """Semantic values for one official Form 1099-MISC (2026), filled on Copy 1, B and 2."""
    _year(year)
    corrected, void = _correction_flags(corrected, void)
    payer_name, payer_ein, payer_address, warnings = _payer(form_info)
    if not isinstance(recipient, dict):
        raise Irs1099Error("Recipient fields are required (name and address).")
    unknown = sorted(set(recipient) - set(MISC_RECIPIENT_KEYS))
    if unknown:
        raise Irs1099Error(f"Unknown recipient field(s): {', '.join(unknown)}.")
    name = _text(recipient.get("name"), "Recipient name", 120, required=True)
    tin = _tin(recipient.get("tin"), "Recipient TIN")
    if not tin:
        warnings.append("Recipient TIN is blank. Enter it before filing.")
    try:
        clean_boxes = validate_misc_boxes(boxes)
    except TaxFormError as error:
        raise Irs1099Error(str(error)) from None
    values_map = {}
    if "7" in clean_boxes:
        amount = Decimal(clean_boxes.pop("7"))
        if amount > 0:
            values_map["box_7_checkbox"] = "/1"
            warnings.append("Box 7 is a checkbox on Form 1099-MISC. The typed amount was more than "
                            "zero, so the box was checked; verify that this is intended.")
        else:
            warnings.append("Box 7 is a checkbox on Form 1099-MISC. A zero amount left it blank.")
    if not clean_boxes:
        raise Irs1099Error("Type at least one 1099-MISC box amount (besides box 7).")
    for key, value in clean_boxes.items():
        if key == "13b":
            tokens = _split_ttoc(value)
            if not tokens:
                raise Irs1099Error("Box 13b TTOC needs at least one code.")
            values_map["box_13b_code_1"] = tokens[0]
            if len(tokens) > 1:
                values_map["box_13b_code_2"] = tokens[1]
            continue
        values_map[MISC_BOX_SEMANTICS[key]] = value
    if not values_map:
        raise Irs1099Error("Type at least one 1099-MISC box amount.")
    if state is not None:
        if not isinstance(state, dict):
            raise Irs1099Error("State fields must be a mapping.")
        unknown = sorted(set(state) - {"row_2"})
        if unknown:
            raise Irs1099Error("Only state row_2 is typed here; boxes 16-18 are row 1. "
                               f"Unknown: {', '.join(unknown)}.")
        row_2 = state.get("row_2")
        if row_2 is not None:
            if not isinstance(row_2, dict):
                raise Irs1099Error("State row_2 must be a mapping.")
            unknown = sorted(set(row_2) - set(NEC_STATE_KEYS))
            if unknown:
                raise Irs1099Error(f"Unknown row_2 field(s): {', '.join(unknown)}.")
            if row_2.get("state_tax_withheld") not in (None, ""):
                values_map["box_16_row_2"] = _money(row_2["state_tax_withheld"],
                                                    "row_2 state tax withheld")
            state_no = _text(row_2.get("payer_state_no"), "row_2 state number", 40)
            if state_no:
                values_map["box_17_row_2"] = state_no
            if row_2.get("state_income") not in (None, ""):
                values_map["box_18_row_2"] = _money(row_2["state_income"], "row_2 state income")
    values = {}
    _put_copies(values, FIELD_MAP_MISC, "calendar_year", str(YEAR))
    _put_copies(values, FIELD_MAP_MISC, "payer_name", payer_name)
    _put_copies(values, FIELD_MAP_MISC, "payer_street", payer_address)
    _put_copies(values, FIELD_MAP_MISC, "payer_tin", payer_ein)
    recipient_values = {
        "recipient_name": name, "recipient_tin": tin,
        "recipient_street": _text(recipient.get("street"), "Recipient street", 100),
        "recipient_apt": _text(recipient.get("apt"), "Recipient apt", 30),
        "recipient_city": _text(recipient.get("city"), "Recipient city", 60),
        "recipient_state": _text(recipient.get("state"), "Recipient state", 30),
        "recipient_country": _text(recipient.get("country"), "Recipient country", 40),
        "recipient_zip": _text(recipient.get("zip"), "Recipient ZIP", 20),
        "account_number": _text(recipient.get("account_number"), "Account number", 40),
    }
    if not recipient_values["recipient_street"]:
        warnings.append("Recipient street address is blank.")
    for semantic, value in recipient_values.items():
        _put_copies(values, FIELD_MAP_MISC, semantic, value)
    for semantic, value in values_map.items():
        _put_copies(values, FIELD_MAP_MISC, semantic, value)
    _put_correction_flags(values, FIELD_MAP_MISC, corrected, void)
    warnings = warnings + [
        COPY_A_NOTE,
        "The corrected or void checkbox is filled only when you set that typed flag; check it "
        "against the official 1099 instructions before filing." if (corrected or void) else
        "Neither the corrected nor the void checkbox was set.",
        "Only the 1099-MISC boxes you typed are filled; every other box is left blank.",
        NOT_SAVED,
    ]
    return values, warnings


def fill_misc_pdf(form_info, year, recipient, boxes, output, *, state=None, corrected=False,
                  void=False, folder=None):
    """Write a filled copy of the official Form 1099-MISC to output. Returns the output Path."""
    values, warnings = fields_misc(form_info, year, recipient, boxes, state,
                                   corrected=corrected, void=void)
    return _fill_copies("1099msc", values, output, folder)


def fields_w9(typed):
    """Semantic values for the official Form W-9 (Rev. March 2024). Signature left blank."""
    if not isinstance(typed, dict):
        raise Irs1099Error("W-9 fields must be a mapping.")
    unknown = sorted(set(typed) - set(W9_TYPED_KEYS))
    if unknown:
        raise Irs1099Error(f"Unknown W-9 field(s): {', '.join(unknown)}.")
    warnings = ["Signature and date are left blank. The person signing must sign and date the "
                "form.", "The TIN, name and address typed here are not saved by Aera."]
    values = {}
    _put(values, None, "name1", _text(typed.get("name1"), "Line 1 name", 120, required=True),
         FIELD_MAP_W9)
    for key, semantic, limit in (("name2", "name2", 120), ("address", "address", 120),
                                 ("city_state_zip", "city_state_zip", 120),
                                 ("requester", "requester", 200),
                                 ("account_numbers", "account_numbers", 120)):
        _put(values, None, semantic, _text(typed.get(key), key.replace("_", " "), limit),
             FIELD_MAP_W9)
    classification = typed.get("classification")
    if classification is not None and classification != "":
        if not isinstance(classification, str) or classification.strip() not in W9_CLASSIFICATIONS:
            raise Irs1099Error("Classification must be one of: "
                               + ", ".join(W9_CLASSIFICATIONS) + ".")
        choice = classification.strip()
        values[FIELD_MAP_W9[choice]] = W9_CHECKBOX_VALUE[choice]
    else:
        choice = None
        warnings.append("No federal tax classification box was chosen.")
    llc_code = typed.get("llc_code")
    if llc_code not in (None, ""):
        if choice != "llc":
            raise Irs1099Error("The LLC tax classification code (C, S or P) is only used when "
                               "the LLC box is chosen.")
        if not isinstance(llc_code, str) or llc_code.strip().upper() not in ("C", "S", "P"):
            raise Irs1099Error("LLC tax classification code must be C, S or P.")
        values[FIELD_MAP_W9["llc_code"]] = llc_code.strip().upper()
    elif choice == "llc":
        warnings.append("LLC is checked but no classification code (C, S or P) was typed.")
    other_text = typed.get("other_text")
    if other_text not in (None, ""):
        if choice != "other":
            raise Irs1099Error("Other description text is only used when the Other box is chosen.")
        values[FIELD_MAP_W9["other_text"]] = _text(other_text, "Other description", 100)
    elif choice == "other":
        warnings.append("Other is checked but no description was typed.")
    for key, limit in (("exempt_code", 4), ("fatca_code", 4)):
        text = _text(typed.get(key), key.replace("_", " "), limit)
        if text:
            values[FIELD_MAP_W9[key]] = text
            warnings.append("Check the exempt payee or FATCA code against the W-9 instructions.")
    foreign = typed.get("foreign_partners", False)
    if not isinstance(foreign, bool):
        raise Irs1099Error("foreign_partners must be true or false.")
    if foreign:
        allowed = choice in ("partnership", "trust_estate") or (
            choice == "llc" and str(llc_code or "").strip().upper() == "P")
        if not allowed:
            raise Irs1099Error("Box 3b (foreign partners/owners) applies only to Partnership, "
                               "Trust/estate, or LLC with classification code P.")
        values[FIELD_MAP_W9["foreign_partners"]] = "/1"
    ssn = typed.get("ssn")
    ein = typed.get("ein")
    if ssn not in (None, "") and ein not in (None, ""):
        raise Irs1099Error("Type either an SSN or an EIN, not both.")
    if ssn not in (None, ""):
        digits = _tin(ssn, "SSN", required=True).replace("-", "").replace(" ", "")
        values[FIELD_MAP_W9["ssn_1"]] = digits[:3]
        values[FIELD_MAP_W9["ssn_2"]] = digits[3:5]
        values[FIELD_MAP_W9["ssn_3"]] = digits[5:]
    elif ein not in (None, ""):
        digits = _tin(ein, "EIN", required=True).replace("-", "").replace(" ", "")
        values[FIELD_MAP_W9["ein_1"]] = digits[:2]
        values[FIELD_MAP_W9["ein_2"]] = digits[2:]
    else:
        warnings.append("No TIN (SSN or EIN) was typed; Part I is blank.")
    return values, warnings


def fill_w9_pdf(typed, output, *, folder=None):
    """Write a filled copy of the official Form W-9 to output using irs_forms.fill_form."""
    values, warnings = fields_w9(typed)
    return irs_forms.fill_form("w9", values, output, folder=folder)


def _full_name(annotation):
    parts = []
    current = annotation
    for _ in range(10):
        if current is None:
            break
        tag = current.get("/T")
        if tag:
            parts.append(str(tag))
        parent = current.get("/Parent")
        current = parent.get_object() if parent is not None else None
    return ".".join(reversed(parts))


def _checked_path(key, folder=None):
    """Official PDF path for a 1099, after checking the revision text on any page.

    The 1099 PDFs start with an instructions page, so irs_forms.check_form (which reads only page
    1) refuses them. This check reads all pages for the same revision marker.
    """
    path = irs_forms.form_path(key, folder)
    marker = "Form 1099-NEC (Rev. December 2026)" if key == "1099nec" \
        else "Form 1099-MISC (Rev. December 2026)"
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise Irs1099Error("pypdf is required to fill official form PDFs.") from error
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(str(path))
        text = " ".join(" ".join((page.extract_text() or "") for page in reader.pages).split())
    except Exception as error:
        raise IrsFormError(f"The official form PDF at {path} cannot be read: {error}") from None
    if marker not in text:
        raise IrsFormError(
            f"The PDF at {path} is not the supported {irs_forms.FORMS[key][2]} on irs.gov. Aera "
            "did not fill it because the boxes may have changed. Delete the cached file to fetch "
            "the current official form; if the IRS changed the form, a new Aera version is needed.")
    return path


def _fill_copies(key, values, output, folder=None):
    """Fill one 1099 copy per page (short widget names repeat across copies)."""
    if not isinstance(values, dict):
        raise Irs1099Error("Field values must be a mapping.")
    path = _checked_path(key, folder)
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as error:
        raise Irs1099Error("pypdf is required to fill official form PDFs.") from error
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        available = PdfReader(str(path)).get_fields() or {}
    except Exception as error:
        raise IrsFormError(f"The official form PDF at {path} cannot be read: {error}") from None
    clean = {}
    for name, value in values.items():
        if name.startswith("topmostSubform[0].CopyA[0]."):
            raise Irs1099Error("Copy A must stay blank; refusing to fill an IRS filing copy.")
        field = available.get(name)
        if field is None or field.get("/FT") not in ("/Tx", "/Btn", "/Ch"):
            raise Irs1099Error(f"Field {name!r} is not on the supported {irs_forms.FORMS[key][2]}. "
                               "Nothing was filled.")
        if value is None or value == "":
            continue
        text = str(value)
        if field.get("/FT") == "/Btn":
            states = [str(state) for state in (field.get("/_States_") or [])]
            if text not in states:
                raise Irs1099Error(f"Value {text!r} is not allowed for checkbox {name!r} "
                                   f"(allowed: {', '.join(states)}).")
        clean[name] = text
    target = Path(output)
    try:
        writer = PdfWriter(clone_from=str(path))
        for page in writer.pages:
            page_fields = {}
            for annot in page.get("/Annots") or []:
                annotation = annot.get_object()
                if annotation.get("/Subtype") != "/Widget":
                    continue
                value = clean.get(_full_name(annotation))
                if value is None:
                    continue
                short = str(annotation.get("/T") or "")
                if not short:
                    raise Irs1099Error("A form field has no short widget name.")
                if short in page_fields and page_fields[short] != value:
                    raise Irs1099Error(f"Two fields share the short name {short!r} on one page.")
                page_fields[short] = value
            if page_fields:
                writer.update_page_form_field_values(page, page_fields, auto_regenerate=False)
        writer.set_need_appearances_writer(True)
        handle, temp_name = tempfile.mkstemp(
            prefix="aera-form-", suffix=".pdf",
            dir=str(target.parent if target.parent.is_dir() else "."))
        os.close(handle)
        temp = Path(temp_name)
        try:
            with temp.open("wb") as stream:
                writer.write(stream)
            written = PdfReader(str(temp)).get_fields() or {}
            for name, text in clean.items():
                field = written.get(name) or {}
                got = str(field.get("/V")) if field.get("/V") is not None else ""
                if field.get("/FT") == "/Btn":
                    if got != text:
                        raise Irs1099Error(f"Checkbox {name!r} did not keep its value in the "
                                           "filled PDF.")
                elif got.lstrip("/") != text:
                    raise Irs1099Error(f"Field {name!r} did not keep its value in the filled PDF.")
            target.parent.mkdir(parents=True, exist_ok=True)
            temp.replace(target)
        finally:
            if temp.exists():
                temp.unlink()
    except (Irs1099Error, IrsFormError):
        raise
    except OSError as error:
        raise Irs1099Error(f"The filled PDF could not be written to {target}: {error}") from None
    return target

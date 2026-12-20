"""Tests for filling the official Forms 1099-NEC, 1099-MISC and W-9 PDFs.

Pure tests check the field maps and field values without any PDF or network. Integration tests
fill the official PDFs when a copy is cached in AERA_IRS_FORM_DIR or /tmp/irs, or can be
downloaded; they skip when the official form is not available.
"""
import logging
from decimal import Decimal
from pathlib import Path

import pytest

from aera import irs_form_1099 as forms
from aera import irs_forms
from aera.irs_form_1099 import Irs1099Error
from aera.irs_forms import IrsFormError


FORM_INFO = {
    "employer_name": "Acme LLC",
    "employer_address": "1 Main St, Austin TX 78701",
    "employer_ein": "12-3456789",
}
ROW = {"party_id": "v1", "name": "Jane Vendor", "address": "5 Oak Rd, Austin TX", "box_1a": Decimal("1250.00")}
RECIPIENT_NEC = {
    "tin": "98-7654321", "street": "5 Oak Rd", "city": "Austin", "state": "TX", "zip": "78701",
    "account_number": "V-1",
}
RECIPIENT_MISC = {
    "name": "Bob Landlord", "tin": "11-2233445", "street": "9 Pine St", "city": "Denver",
    "state": "CO", "zip": "80202",
}


def assert_no_copy_a(mapping):
    assert mapping
    for name, value in mapping.items():
        assert "CopyA" not in name
        assert "CopyA" not in str(value)


# ---------------------------------------------------------------- field maps (no PDF needed)

def test_field_maps_have_the_expected_shape():
    assert len(forms.FIELD_MAP_NEC) == 104
    assert len(forms.FIELD_MAP_MISC) == 133
    assert len(forms.FIELD_MAP_W9) == 23
    assert_no_copy_a(forms.FIELD_MAP_NEC)
    assert_no_copy_a(forms.FIELD_MAP_MISC)
    for copy in forms.COPIES_FILLED:
        for semantic in ("calendar_year", "payer_name", "payer_tin", "recipient_name",
                         "recipient_tin", "account_number"):
            assert f"{copy}.{semantic}" in forms.FIELD_MAP_NEC
            assert f"{copy}.{semantic}" in forms.FIELD_MAP_MISC
    for semantic in ("box_1a", "box_1b", "box_1c_code_1", "box_1c_code_2", "box_1d", "box_3", "box_4",
                     "box_5_row_1", "box_5_row_2", "box_6_row_1", "box_6_row_2", "box_7_row_1",
                     "box_7_row_2"):
        assert f"CopyB.{semantic}" in forms.FIELD_MAP_NEC
    for semantic in ("box_1", "box_2", "box_3", "box_4", "box_5", "box_6", "box_8", "box_9",
                     "box_10", "box_11", "box_12", "box_13a", "box_13b_code_1",
                     "box_13b_code_2", "box_14", "box_15", "box_16_row_1", "box_16_row_2",
                     "box_17_row_1", "box_17_row_2", "box_18_row_1", "box_18_row_2"):
        assert f"CopyB.{semantic}" in forms.FIELD_MAP_MISC
    assert "CopyB.box_7_checkbox" in forms.FIELD_MAP_MISC
    for semantic in ("name1", "name2", "individual", "c_corp", "s_corp", "partnership",
                     "trust_estate", "llc", "other", "llc_code", "other_text", "exempt_code",
                     "fatca_code", "address", "city_state_zip", "requester", "account_numbers",
                     "ssn_1", "ssn_2", "ssn_3", "ein_1", "ein_2", "foreign_partners"):
        assert semantic in forms.FIELD_MAP_W9
    assert len(set(forms.FIELD_MAP_NEC.values())) == len(forms.FIELD_MAP_NEC)
    assert len(set(forms.FIELD_MAP_MISC.values())) == len(forms.FIELD_MAP_MISC)
    assert len(set(forms.FIELD_MAP_W9.values())) == len(forms.FIELD_MAP_W9)


# ---------------------------------------------------------------- 1099-NEC field values

def test_nec_fields_fill_box_1a_payer_recipient_and_state_copies():
    state = {
        "row_1": {"state_tax_withheld": "10.00", "payer_state_no": "TX-123", "state_income": "1200"},
        "row_2": {"state_tax_withheld": "0", "payer_state_no": "OK-9", "state_income": "100.5"},
    }
    values, warnings = forms.fields_nec(ROW, FORM_INFO, 2026, RECIPIENT_NEC, state)
    assert_no_copy_a(values)
    for copy in forms.COPIES_FILLED:
        assert values[forms.FIELD_MAP_NEC[f"{copy}.calendar_year"]] == "2026"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.box_1a"]] == "1250.00"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.payer_name"]] == "Acme LLC"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.payer_tin"]] == "12-3456789"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.recipient_name"]] == "Jane Vendor"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.recipient_tin"]] == "98-7654321"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.recipient_street"]] == "5 Oak Rd"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.recipient_city"]] == "Austin"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.recipient_state"]] == "TX"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.recipient_zip"]] == "78701"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.account_number"]] == "V-1"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.box_5_row_1"]] == "10.00"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.box_6_row_1"]] == "TX-123"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.box_7_row_1"]] == "1200.00"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.box_5_row_2"]] == "0.00"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.box_6_row_2"]] == "OK-9"
        assert values[forms.FIELD_MAP_NEC[f"{copy}.box_7_row_2"]] == "100.50"
    assert not any(k.endswith(("box_1b", "box_1c_code_1", "box_1c_code_2", "box_1d", "box_3",
                               "box_4", "box_2_checkbox")) for k in values)
    joined = " ".join(warnings)
    assert "Copy A" in joined and "not scannable" in joined
    assert "not tracked" in joined
    assert "State boxes 5 to 7" in joined
    assert "not saved" in joined


def test_nec_fields_without_typed_recipient_use_saved_address_and_warn():
    values, warnings = forms.fields_nec(ROW, FORM_INFO, 2026)
    for copy in forms.COPIES_FILLED:
        assert values[forms.FIELD_MAP_NEC[f"{copy}.recipient_street"]] == "5 Oak Rd, Austin TX"
        assert forms.FIELD_MAP_NEC[f"{copy}.recipient_tin"] not in values
    joined = " ".join(warnings)
    assert "one block" in joined
    assert "Recipient TIN is blank" in joined
    assert "State boxes 5 to 7" in joined
    assert not any(k.endswith("box_5_row_1") for k in values)


def test_nec_typed_street_overrides_saved_address_without_address_warning():
    recipient = {"tin": "98-7654321", "street": "7 New St", "apt": "2B"}
    values, warnings = forms.fields_nec(ROW, FORM_INFO, "2026", recipient)
    assert values[forms.FIELD_MAP_NEC["CopyB.recipient_street"]] == "7 New St"
    assert values[forms.FIELD_MAP_NEC["CopyB.recipient_apt"]] == "2B"
    assert not any("saved vendor address" in w for w in warnings)


@pytest.mark.parametrize("kwargs, message", [
    ({"year": 2025}, "Only tax year 2026"),
    ({"year": True}, "Year must be a whole number"),
    ({"form_info": {"employer_name": "Acme"}}, "Employer EIN is required"),
    ({"form_info": {"employer_ein": "12-3456789"}}, "Employer name is required"),
    ({"form_info": {**FORM_INFO, "employer_ein": "12345"}}, "9 digits"),
    ({"recipient": {"tin": "12345"}}, "Recipient TIN must have 9 digits"),
    ({"recipient": {"tin": "98-7654321", "bogus": "x"}}, "Unknown recipient field"),
    ({"recipient": {"street": "x" * 101}}, "at most 100 characters"),
    ({"state": {"row_1": {"state_tax_withheld": "-1"}}}, "zero or more"),
    ({"state": {"row_1": {"nope": "1"}}}, "Unknown row_1 field"),
    ({"state": {"row_9": {}}}, "Unknown state field"),
    ({"state": {"row_1": {"payer_state_no": 5}}}, "must be text"),
])
def test_nec_refusals(kwargs, message):
    call = {"row": ROW, "form_info": FORM_INFO, "year": 2026}
    call.update(kwargs)
    with pytest.raises(Irs1099Error) as error:
        forms.fields_nec(call["row"], call["form_info"], call["year"],
                         call.get("recipient"), call.get("state"))
    assert message in str(error.value)


def test_nec_refuses_bad_row_amount_and_name():
    with pytest.raises(Irs1099Error):
        forms.fields_nec({**ROW, "box_1a": "-5"}, FORM_INFO, 2026)
    with pytest.raises(Irs1099Error):
        forms.fields_nec({**ROW, "box_1a": "not money"}, FORM_INFO, 2026)
    with pytest.raises(Irs1099Error):
        forms.fields_nec({**ROW, "name": "  "}, FORM_INFO, 2026)
    with pytest.raises(Irs1099Error):
        forms.fields_nec("not a row", FORM_INFO, 2026)
    with pytest.raises(Irs1099Error):
        forms.fields_nec(ROW, None, 2026)


# ---------------------------------------------------------------- 1099-MISC field values

def test_misc_fields_map_typed_boxes_ttoc_and_state_rows():
    boxes = {"1": "2400", "4": "0.00", "13b": "11-3021, 11-3029", "16": "5.00", "17": "CO-9",
             "18": "2200"}
    state = {"row_2": {"state_tax_withheld": "2.5", "payer_state_no": "WY-4", "state_income": "90"}}
    values, warnings = forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, boxes, state)
    assert_no_copy_a(values)
    for copy in forms.COPIES_FILLED:
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_1"]] == "2400.00"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_4"]] == "0.00"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_13b_code_1"]] == "11-3021"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_13b_code_2"]] == "11-3029"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_16_row_1"]] == "5.00"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_17_row_1"]] == "CO-9"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_18_row_1"]] == "2200.00"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_16_row_2"]] == "2.50"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_17_row_2"]] == "WY-4"
        assert values[forms.FIELD_MAP_MISC[f"{copy}.box_18_row_2"]] == "90.00"
    semantic_suffixes = {k.split(".", 1)[1] for k in values if k.startswith("CopyB.")}
    assert semantic_suffixes <= {
        "calendar_year", "payer_name", "payer_street", "payer_tin", "recipient_name",
        "recipient_tin", "recipient_street", "recipient_apt", "recipient_city",
        "recipient_state", "recipient_country", "recipient_zip", "account_number",
        "box_1", "box_4", "box_13b_code_1", "box_13b_code_2", "box_16_row_1", "box_17_row_1",
        "box_18_row_1", "box_16_row_2", "box_17_row_2", "box_18_row_2"}
    for absent in ("box_2", "box_3", "box_5", "box_6", "box_7_checkbox", "box_8", "box_9",
                   "box_10", "box_11", "box_12", "box_13a", "box_14", "box_15"):
        assert absent not in semantic_suffixes
    joined = " ".join(warnings)
    assert "Copy A" in joined
    assert "Only the 1099-MISC boxes you typed" in joined
    assert "not saved" in joined


def test_misc_box7_is_a_checkbox_and_zero_leaves_it_blank():
    values, warnings = forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, {"1": "10", "7": "100"})
    assert values[forms.FIELD_MAP_MISC["CopyB.box_7_checkbox"]] == "/1"
    assert any("Box 7 is a checkbox" in w and "checked" in w for w in warnings)
    values, warnings = forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, {"1": "10", "7": "0"})
    assert forms.FIELD_MAP_MISC["CopyB.box_7_checkbox"] not in values
    assert any("left it blank" in w for w in warnings)
    with pytest.raises(Irs1099Error) as error:
        forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, {"7": "5"})
    assert "at least one" in str(error.value)


def test_misc_ttoc_one_code_leaves_second_cell_empty():
    values, _ = forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, {"13b": "11-3021"})
    assert values[forms.FIELD_MAP_MISC["CopyB.box_13b_code_1"]] == "11-3021"
    assert forms.FIELD_MAP_MISC["CopyB.box_13b_code_2"] not in values


@pytest.mark.parametrize("kwargs, message", [
    ({"year": 2025}, "Only tax year 2026"),
    ({"recipient": {"street": "x"}}, "Recipient name is required"),
    ({"recipient": {**RECIPIENT_MISC, "bad": "x"}}, "Unknown recipient field"),
    ({"recipient": {**RECIPIENT_MISC, "tin": "123"}}, "9 digits"),
    ({"boxes": {}}, "at least one 1099-MISC box"),
    ({"boxes": {"1": "-2"}}, "zero or positive"),
    ({"boxes": {"99": "1"}}, "Unknown 1099-MISC box"),
    ({"boxes": {"13b": "A B C"}}, "at most two codes"),
    ({"boxes": {"13b": "x" * 21}}, "at most 20 characters"),
    ({"boxes": {"1": "5"}, "state": {"row_1": {"state_tax_withheld": "1"}}}, "Only state row_2"),
    ({"boxes": {"1": "5"}, "state": {"row_2": {"bad": "1"}}}, "Unknown row_2 field"),
])
def test_misc_refusals(kwargs, message):
    call = {"recipient": RECIPIENT_MISC, "boxes": {"1": "10"}, "year": 2026}
    call.update(kwargs)
    with pytest.raises(Irs1099Error) as error:
        forms.fields_misc(FORM_INFO, call["year"], call["recipient"], call["boxes"],
                          call.get("state"))
    assert message in str(error.value)


def test_misc_refuses_bad_form_info_and_boxes_type():
    with pytest.raises(Irs1099Error):
        forms.fields_misc({"employer_name": "Acme", "employer_ein": "bad"}, 2026,
                          RECIPIENT_MISC, {"1": "10"})
    with pytest.raises(Irs1099Error):
        forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, ["1"])
    with pytest.raises(Irs1099Error):
        forms.fields_misc(FORM_INFO, 2026, None, {"1": "10"})


# ---------------------------------------------------------------- W-9 field values

def test_w9_llc_with_ein_splits_tin_into_ein_boxes():
    typed = {
        "name1": "Acme LLC", "name2": "Acme", "classification": "llc", "llc_code": "s",
        "address": "1 Main St", "city_state_zip": "Austin TX 78701", "requester": "Requester Co",
        "account_numbers": "A-1", "ein": "12-3456789",
    }
    values, warnings = forms.fields_w9(typed)
    assert values[forms.FIELD_MAP_W9["name1"]] == "Acme LLC"
    assert values[forms.FIELD_MAP_W9["name2"]] == "Acme"
    assert values[forms.FIELD_MAP_W9["llc"]] == "/6"
    assert values[forms.FIELD_MAP_W9["llc_code"]] == "S"
    assert values[forms.FIELD_MAP_W9["address"]] == "1 Main St"
    assert values[forms.FIELD_MAP_W9["city_state_zip"]] == "Austin TX 78701"
    assert values[forms.FIELD_MAP_W9["requester"]] == "Requester Co"
    assert values[forms.FIELD_MAP_W9["account_numbers"]] == "A-1"
    assert values[forms.FIELD_MAP_W9["ein_1"]] == "12"
    assert values[forms.FIELD_MAP_W9["ein_2"]] == "3456789"
    assert forms.FIELD_MAP_W9["ssn_1"] not in values
    for other in ("individual", "c_corp", "s_corp", "partnership", "trust_estate", "other",
                  "foreign_partners"):
        assert forms.FIELD_MAP_W9[other] not in values
    assert any("Signature and date are left blank" in w for w in warnings)
    assert any("not saved" in w for w in warnings)


def test_w9_ssn_split_and_checkbox_values():
    values, _ = forms.fields_w9({"name1": "Jane Doe", "classification": "individual",
                                 "ssn": "123-45-6789"})
    assert values[forms.FIELD_MAP_W9["individual"]] == "/1"
    assert (values[forms.FIELD_MAP_W9["ssn_1"]], values[forms.FIELD_MAP_W9["ssn_2"]],
            values[forms.FIELD_MAP_W9["ssn_3"]]) == ("123", "45", "6789")
    assert forms.FIELD_MAP_W9["ein_1"] not in values
    for choice, state in (("c_corp", "/2"), ("s_corp", "/3"), ("partnership", "/4"),
                          ("trust_estate", "/5"), ("other", "/7")):
        typed = {"name1": "X", "classification": choice}
        if choice == "other":
            typed["other_text"] = "Disregarded entity"
        mapped, _ = forms.fields_w9(typed)
        assert mapped[forms.FIELD_MAP_W9[choice]] == state
    assert forms.fields_w9({"name1": "X", "classification": "other",
                            "other_text": "Disregarded entity"})[0][forms.FIELD_MAP_W9["other_text"]] == "Disregarded entity"


def test_w9_foreign_partners_and_codes():
    values, _ = forms.fields_w9({"name1": "P", "classification": "partnership",
                                 "foreign_partners": True, "exempt_code": "5", "fatca_code": "A"})
    assert values[forms.FIELD_MAP_W9["foreign_partners"]] == "/1"
    assert values[forms.FIELD_MAP_W9["exempt_code"]] == "5"
    assert values[forms.FIELD_MAP_W9["fatca_code"]] == "A"
    values, _ = forms.fields_w9({"name1": "L", "classification": "llc", "llc_code": "P",
                                 "foreign_partners": True})
    assert values[forms.FIELD_MAP_W9["foreign_partners"]] == "/1"
    values, _ = forms.fields_w9({"name1": "T", "classification": "trust_estate",
                                 "foreign_partners": True})
    assert values[forms.FIELD_MAP_W9["foreign_partners"]] == "/1"


def test_w9_partial_fill_warns_missing_choice_and_tin():
    values, warnings = forms.fields_w9({"name1": "Acme"})
    assert values == {forms.FIELD_MAP_W9["name1"]: "Acme"}
    joined = " ".join(warnings)
    assert "No federal tax classification box" in joined
    assert "No TIN" in joined
    values, warnings = forms.fields_w9({"name1": "Acme", "classification": "llc"})
    assert values[forms.FIELD_MAP_W9["llc"]] == "/6"
    assert any("no classification code" in w for w in warnings)


@pytest.mark.parametrize("typed, message", [
    ({}, "Line 1 name is required"),
    ({"name1": "  "}, "Line 1 name is required"),
    ({"name1": "X", "classification": "bogus"}, "Classification must be one of"),
    ({"name1": "X", "llc_code": "S"}, "only used when the LLC box is chosen"),
    ({"name1": "X", "classification": "llc", "llc_code": "Z"}, "must be C, S or P"),
    ({"name1": "X", "classification": "individual", "other_text": "y"}, "Other description"),
    ({"name1": "X", "classification": "individual", "foreign_partners": True}, "only to Partnership"),
    ({"name1": "X", "classification": "llc", "llc_code": "C", "foreign_partners": True}, "only to Partnership"),
    ({"name1": "X", "ssn": "123456789", "ein": "123456789"}, "not both"),
    ({"name1": "X", "ssn": "12-345"}, "9 digits"),
    ({"name1": "X", "bogus": "1"}, "Unknown W-9 field"),
    ({"name1": "X", "exempt_code": "12345"}, "at most 4 characters"),
    ({"name1": "X", "foreign_partners": "yes"}, "true or false"),
    ({"name1": "X", "name2": 5}, "must be text"),
    ("not a dict", "mapping"),
])
def test_w9_refusals(typed, message):
    with pytest.raises(Irs1099Error) as error:
        forms.fields_w9(typed)
    assert message in str(error.value)


# ---------------------------------------------------------------- official PDF integration

def _folder(tmp_path):
    cached = Path("/tmp/irs")
    return cached if (cached / "f1099nec.pdf").is_file() else tmp_path


def _official(folder, key):
    try:
        return irs_forms.form_path(key, folder)
    except IrsFormError as error:
        pytest.skip(f"official form {key} is not available: {error}")


def test_official_field_maps_exist_in_the_pdfs(tmp_path):
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    folder = _folder(tmp_path)
    for key, field_map in (("1099nec", forms.FIELD_MAP_NEC), ("1099msc", forms.FIELD_MAP_MISC),
                           ("w9", forms.FIELD_MAP_W9)):
        path = _official(folder, key)
        available = PdfReader(str(path)).get_fields() or {}
        missing = [name for name in field_map.values() if name not in available]
        assert missing == []
        for name in field_map.values():
            assert available[name].get("/FT") in ("/Tx", "/Btn", "/Ch")


def test_fill_official_1099_nec_fills_three_copies_and_leaves_copy_a_blank(tmp_path):
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    folder = _folder(tmp_path)
    _official(folder, "1099nec")
    output = tmp_path / "nec.pdf"
    state = {"row_1": {"state_tax_withheld": "10.00", "payer_state_no": "TX-123",
                       "state_income": "1200"}}
    result = forms.fill_nec_pdf(ROW, FORM_INFO, 2026, output, recipient=RECIPIENT_NEC,
                                state=state, folder=folder)
    assert result == output and output.read_bytes().startswith(b"%PDF")
    reader = PdfReader(str(output))
    assert len(reader.pages) == 6
    fields = reader.get_fields() or {}
    for copy in forms.COPIES_FILLED:
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.calendar_year"]]["/V"] == "2026"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.box_1a"]]["/V"] == "1250.00"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.payer_name"]]["/V"] == "Acme LLC"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.payer_tin"]]["/V"] == "12-3456789"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.recipient_name"]]["/V"] == "Jane Vendor"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.recipient_tin"]]["/V"] == "98-7654321"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.recipient_city"]]["/V"] == "Austin"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.account_number"]]["/V"] == "V-1"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.box_5_row_1"]]["/V"] == "10.00"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.box_6_row_1"]]["/V"] == "TX-123"
        assert fields[forms.FIELD_MAP_NEC[f"{copy}.box_7_row_1"]]["/V"] == "1200.00"
        # untracked boxes stay blank
        for semantic in ("box_1b", "box_1c_code_1", "box_1c_code_2", "box_1d", "box_3", "box_4"):
            assert fields[forms.FIELD_MAP_NEC[f"{copy}.{semantic}"]].get("/V") is None
    copy_a = "topmostSubform[0].CopyA[0].RightCol[0].f1_20[0]"
    assert copy_a in fields and fields[copy_a].get("/V") is None
    assert fields["topmostSubform[0].CopyA[0].LeftCol[0].f1_12[0]"].get("/V") is None


def test_fill_official_1099_misc_fills_boxes_and_checkbox(tmp_path):
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    folder = _folder(tmp_path)
    _official(folder, "1099msc")
    output = tmp_path / "msc.pdf"
    boxes = {"1": "2400", "13b": "11-3021 11-3029", "7": "1", "16": "5.00", "17": "CO-9",
             "18": "2200"}
    result = forms.fill_misc_pdf(FORM_INFO, 2026, RECIPIENT_MISC, boxes, output, folder=folder)
    assert result == output and output.read_bytes().startswith(b"%PDF")
    reader = PdfReader(str(output))
    assert len(reader.pages) == 6
    fields = reader.get_fields() or {}
    for copy in forms.COPIES_FILLED:
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_1"]]["/V"] == "2400.00"
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_13b_code_1"]]["/V"] == "11-3021"
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_13b_code_2"]]["/V"] == "11-3029"
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_16_row_1"]]["/V"] == "5.00"
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_17_row_1"]]["/V"] == "CO-9"
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_18_row_1"]]["/V"] == "2200.00"
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_2"]].get("/V") is None
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_17_row_2"]].get("/V") is None
    for copy in ("Copy1", "CopyB"):
        assert fields[forms.FIELD_MAP_MISC[f"{copy}.box_7_checkbox"]]["/V"] == "/1"
    copy_a = "topmostSubform[0].CopyA[0].RightColumn[0].f1_20[0]"
    assert fields[copy_a].get("/V") is None


def test_fill_official_w9_fills_fields_and_checkbox(tmp_path):
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    folder = _folder(tmp_path)
    _official(folder, "w9")
    output = tmp_path / "w9.pdf"
    typed = {"name1": "Acme LLC", "classification": "partnership", "address": "1 Main St",
             "city_state_zip": "Austin TX 78701", "requester": "Requester Co", "ein": "12-3456789",
             "account_numbers": "A-1", "foreign_partners": True}
    result = forms.fill_w9_pdf(typed, output, folder=folder)
    assert result == output and output.read_bytes().startswith(b"%PDF")
    fields = PdfReader(str(output)).get_fields() or {}
    assert fields[forms.FIELD_MAP_W9["name1"]]["/V"] == "Acme LLC"
    assert fields[forms.FIELD_MAP_W9["partnership"]]["/V"] == "/4"
    assert fields[forms.FIELD_MAP_W9["foreign_partners"]]["/V"] == "/1"
    assert fields[forms.FIELD_MAP_W9["ein_1"]]["/V"] == "12"
    assert fields[forms.FIELD_MAP_W9["ein_2"]]["/V"] == "3456789"
    assert fields[forms.FIELD_MAP_W9["address"]]["/V"] == "1 Main St"
    assert fields[forms.FIELD_MAP_W9["requester"]]["/V"] == "Requester Co"
    assert fields[forms.FIELD_MAP_W9["individual"]].get("/V") in (None, "/Off")
    assert fields[forms.FIELD_MAP_W9["ssn_1"]].get("/V") is None


def test_wrong_cached_pdf_is_refused_before_filling(tmp_path):
    from pypdf import PdfWriter
    folder = tmp_path / "cache"
    folder.mkdir()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with (folder / "f1099nec.pdf").open("wb") as stream:
        writer.write(stream)
    with pytest.raises(IrsFormError) as error:
        forms.fill_nec_pdf(ROW, FORM_INFO, 2026, tmp_path / "out.pdf", folder=folder)
    assert "not the supported" in str(error.value)
    assert not (tmp_path / "out.pdf").exists()


def test_copy_a_field_is_refused_before_fill(tmp_path):
    from pypdf import PdfWriter
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    folder = _folder(tmp_path)
    _official(folder, "1099nec")
    with pytest.raises(Irs1099Error) as error:
        forms._fill_copies("1099nec", {"topmostSubform[0].CopyA[0].RightCol[0].f1_20[0]": "1.00"},
                           tmp_path / "out.pdf", folder)
    assert "Copy A must stay blank" in str(error.value)
    assert not (tmp_path / "out.pdf").exists()


# ---------------------------------------------------------------- corrected and void flags

def _checkbox_keys(field_map, suffix):
    return [name for semantic, name in field_map.items() if semantic.endswith("." + suffix)]


def test_nec_corrected_and_void_flags_fill_existing_checkboxes_only():
    values, warnings = forms.fields_nec(ROW, FORM_INFO, 2026, corrected=True)
    for copy in forms.COPIES_FILLED:
        assert values[forms.FIELD_MAP_NEC[f"{copy}.corrected"]] == "/1"
    for key in _checkbox_keys(forms.FIELD_MAP_NEC, "void"):
        assert key not in values
    assert any("corrected or void checkbox" in w for w in warnings)
    values, warnings = forms.fields_nec(ROW, FORM_INFO, 2026, void=True)
    void_keys = _checkbox_keys(forms.FIELD_MAP_NEC, "void")
    assert void_keys
    for key in void_keys:
        assert values[key] == "/1"
    for key in _checkbox_keys(forms.FIELD_MAP_NEC, "corrected"):
        assert key not in values
    values, warnings = forms.fields_nec(ROW, FORM_INFO, 2026)
    assert not any(k.endswith((".corrected", ".void")) for k in values)
    assert any("Neither the corrected nor the void" in w for w in warnings)


def test_misc_corrected_and_void_flags_fill_existing_checkboxes_only():
    values, _ = forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, {"1": "10"}, corrected=True)
    for copy in forms.COPIES_FILLED:
        assert values[forms.FIELD_MAP_MISC[f"{copy}.corrected"]] == "/1"
    for key in _checkbox_keys(forms.FIELD_MAP_MISC, "void"):
        assert key not in values
    values, _ = forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, {"1": "10"}, void=True)
    void_keys = _checkbox_keys(forms.FIELD_MAP_MISC, "void")
    assert void_keys
    for key in void_keys:
        assert values[key] == "/1"
    for key in _checkbox_keys(forms.FIELD_MAP_MISC, "corrected"):
        assert key not in values


@pytest.mark.parametrize("kwargs", [
    {"corrected": True, "void": True},
    {"corrected": "yes"},
    {"void": 1},
])
def test_correction_flags_refuse_both_or_non_boolean(kwargs):
    with pytest.raises(Irs1099Error):
        forms.fields_nec(ROW, FORM_INFO, 2026, **kwargs)
    with pytest.raises(Irs1099Error):
        forms.fields_misc(FORM_INFO, 2026, RECIPIENT_MISC, {"1": "10"}, **kwargs)

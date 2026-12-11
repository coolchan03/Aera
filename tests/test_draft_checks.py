"""DRAFT M18.01 / M18.02: checks and positive pay. Expected values written out in the tests."""

from decimal import Decimal as D

import pytest

from app.services.drafts import checks as C


def test_amount_in_words_hand_written():
    assert C.amount_in_words(D("1657.50")) == "One thousand six hundred fifty-seven and 50/100 dollars"
    assert C.amount_in_words(D("0.07")) == "Zero and 07/100 dollars"
    assert C.amount_in_words(D("20")) == "Twenty and 00/100 dollars"
    assert C.amount_in_words(D("100000.01")) == "One hundred thousand and 01/100 dollars"


def test_an_amount_out_of_range_is_refused():
    with pytest.raises(ValueError):
        C.amount_in_words(D("-1"))


def test_overlapping_layout_fields_are_reported():
    fields = [{"name": "payee", "x": 0.5, "y": 1.0, "w": 3.0, "h": 0.3},
              {"name": "amount", "x": 3.0, "y": 1.1, "w": 1.0, "h": 0.3},   # overlaps payee
              {"name": "date", "x": 5.0, "y": 0.2, "w": 1.0, "h": 0.3}]
    assert C.layout_problems(fields) == ["payee overlaps amount"]


def test_numbers_run_in_sequence_and_a_void_keeps_its_number():
    seq = C.CheckSequence("Operating", 1001)
    a = seq.issue("Supply Co", D("100.00"), "2026-03-01")
    b = seq.issue("Staff", D("1657.50"), "2026-03-02")
    seq.void(a["number"], "Reviewer A")
    c = seq.issue("Rent", D("50.00"), "2026-03-03")
    assert (a["number"], b["number"], c["number"]) == (1001, 1002, 1003)
    assert seq.checks[1001]["status"] == "void"


def test_a_reprint_is_recorded_and_does_not_change_the_check():
    seq = C.CheckSequence("Operating", 1)
    seq.issue("Supply Co", D("100.00"), "2026-03-01")
    seq.reprint(1, "Clerk B", "jammed in printer")
    assert seq.checks[1]["amount"] == D("100.00") and seq.reprints == [{"number": 1, "by": "Clerk B", "reason": "jammed in printer"}]


def test_positive_pay_finds_both_ways_and_amount_changes():
    issued = [{"number": 1001, "amount": "100.00"}, {"number": 1002, "amount": "200.00"},
              {"number": 1003, "amount": "50.00", "status": "void"}]
    presented = [{"number": 1001, "amount": "100.00"}, {"number": 1002, "amount": "250.00"},
                 {"number": 1009, "amount": "9.00"}]
    res = C.positive_pay(issued, presented)
    assert res["not_presented"] == []
    assert res["amount_mismatch"] == [1002]
    assert res["unissued_presented"] == [1009]
    assert res["clean"] is False

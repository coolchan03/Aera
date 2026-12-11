"""DRAFT M20.02: ATB, transactions, mappings and split provenance tie to the source.

Transaction T1 (balanced): Dr 6300 100.00 / Cr 1000 100.00, source S1.
Transaction T2 (balanced): Dr 6300 25.50 / Cr 1000 25.50, source S2.
ATB: 6300 = 125.50 (Dr), 1000 = -125.50.
"""

from decimal import Decimal as D

from app.services.drafts import taxora_packet as TP

ACCTS = {"6300", "1000", "5300"}
TX = [
    {"id": "T1", "splits": [{"account": "6300", "amount": "100.00", "source_id": "S1"},
                             {"account": "1000", "amount": "-100.00", "source_id": "S1"}]},
    {"id": "T2", "splits": [{"account": "6300", "amount": "25.50", "source_id": "S2"},
                             {"account": "1000", "amount": "-25.50", "source_id": "S2"}]},
]


def test_a_tied_atb_transactions_and_mappings_pass():
    res = TP.tie_out({"6300": D("125.50"), "1000": D("-125.50")}, TX, {"5300": "6300"}, ACCTS)
    assert res == {"ok": True, "problems": []}


def test_an_atb_figure_that_does_not_sum_from_its_transactions_is_named():
    res = TP.tie_out({"6300": D("120.00"), "1000": D("-125.50")}, TX, {}, ACCTS)
    assert any("ATB 6300" in p for p in res["problems"])


def test_a_split_without_provenance_a_missing_account_and_an_unbalanced_entry_are_named():
    bad_tx = [{"id": "T3", "splits": [{"account": "6300", "amount": "10.00", "source_id": None},
                                      {"account": "1000", "amount": "-9.00", "source_id": "S3"}]}]
    res = TP.tie_out({"6300": D("10.00"), "1000": D("-9.00"), "9999": D("0")}, bad_tx, {"5300": "8888"}, ACCTS)
    assert any("no source link" in p for p in res["problems"])
    assert any("does not balance" in p for p in res["problems"])
    assert any("9999" in p and "not in the ledger" in p for p in res["problems"])
    assert any("8888" in p for p in res["problems"])

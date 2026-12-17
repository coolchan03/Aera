from decimal import Decimal

from aera.dashboard import dashboard_summary, postings_to_splits

TYPES = {"BANK": "ASSET", "INCOME": "INCOME", "RENT": "EXPENSE"}


def posting(cid, day, desc, splits):
    return {"command_id": cid, "posted_on": day, "description": desc,
            "splits": [[acct, str(value)] for acct, value in splits]}


def test_no_postings_reports_no_data_not_zeros():
    summary = dashboard_summary([], TYPES, as_of="2026-03-31")
    assert summary["has_data"] is False
    assert summary["income"] is None and summary["expenses"] is None
    assert summary["balances"] == {} and summary["recent"] == []


def test_income_expenses_and_balances_from_postings():
    postings = [
        posting("c1", "2026-03-01", "receipt", [("BANK", "125.25"), ("INCOME", "-125.25")]),
        posting("c2", "2026-03-05", "rent", [("RENT", "50.00"), ("BANK", "-50.00")]),
    ]
    summary = dashboard_summary(postings, TYPES, as_of="2026-03-31")
    assert summary["has_data"] is True
    assert summary["income"] == Decimal("125.25")
    assert summary["expenses"] == Decimal("50.00")
    assert summary["net_income"] == Decimal("75.25")
    assert summary["balances"] == {"BANK": Decimal("75.25"), "INCOME": Decimal("-125.25"),
                                   "RENT": Decimal("50.00")}


def test_period_excludes_postings_after_as_of_but_keeps_recent_list_bounded():
    postings = [posting(f"c{i}", f"2026-03-{i:02d}", f"d{i}", [("BANK", "1.00"), ("INCOME", "-1.00")])
                for i in range(1, 11)]
    summary = dashboard_summary(postings, TYPES, as_of="2026-03-05", recent_limit=3)
    assert summary["income"] == Decimal("5.00")
    assert [r["command_id"] for r in summary["recent"]] == ["c3", "c4", "c5"]


def test_unclassified_accounts_are_refused_not_guessed():
    postings = [posting("c1", "2026-03-01", "x", [("MYSTERY", "1.00"), ("BANK", "-1.00")])]
    try:
        dashboard_summary(postings, TYPES, as_of="2026-03-31")
    except ValueError as error:
        assert "MYSTERY" in str(error)
    else:
        raise AssertionError("unclassified account was accepted")


def test_splits_carry_decimal_values_and_ids():
    splits = postings_to_splits([posting("c1", "2026-03-01", "x", [("BANK", "1.10"), ("INCOME", "-1.10")])])
    assert [s.amount for s in splits] == [Decimal("1.10"), Decimal("-1.10")]
    assert all(s.transaction_id == "c1" and s.date == "2026-03-01" for s in splits)

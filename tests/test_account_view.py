from decimal import Decimal

import pytest

from aera.account_view import AccountChangeRefused, account_history, group_accounts, refuse_account_change
from aera.dashboard import postings_to_splits

TYPES = {"BANK": "ASSET", "INCOME": "INCOME", "RENT": "EXPENSE", "CARD": "LIABILITY"}
NAMES = {"BANK": "Operating bank", "INCOME": "Sales income"}


def test_groups_follow_type_order_and_sort_names():
    groups = group_accounts(TYPES, NAMES)
    assert [g["type"] for g in groups] == ["ASSET", "LIABILITY", "INCOME", "EXPENSE"]
    assert groups[0]["accounts"] == [{"id": "BANK", "name": "Operating bank"}]


def test_unnamed_accounts_fall_back_to_id():
    groups = group_accounts({"RENT": "EXPENSE"}, {})
    assert groups[0]["accounts"] == [{"id": "RENT", "name": "RENT"}]


def test_filter_matches_name_or_id_case_insensitively():
    groups = group_accounts(TYPES, NAMES, text="SALES")
    flat = [a["id"] for g in groups for a in g["accounts"]]
    assert flat == ["INCOME"]
    assert [a["id"] for g in group_accounts(TYPES, NAMES, text="card") for a in g["accounts"]] == ["CARD"]


def test_history_is_account_only_in_date_order_with_running_balance():
    postings = [
        {"command_id": "c2", "posted_on": "2026-03-05", "description": "rent",
         "splits": [["RENT", "50.00"], ["BANK", "-50.00"]]},
        {"command_id": "c1", "posted_on": "2026-03-01", "description": "receipt",
         "splits": [["BANK", "125.25"], ["INCOME", "-125.25"]]},
    ]
    lines = account_history(postings, "BANK")
    assert [(l["posted_on"], l["amount"], l["balance"]) for l in lines] == [
        ("2026-03-01", Decimal("125.25"), Decimal("125.25")),
        ("2026-03-05", Decimal("-50.00"), Decimal("75.25")),
    ]


def test_history_of_unused_account_is_empty():
    assert account_history([], "BANK") == []


def test_create_and_edit_are_refused_with_message():
    for action in ("create", "edit"):
        with pytest.raises(AccountChangeRefused, match="engine"):
            refuse_account_change(action)

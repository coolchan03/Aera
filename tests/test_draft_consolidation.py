"""DRAFT M19.06: consolidation with approved eliminations. Hand-computed in comments.

Alpha: cash 1000, intercompany receivable from Beta 500.
Beta: cash 200, intercompany payable to Alpha 500.
Before elimination: cash 1200; IC receivable 500; IC payable 500.
Elimination E1 (approved, pair P1, 500 on each side): IC receivable 0, IC payable 0.
"""

import copy
from decimal import Decimal as D

import pytest

from app.services.drafts import consolidation as CN


def _books():
    return {"Alpha": {"cash": D("1000"), "ic_receivable": D("500")},
            "Beta": {"cash": D("200"), "ic_payable": D("500")}}


def test_an_approved_elimination_clears_the_intercompany_balances():
    books = _books()
    out = CN.consolidate(books, [
        {"id": "E1", "account": "ic_receivable", "amount": "500", "approved_by": "Controller", "pair_id": "P1"},
        {"id": "E1b", "account": "ic_payable", "amount": "500", "approved_by": "Controller", "pair_id": "P1"},
    ])
    assert out["consolidated"]["cash"] == D("1200")
    assert out["consolidated"]["ic_receivable"] == D("0")
    assert out["consolidated"]["ic_payable"] == D("0")


def test_an_unapproved_or_unmatched_elimination_is_refused():
    with pytest.raises(ValueError):
        CN.consolidate(_books(), [{"id": "E2", "account": "ic_receivable", "amount": "500", "approved_by": "", "pair_id": "P1"}])
    with pytest.raises(ValueError):
        CN.consolidate(_books(), [{"id": "E3", "account": "ic_receivable", "amount": "500", "approved_by": "Controller", "pair_id": None}])


def test_reversing_an_elimination_restores_the_balances_and_leaves_the_books_alone():
    books = _books()
    snapshot = copy.deepcopy(books)
    elim = [{"id": "E1", "account": "ic_receivable", "amount": "500", "approved_by": "Controller", "pair_id": "P1"}]
    applied = CN.consolidate(books, elim)
    reversed_ = CN.consolidate(books, [dict(elim[0], reversed=True)])
    assert applied["consolidated"]["ic_receivable"] == D("0")
    assert reversed_["consolidated"]["ic_receivable"] == D("500")
    assert books == snapshot

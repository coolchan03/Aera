"""DRAFT M19.02: HOA owner balances, reserves and receivable tie-out. Hand-computed in comments.

Owner Lee: charged 300 + 300 = 600, paid 300 -> 300.00.
Owner Kim: charged 300, paid 0 -> 300.00. Total owner receivable 600.00.
Reserve: contributions 1000 (reserve) + 200 (operating, excluded); spending 150 reserve -> 850.00.
"""

from decimal import Decimal as D

from app.services.drafts import hoa


CHARGES = [{"owner": "Lee", "amount": "300"}, {"owner": "Lee", "amount": "300"}, {"owner": "Kim", "amount": "300"}]
PAYS = [{"owner": "Lee", "amount": "300"}]


def test_owner_balances_hand_computed_and_tie_to_the_receivable():
    bal = hoa.owner_balances(CHARGES, PAYS)
    assert bal == {"Lee": D("300"), "Kim": D("300")}
    assert hoa.reconcile_receivable(bal, "600.00")["matches"] is True
    assert hoa.reconcile_receivable(bal, "580.00")["difference"] == D("-20.00")


def test_the_reserve_fund_excludes_operating_money():
    contrib = [{"fund": "reserve", "amount": "1000"}, {"fund": "operating", "amount": "200"}]
    spend = [{"fund": "reserve", "amount": "150"}]
    assert hoa.reserve_balance(contrib, spend) == D("850")

"""DRAFT M08.02 refunds, deposits and merchant fees (lineage model, not yet wired to routes).
Hand-computed: deposit 150.00 -> unapplied 150.00; refund 40.00 from the deposit -> 110.00;
refund of 200.00 refused; payout gross 97.10 with fee 2.90 -> net 94.20, lineage kept."""

from decimal import Decimal

import pytest

from app.services.payment_lineage import Lineage


def test_deposit_then_refund_keeps_unapplied_and_source():
    lg = Lineage()
    lg.deposit("dep-1", "150.00")
    lg.refund("ref-1", "40.00", source_ref="dep-1")
    assert lg.unapplied == Decimal("110.00")
    assert lg.events[-1] == {"type": "refund", "ref": "ref-1", "amount": "40.00", "source": "dep-1"}


def test_refund_beyond_unapplied_is_refused():
    lg = Lineage()
    lg.deposit("dep-1", "150.00")
    with pytest.raises(ValueError):
        lg.refund("ref-2", "200.00", source_ref="dep-1")
    assert lg.unapplied == Decimal("150.00")


def test_merchant_payout_net_equals_gross_less_fee():
    lg = Lineage()
    out = lg.payout("po-1", "97.10", "2.90")
    assert out == {"net": "94.20", "fee": "2.90", "gross": "97.10"}

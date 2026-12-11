"""DRAFT M13.02: fees, escrow and extra principal land in the right periods.

Hand-computed: 1000 at 12% (1%/month), 2 periods, level payment 507.51.
Period 1: interest 10.00, regular principal 497.51, extra principal 100.00
  -> closing 402.49. Period 2: interest 402.49 x 1% = 4.02 (not 5.02).
  Final payment = 402.49 + 4.02 = 406.51, principal 402.49, closing 0.00.
Escrow 30.00 every period; fee 25.00 in period 2. Neither touches principal.
"""

from decimal import Decimal as D

from app.services.drafts import loans


def test_extra_principal_lowers_the_next_periods_interest():
    rows = loans.schedule_full(D("1000"), 2, [(1, D("0.12"))], extra={1: D("100")})
    assert rows[0]["principal"] == D("597.51")  # 497.51 regular + 100 extra
    assert rows[0]["closing"] == D("402.49")
    assert rows[1]["interest"] == D("4.02")
    assert rows[1]["principal"] == D("402.49")
    assert rows[-1]["closing"] == D("0.00")


def test_fees_and_escrow_are_cash_but_not_principal():
    rows = loans.schedule_full(
        D("1000"), 2, [(1, D("0.12"))], fees={2: D("25")}, escrow=D("30"), extra={1: D("100")}
    )
    assert rows[1]["fee"] == D("25")
    assert rows[0]["escrow"] == rows[1]["escrow"] == D("30")
    # period 2 cash: interest 4.02 + principal 402.49 + escrow 30 + fee 25 = 461.51
    assert rows[1]["cash_total"] == D("461.51")
    # principal over the life is exactly the loan: fees and escrow are excluded
    assert sum(r["principal"] for r in rows) == D("1000.00")


def test_no_extras_matches_the_plain_schedule():
    plain = loans.schedule(D("1000"), 2, [(1, D("0.12"))])
    full = loans.schedule_full(D("1000"), 2, [(1, D("0.12"))])
    assert [r["closing"] for r in plain] == [r["closing"] for r in full]

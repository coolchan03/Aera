"""M11.05 (draft): overhead allocation adds back to the pool in whole cents."""

from decimal import Decimal

import pytest

from app.services.overhead_allocation import allocate


def test_allocation_reconciles_to_the_pool_exactly():
    out = allocate("1000.00", {"job_a": 1, "job_b": 1, "job_c": 1})
    assert sum(out.values()) == Decimal("1000.00")
    assert sorted(out.values()) == [Decimal("333.33"), Decimal("333.33"), Decimal("333.34")]


def test_allocation_is_proportional_to_the_driver():
    out = allocate("500.00", {"hours_x": 30, "hours_y": 70})
    assert out == {"hours_x": Decimal("150.00"), "hours_y": Decimal("350.00")}


def test_zero_pool_allocates_zero():
    assert allocate("0", {"a": 0, "b": 0}) == {"a": Decimal("0.00"), "b": Decimal("0.00")}


@pytest.mark.parametrize("pool,drivers", [
    ("10", {}),
    ("10", {"a": -1, "b": 2}),
    ("10", {"a": 0, "b": 0}),
])
def test_invalid_allocation_is_refused(pool, drivers):
    with pytest.raises(ValueError):
        allocate(pool, drivers)

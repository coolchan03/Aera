"""DRAFT M19.01: inventory and job cost reconciliation. Hand-computed in comments.

Inventory: widget 10 x 4.25 = 42.50; gadget 3 x 10.00 = 30.00; total 72.50.
Jobs: Job A cost lines 100.00 + 25.50 = 125.50; Job B 40.00.
"""

from decimal import Decimal as D

from app.services.drafts import inventory_jobs as IJ


def test_inventory_subledger_hand_computed_and_ties_to_the_gl():
    items = [{"sku": "widget", "quantity": "10", "average_cost": "4.25"},
             {"sku": "gadget", "quantity": "3", "average_cost": "10.00"}]
    assert IJ.inventory_value(items)["total"] == D("72.50")
    assert IJ.reconcile_inventory(items, "72.50")["matches"] is True


def test_an_inventory_gl_difference_is_reported_not_absorbed():
    items = [{"sku": "widget", "quantity": "10", "average_cost": "4.25"}]
    res = IJ.reconcile_inventory(items, "45.00")
    assert res["difference"] == D("2.50") and res["matches"] is False


def test_job_costs_tie_to_wip_job_by_job():
    lines = [{"job": "A", "amount": "100.00"}, {"job": "A", "amount": "25.50"}, {"job": "B", "amount": "40.00"}]
    assert IJ.job_cost_totals(lines) == {"A": D("125.50"), "B": D("40.00")}
    assert IJ.reconcile_jobs(lines, {"A": "125.50", "B": "40.00"})["matches"] is True
    res = IJ.reconcile_jobs(lines, {"A": "120.00", "B": "40.00"})
    assert res["differences"] == {"A": D("-5.50")}

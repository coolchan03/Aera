"""DRAFT (M19.01): inventory and job costs reconcile to the ordinary business books.

- Inventory valuation = sum of quantity x average cost per item; must equal the Inventory account.
- Job costs = sum of cost lines per job; must equal the Work-in-progress account, job by job.
Differences are reported with the item or job that carries them.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def _q(v) -> Decimal:
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def inventory_value(items: list[dict]) -> dict:
    per_item = {i["sku"]: _q(Decimal(i["quantity"]) * Decimal(i["average_cost"])) for i in items}
    return {"per_item": per_item, "total": sum(per_item.values(), Decimal("0"))}


def job_cost_totals(cost_lines: list[dict]) -> dict:
    out: dict[str, Decimal] = {}
    for c in cost_lines:
        out[c["job"]] = out.get(c["job"], Decimal("0")) + Decimal(c["amount"])
    return out


def reconcile_inventory(items: list[dict], inventory_account_balance) -> dict:
    total = inventory_value(items)["total"]
    diff = Decimal(inventory_account_balance) - total
    return {"subledger": total, "gl": Decimal(inventory_account_balance), "difference": diff, "matches": diff == 0}


def reconcile_jobs(cost_lines: list[dict], wip_by_job: dict) -> dict:
    totals = job_cost_totals(cost_lines)
    diffs = {}
    for job in sorted(set(totals) | set(wip_by_job)):
        d = Decimal(wip_by_job.get(job, 0)) - totals.get(job, Decimal("0"))
        if d != 0:
            diffs[job] = d
    return {"matches": not diffs, "differences": diffs}

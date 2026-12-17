"""DRAFT tax-depreciation structure by year and jurisdiction.

No method or rate is built in. Unsourced values stay MISSING. Every report line must cite
its source. This is a structure, not a tax computation.
"""
from dataclasses import dataclass
from decimal import Decimal

from aera.tax_rules import MISSING


class TaxDepreciationError(ValueError):
    pass


@dataclass(frozen=True)
class TaxDepreciationRule:
    jurisdiction: str
    year: int
    method: object
    rate: object
    source: str

    def missing_fields(self):
        return tuple(n for n in ("method", "rate") if getattr(self, n) is MISSING)


def tax_ready_report(lines):
    out = []
    missing = []
    total = Decimal("0")
    for line in lines:
        if not line.get("source") or not str(line["source"]).strip():
            raise TaxDepreciationError(f"line for {line.get('asset_id')} has no source")
        if line["amount"] is MISSING:
            missing.append(line["asset_id"])
        else:
            if not isinstance(line["amount"], Decimal) or not line["amount"].is_finite():
                raise TaxDepreciationError("amount must be an exact Decimal or MISSING")
            total += line["amount"]
        out.append(dict(line))
    return {"lines": tuple(out), "total": total, "missing": tuple(missing)}

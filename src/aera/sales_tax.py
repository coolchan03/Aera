"""Explicit effective-dated sales-tax rules and exact calculations."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
from types import MappingProxyType


class TaxRuleError(ValueError):
    pass


def _decimal(value, label):
    if not isinstance(value, str):
        raise TaxRuleError(f"{label} must be an exact decimal string.")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise TaxRuleError(f"{label} is invalid.") from error
    if not result.is_finite() or result < 0:
        raise TaxRuleError(f"{label} must be nonnegative and finite.")
    return result


@dataclass(frozen=True)
class TaxRule:
    jurisdiction: str
    rule_id: str
    rate_percent: str
    effective_on: date
    source_id: str | None = None


@dataclass(frozen=True)
class TaxNexus:
    jurisdiction: str
    effective_on: date
    source_id: str


@dataclass(frozen=True)
class TaxResult:
    taxable_amount: str
    tax: str
    jurisdiction: str
    rule_id: str
    exemption_reason: str | None
    tax_type: str = "sales"
    source_id: str | None = None
    calculated_on: date | None = None


@dataclass(frozen=True)
class TaxFiling:
    jurisdiction: str
    period: str
    liability: str
    payment: str
    filed_on: date
    source_id: str
    status: str
    corrects_source_id: str | None = None


@dataclass(frozen=True)
class TaxActivity:
    activity_id: str
    jurisdiction: str
    period: str
    tax_type: str
    taxable_amount: str
    tax: str
    exemption_reason: str | None
    marketplace: bool
    rule_id: str
    rule_source_id: str | None
    source_id: str


class SalesTaxBook:
    def __init__(self):
        self._rules = {}
        self._filings = {}
        self._nexus = {}
        self._sources = set()
        self._filing_history = {}
        self._activities = {}
        self._activity_sources = set()

    @property
    def filings(self):
        return tuple(self._filings[key] for key in sorted(self._filings))

    @property
    def rules(self):
        return tuple(rule for jurisdiction in sorted(self._rules)
                     for rule in self._rules[jurisdiction])

    @property
    def nexus(self):
        return tuple(record for jurisdiction in sorted(self._nexus)
                     for record in self._nexus[jurisdiction])

    @property
    def activities(self):
        return tuple(self._activities[key] for key in sorted(self._activities))

    def record_activity(self, activity_id, period, result, source_id, *, marketplace=False):
        values = (activity_id, period, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise TaxRuleError("Tax activity, period, and source IDs are required.")
        if type(marketplace) is not bool:
            raise TaxRuleError("Marketplace status must be an explicit boolean.")
        if not isinstance(result, TaxResult):
            raise TaxRuleError("Activity must reference a calculated sales-tax result.")
        key = activity_id.strip()
        source_key = source_id.strip()
        if key in self._activities:
            raise TaxRuleError("Tax activity ID already exists.")
        if source_key in self._sources or source_key in self._activity_sources:
            raise TaxRuleError("Tax activity source ID was already recorded.")
        if result.tax_type not in {"sales", "use"}:
            raise TaxRuleError("Tax result type is unsupported.")
        if marketplace and result.tax_type != "sales":
            raise TaxRuleError("Marketplace treatment applies only to sales-tax activity.")
        jurisdiction = result.jurisdiction.strip() if isinstance(result.jurisdiction, str) else ""
        if not isinstance(result.calculated_on, date):
            raise TaxRuleError("Tax activity must retain its calculation date.")
        period_key = period.strip()
        if re.fullmatch(r"\d{4}-\d{2}", period_key):
            year, month = (int(piece) for piece in period_key.split("-"))
            if not 1 <= month <= 12 or (result.calculated_on.year, result.calculated_on.month) != (year, month):
                raise TaxRuleError("Tax activity date does not match the monthly filing period.")
        elif match := re.fullmatch(r"(\d{4})-Q([1-4])", period_key):
            quarter = (result.calculated_on.month - 1) // 3 + 1
            if (result.calculated_on.year, quarter) != (int(match.group(1)), int(match.group(2))):
                raise TaxRuleError("Tax activity date does not match the quarterly filing period.")
        elif re.fullmatch(r"\d{4}", period_key):
            if result.calculated_on.year != int(period_key):
                raise TaxRuleError("Tax activity date does not match the annual filing period.")
        else:
            raise TaxRuleError("Filing period must use YYYY-MM, YYYY-Qn, or YYYY format.")
        rules = [rule for rule in self._rules.get(jurisdiction, ()) if rule.rule_id == result.rule_id]
        if not rules or rules[-1].source_id != result.source_id:
            raise TaxRuleError("Tax calculation must reference an evidenced rule registered in this book.")
        effective_rules = [rule for rule in self._rules.get(jurisdiction, ())
                           if rule.effective_on <= result.calculated_on]
        if not effective_rules or effective_rules[-1] != rules[-1]:
            raise TaxRuleError("Tax activity must use the latest rule effective on its calculation date.")
        taxable = _decimal(result.taxable_amount, "Taxable amount")
        tax_amount = _decimal(result.tax, "Tax amount")
        if taxable.quantize(Decimal("0.01")) != taxable:
            raise TaxRuleError("Tax activity amount must use cent precision.")
        if result.exemption_reason is not None and (
                not isinstance(result.exemption_reason, str) or not result.exemption_reason.strip()):
            raise TaxRuleError("Tax exemption reason must be nonempty when supplied.")
        expected_tax = (Decimal("0") if result.exemption_reason else
                        taxable * Decimal(rules[-1].rate_percent) / Decimal("100"))
        expected_tax = expected_tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if tax_amount != expected_tax:
            raise TaxRuleError("Tax result amount does not reconcile to its registered rule.")
        activity = TaxActivity(
            key, jurisdiction, period.strip(), result.tax_type,
            format(taxable, "f"), format(tax_amount, "f"),
            result.exemption_reason, marketplace, result.rule_id,
            result.source_id, source_key)
        self._activities[key] = activity
        self._activity_sources.add(source_key)
        self._sources.add(source_key)
        return activity

    def filing_summary(self, jurisdiction, period):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(period, str) or not period.strip():
            raise TaxRuleError("Filing jurisdiction and period are required.")
        jurisdiction_key, period_key = jurisdiction.strip(), period.strip()
        rows = [item for item in self._activities.values()
                if item.jurisdiction == jurisdiction_key and item.period == period_key]
        sums = {name: Decimal("0") for name in (
            "taxable_sales", "exempt_sales", "marketplace_taxable_sales",
            "sales_tax_due", "marketplace_tax_assessed", "use_tax_base", "use_tax_due")}
        for row in rows:
            base, tax = Decimal(row.taxable_amount), Decimal(row.tax)
            if row.tax_type == "use":
                sums["use_tax_base"] += base
                sums["use_tax_due"] += tax
            else:
                sums["taxable_sales" if row.exemption_reason is None else "exempt_sales"] += base
                if row.marketplace:
                    sums["marketplace_taxable_sales"] += base
                    sums["marketplace_tax_assessed"] += tax
                else:
                    sums["sales_tax_due"] += tax
        formatted = {key: format(value.quantize(Decimal("0.01")), ".2f")
                     for key, value in sums.items()}
        formatted["total_tax_due"] = format(
            sums["sales_tax_due"] + sums["use_tax_due"], ".2f")
        formatted.update({"jurisdiction": jurisdiction_key, "period": period_key,
                          "activity_count": len(rows),
                          "source_ids": tuple(sorted({source for row in rows
                                                      for source in (row.source_id, row.rule_source_id)
                                                      if source is not None})),
                          "activity_ids": tuple(sorted(row.activity_id for row in rows))})
        return MappingProxyType(formatted)

    def add_nexus(self, jurisdiction, effective_on, source_id):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(effective_on, date):
            raise TaxRuleError("Jurisdiction and nexus effective date are required.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise TaxRuleError("Nexus evidence source ID is required.")
        jurisdiction_key = jurisdiction.strip()
        if any(item.effective_on == effective_on for item in self._nexus.get(jurisdiction_key, ())):
            raise TaxRuleError("Nexus evidence already exists for this jurisdiction and effective date.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        nexus = TaxNexus(jurisdiction_key, effective_on, source_id.strip())
        self._nexus.setdefault(nexus.jurisdiction, []).append(nexus)
        self._nexus[nexus.jurisdiction].sort(key=lambda item: item.effective_on)
        self._sources.add(source_key)
        return nexus

    def add_rule(self, jurisdiction, rule_id, rate_percent, effective_on, source_id=None):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(rule_id, str) or not rule_id.strip():
            raise TaxRuleError("Jurisdiction and rule ID are required.")
        if not isinstance(effective_on, date):
            raise TaxRuleError("Effective date is required.")
        rate = _decimal(rate_percent, "Rate")
        if rate > 100:
            raise TaxRuleError("Rate cannot exceed 100 percent.")
        if source_id is not None and (not isinstance(source_id, str) or not source_id.strip()):
            raise TaxRuleError("Tax rule source ID must be nonempty when supplied.")
        jurisdiction_key = jurisdiction.strip()
        rule_key = rule_id.strip()
        if any(item.rule_id == f"{jurisdiction_key}:{rule_key}"
               for item in self._rules.get(jurisdiction_key, ())):
            raise TaxRuleError("Tax rule ID already exists for this jurisdiction.")
        if any(item.effective_on == effective_on for item in self._rules.get(jurisdiction_key, ())):
            raise TaxRuleError("A tax rule already exists for this jurisdiction and effective date.")
        source_key = source_id.strip() if isinstance(source_id, str) else None
        if source_key is not None and source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        rule = TaxRule(jurisdiction_key, f"{jurisdiction_key}:{rule_key}", format(rate, "f"),
                       effective_on, source_key)
        self._rules.setdefault(rule.jurisdiction, []).append(rule)
        self._rules[rule.jurisdiction].sort(key=lambda item: item.effective_on)
        if source_key is not None:
            self._sources.add(source_key)
        return rule

    def calculate(self, jurisdiction, taxable_amount, on_date, *, exemption_reason=None,
                  require_nexus=False, tax_type="sales"):
        if require_nexus is not True and require_nexus is not False:
            raise TaxRuleError("Nexus requirement must be an explicit boolean.")
        if not isinstance(jurisdiction, str) or not jurisdiction.strip():
            raise TaxRuleError("Jurisdiction is required.")
        jurisdiction_key = jurisdiction.strip()
        if not isinstance(on_date, date):
            raise TaxRuleError("Calculation date is required.")
        amount = _decimal(taxable_amount, "Taxable amount")
        if tax_type not in {"sales", "use"}:
            raise TaxRuleError("Tax type must be sales or use.")
        if require_nexus and not any(item.effective_on <= on_date for item in self._nexus.get(jurisdiction_key, ())):
            raise TaxRuleError("No effective nexus evidence is available for this jurisdiction and date.")
        rules = [rule for rule in self._rules.get(jurisdiction_key, ()) if rule.effective_on <= on_date]
        if not rules:
            raise TaxRuleError("No effective tax rule is available for this jurisdiction and date.")
        rule = rules[-1]
        if exemption_reason is not None and (not isinstance(exemption_reason, str) or not exemption_reason.strip()):
            raise TaxRuleError("Exemption reason must be nonempty.")
        tax = Decimal("0") if exemption_reason else (amount * _decimal(rule.rate_percent, "Rate") / Decimal("100"))
        return TaxResult(format(amount, "f"), format(tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f"),
                         rule.jurisdiction, rule.rule_id, exemption_reason.strip() if exemption_reason else None,
                         tax_type, rule.source_id, on_date)

    def record_filing(self, jurisdiction, period, liability, payment, filed_on, source_id):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(period, str) or not period.strip():
            raise TaxRuleError("Jurisdiction and filing period are required.")
        if not isinstance(filed_on, date) or not isinstance(source_id, str) or not source_id.strip():
            raise TaxRuleError("Filing date and source ID are required.")
        liability_value = _decimal(liability, "Liability")
        payment_value = _decimal(payment, "Payment")
        if payment_value > liability_value:
            raise TaxRuleError("Payment cannot exceed filed liability.")
        key = (jurisdiction.strip(), period.strip())
        if key in self._filings:
            raise TaxRuleError("A filing already exists for this jurisdiction and period.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        filing = TaxFiling(key[0], key[1], format(liability_value, "f"), format(payment_value, "f"),
                            filed_on, source_key, "paid" if payment_value == liability_value else "filed")
        self._filings[key] = filing
        self._filing_history[key] = (filing,)
        self._sources.add(source_key)
        return filing

    def record_filing_batch(self, filings):
        """Record multiple tax filings atomically."""
        if not isinstance(filings, (tuple, list)) or not filings:
            raise TaxRuleError("A nonempty filing batch is required.")
        allowed = {"jurisdiction", "period", "liability", "payment", "filed_on", "source_id"}
        original_filings = dict(self._filings)
        original_history = dict(self._filing_history)
        original_sources = set(self._sources)
        try:
            recorded = []
            for values in filings:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise TaxRuleError("Filing batch fields are invalid.")
                recorded.append(self.record_filing(values["jurisdiction"], values["period"],
                                                   values["liability"], values["payment"],
                                                   values["filed_on"], values["source_id"]))
        except Exception:
            self._filings = original_filings
            self._filing_history = original_history
            self._sources = original_sources
            raise
        return tuple(recorded)

    def filing_history(self, jurisdiction, period):
        key = (jurisdiction.strip() if isinstance(jurisdiction, str) else jurisdiction,
               period.strip() if isinstance(period, str) else period)
        if key not in self._filing_history:
            raise TaxRuleError("Tax filing was not found.")
        return tuple(self._filing_history[key])

    def amend_filing(self, jurisdiction, period, liability, payment, filed_on, source_id,
                     *, corrects_source_id):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(period, str) or not period.strip():
            raise TaxRuleError("Jurisdiction and filing period are required.")
        key = (jurisdiction.strip(), period.strip())
        original = self._filings.get(key)
        if original is None:
            raise TaxRuleError("Tax filing was not found.")
        corrected_source = (corrects_source_id.strip()
                            if isinstance(corrects_source_id, str)
                            else corrects_source_id)
        if corrected_source != original.source_id:
            raise TaxRuleError("Amendment must identify the current filing source.")
        if not isinstance(filed_on, date) or not isinstance(source_id, str) or not source_id.strip():
            raise TaxRuleError("Filing date and source ID are required.")
        liability_value = _decimal(liability, "Liability")
        payment_value = _decimal(payment, "Payment")
        if payment_value > liability_value:
            raise TaxRuleError("Payment cannot exceed filed liability.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        amended = TaxFiling(key[0], key[1], format(liability_value, "f"),
                            format(payment_value, "f"), filed_on, source_key,
                            "paid" if payment_value == liability_value else "filed",
                            original.source_id)
        self._filings[key] = amended
        self._filing_history[key] = self._filing_history[key] + (amended,)
        self._sources.add(source_key)
        return amended

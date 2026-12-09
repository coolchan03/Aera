"""Explicit effective-dated sales-tax rules and exact calculations."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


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


class SalesTaxBook:
    def __init__(self):
        self._rules = {}
        self._filings = {}
        self._nexus = {}
        self._sources = set()
        self._filing_history = {}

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
                         tax_type, rule.source_id)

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

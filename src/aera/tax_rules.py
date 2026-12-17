"""DRAFT federal payroll-tax table keyed by tax year.

Purpose: show how management cost and tax treatment differ. This is not verified for
filing. Each value carries a source key; values that were not sourced are MISSING,
never guessed. State withholding is not in this module (only the user-supplied base
sales-tax table is a rate source elsewhere).
"""
from dataclasses import dataclass, field
from decimal import Decimal

DRAFT_STATUS = "draft, not verified for filing"


class TaxRulesError(ValueError):
    pass


class _Missing:
    def __repr__(self):
        return "MISSING"


MISSING = _Missing()

SOURCES = {
    "irs_topic_751": {
        "url": "https://www.irs.gov/taxtopics/tc751",
        "read_on": "2026-12-17",
        "note": "Search excerpt: Social Security and Medicare rates, 2026",
    },
    "ssa_cola_2026": {
        "url": "https://www.journalofaccountancy.com/news/2025/oct/social-security-wage-base-and-cola-announced-for-2026/",
        "read_on": "2026-12-17",
        "note": "Search excerpt: 2026 wage base $184,500 (secondary; confirm at ssa.gov)",
    },
    "paychex_futa_2026": {
        "url": "https://www.paychex.com/sites/default/files/2026-11/2026%20FUTA%20Credit%20Reductions_%28YE26%29.pdf",
        "read_on": "2026-12-17",
        "note": "Search excerpt: standard FUTA 6.0% on first $7,000; 2026 credit reduction (California only)",
    },
    "irs_pub_15t": {
        "url": "https://www.irs.gov/pub/irs-prior/p15t--2027.pdf",
        "read_on": "2026-12-17",
        "note": "Search result only: 2027 Pub 15-T listed; 2026 percentage-method figures NOT retrieved",
    },
}


@dataclass(frozen=True)
class TaxYearDraft:
    year: int
    status: str
    ss_rate_employee: object
    ss_rate_employer: object
    ss_wage_base: object
    medicare_rate: object
    additional_medicare_rate: object
    additional_medicare_threshold: object
    futa_gross_rate: object
    futa_wage_base: object
    futa_net_rate: object
    income_tax_percentage_method: object
    sources: dict = field(default_factory=dict)

    def missing_keys(self):
        return tuple(name for name in self.__dataclass_fields__
                     if getattr(self, name) is MISSING)


_TABLE = {
    2026: TaxYearDraft(
        year=2026,
        status=DRAFT_STATUS,
        ss_rate_employee=Decimal("0.062"),
        ss_rate_employer=Decimal("0.062"),
        ss_wage_base=Decimal("184500"),
        medicare_rate=Decimal("0.0145"),
        additional_medicare_rate=Decimal("0.009"),
        additional_medicare_threshold=Decimal("200000"),
        futa_gross_rate=Decimal("0.060"),
        futa_wage_base=Decimal("7000"),
        futa_net_rate=MISSING,
        income_tax_percentage_method=MISSING,
        sources={
            "ss_rate_employee": ("irs_topic_751", "ssa_cola_2026"),
            "ss_rate_employer": ("irs_topic_751", "ssa_cola_2026"),
            "ss_wage_base": ("ssa_cola_2026", "irs_topic_751"),
            "medicare_rate": ("irs_topic_751",),
            "additional_medicare_rate": ("irs_topic_751",),
            "additional_medicare_threshold": ("irs_topic_751",),
            "futa_gross_rate": ("paychex_futa_2026",),
            "futa_wage_base": ("paychex_futa_2026",),
        },
    ),
}


def get_year(year):
    if year not in _TABLE:
        raise TaxRulesError(f"no draft tax table for {year}")
    return _TABLE[year]

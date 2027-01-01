"""The account groups Taxora accepts for each tax return, and the group Aera suggests for an account.

The names and sides repeat Taxora's reviewed table (taxora/aera_line_mapping.py). They are names of lines on a
return, not tax rules: no amount is worked out from them here. tests/test_taxora_contract.py compares the two
lists when AERA_TAXORA_PATH names a Taxora checkout.
"""

_COMMON = {"gross_receipts": "credit", "sales_returns": "debit", "cost_of_goods_sold": "debit",
           "other_income": "credit", "wages": "debit", "repairs": "debit", "taxes_licenses": "debit",
           "employee_benefits": "debit"}
_ENTITY = {**_COMMON, "bad_debts": "debit", "rent": "debit", "interest_expense": "debit",
           "other_deductions": "debit"}

TAX_TYPES = {
    "1065": {**_ENTITY, "partnership_ordinary_income": "credit", "guaranteed_payments": "debit",
             "retirement_plans": "debit"},
    "1120": {**_ENTITY, "dividends": "credit", "interest_income": "credit", "gross_rents": "credit",
             "gross_royalties": "credit", "officer_compensation": "debit", "charitable_contributions": "debit",
             "advertising": "debit", "pension_plans": "debit"},
    "1120-S": {**_ENTITY, "officer_compensation": "debit", "advertising": "debit", "pension_plans": "debit"},
    "schedule-c": {**_COMMON, "advertising": "debit", "vehicle_expense": "debit", "commissions_fees": "debit",
                   "contract_labor": "debit", "insurance": "debit", "interest_mortgage": "debit",
                   "interest_other": "debit", "legal_professional": "debit", "office_expense": "debit",
                   "pension_plans": "debit", "rent_vehicles": "debit", "rent_other": "debit", "supplies": "debit",
                   "travel": "debit", "meals": "debit", "utilities": "debit"},
}

# Groups that never reach a tax line.
NON_TAX = {"balance_sheet_asset": "debit", "balance_sheet_liability": "credit", "balance_sheet_equity": "credit",
           "owner_distributions": "debit", "intercompany_eliminated": "debit"}

_BY_TYPE = {"ASSET": "balance_sheet_asset", "LIABILITY": "balance_sheet_liability",
            "EQUITY": "balance_sheet_equity"}

# Words in an account's name -> groups to suggest, first one the return has. Only ever a suggestion to review.
_WORDS = (
    ("cost of goods", ("cost_of_goods_sold",)), ("returns", ("sales_returns",)),
    ("officer", ("officer_compensation",)), ("guaranteed payment", ("guaranteed_payments",)),
    ("wage", ("wages",)), ("salar", ("wages",)), ("payroll tax", ("taxes_licenses",)),
    ("employer tax", ("taxes_licenses",)),
    ("license", ("taxes_licenses",)), ("repair", ("repairs",)), ("bad debt", ("bad_debts",)),
    ("advertis", ("advertising", "other_deductions")), ("utilit", ("utilities", "other_deductions")),
    ("insurance", ("insurance", "other_deductions")), ("travel", ("travel", "other_deductions")),
    ("supplies", ("supplies", "other_deductions")), ("office", ("office_expense", "other_deductions")),
    ("professional", ("legal_professional", "other_deductions")), ("rent", ("rent",)),
    ("sales", ("gross_receipts",)), ("service revenue", ("gross_receipts",)),
)


def side(tax_type, group):
    """The normal side of a group, or None when this return has no such group."""
    return NON_TAX.get(group) or TAX_TYPES[tax_type].get(group)


def balance_sheet_group(section):
    """Group for a balance sheet section (ASSET, LIABILITY, EQUITY); None for income and expense."""
    return _BY_TYPE.get(section)


def suggest(tax_type, name, section):
    """A group to review for an account, or "" when its name says nothing certain."""
    fixed = balance_sheet_group(section)
    if fixed:
        return fixed
    wanted = "credit" if section == "INCOME" else "debit"
    text = name.lower()
    for word, groups in _WORDS:
        if word in text:
            return next((g for g in groups if TAX_TYPES[tax_type].get(g) == wanted
                         or (g == "sales_returns" and section == "INCOME")), "")
    return ""

"""Empty starter charts by organization and tax type.

Account names do not implement industry or tax compliance. Each chart only
changes which accounts exist; balances always start at zero. A ``role`` tells
reports and checks what an account is for (for example ``land`` is never
depreciated and ``owner_distribution`` receives owner draws or distributions).
"""
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class TemplateAccount:
    code: str
    name: str
    account_type: str
    parent_code: str | None = None
    placeholder: bool = False
    role: str | None = None


# Roles that reports and checks understand. A role is optional on an account.
ROLES = frozenset({
    "operating_bank", "inventory", "land", "building", "vehicle", "equipment",
    "accumulated_depreciation", "loan", "owner_contribution", "owner_distribution",
    "retained_earnings", "cogs", "repairs_maintenance", "depreciation_expense",
    "amortization_expense", "interest_expense", "federal_income_tax",
})

ENTITY_TYPES = MappingProxyType({
    "business": "General business (equity accounts not tied to a tax type)",
    "sole_proprietorship": "Sole proprietorship or single-member LLC",
    "partnership": "Partnership or multi-member LLC",
    "s_corporation": "S corporation",
    "c_corporation": "C corporation",
    "nonprofit": "Nonprofit organization",
    "government": "Governmental organization",
    "hoa": "Homeowners association",
})

A = TemplateAccount


def _assets(bank, *, extra_bank=None, inventory=True):
    accounts = [
        A("1000", "Assets", "ASSET", placeholder=True),
        A("1010", bank, "BANK", "1000", role="operating_bank"),
        A("1020", "Cash on hand", "CASH", "1000"),
        A("1100", "Accounts receivable", "RECEIVABLE", "1000"),
        A("1150", "Prepaid expenses", "ASSET", "1000"),
        A("1500", "Fixed assets", "ASSET", "1000", placeholder=True),
        A("1510", "Land", "ASSET", "1500", role="land"),
        A("1520", "Buildings and improvements", "ASSET", "1500", role="building"),
        A("1530", "Vehicles", "ASSET", "1500", role="vehicle"),
        A("1540", "Equipment", "ASSET", "1500", role="equipment"),
        A("1590", "Accumulated depreciation", "ASSET", "1500", role="accumulated_depreciation"),
    ]
    if extra_bank:
        accounts.insert(2, A("1030", extra_bank, "BANK", "1000"))
    if inventory:
        accounts.insert(accounts.index(next(a for a in accounts if a.code == "1150")),
                        A("1200", "Inventory", "ASSET", "1000", role="inventory"))
    return accounts


def _liabilities():
    return [
        A("2000", "Liabilities", "LIABILITY", placeholder=True),
        A("2010", "Accounts payable", "PAYABLE", "2000"),
        A("2100", "Credit card", "CREDIT", "2000"),
        A("2200", "Loans payable", "LIABILITY", "2000", role="loan"),
    ]


def _business_pl(income, expense):
    return [
        A("4000", "Income", "INCOME", placeholder=True),
        A("4100", income, "INCOME", "4000"),
        A("4200", "Other income", "INCOME", "4000"),
        A("5000", "Cost of goods sold", "EXPENSE", placeholder=True),
        A("5010", "Cost of goods sold", "EXPENSE", "5000", role="cogs"),
        A("6000", "Expenses", "EXPENSE", placeholder=True),
        A("6100", expense, "EXPENSE", "6000"),
        A("6200", "Office and administration", "EXPENSE", "6000"),
        A("6300", "Repairs and maintenance", "EXPENSE", "6000", role="repairs_maintenance"),
        A("6400", "Depreciation", "EXPENSE", "6000", role="depreciation_expense"),
        A("6410", "Amortization", "EXPENSE", "6000", role="amortization_expense"),
        A("6500", "Interest", "EXPENSE", "6000", role="interest_expense"),
        A("6600", "Taxes and licenses", "EXPENSE", "6000"),
        A("6900", "Federal income tax", "EXPENSE", "6000", role="federal_income_tax"),
    ]


def _equity(title, *accounts):
    return [A("3000", title, "EQUITY", placeholder=True),
            *(A(code, name, "EQUITY", "3000", role=role) for code, name, role in accounts)]


def _chart(*parts):
    return tuple(account for part in parts for account in part)


def _business(equity_title, *equity):
    return _chart(_assets("Operating bank"), _liabilities(), _equity(equity_title, *equity),
                  _business_pl("Sales", "Operating expenses"))


TEMPLATES = MappingProxyType({
    "business": _business("Equity", ("3100", "Opening equity", None),
                          ("3200", "Accumulated results", "retained_earnings"),
                          ("3300", "Owner contributions", "owner_contribution"),
                          ("3400", "Owner distributions", "owner_distribution")),
    "sole_proprietorship": _business("Owner's equity", ("3100", "Opening equity", None),
                                     ("3200", "Owner's capital", "retained_earnings"),
                                     ("3300", "Owner contributions", "owner_contribution"),
                                     ("3400", "Owner's draw", "owner_distribution")),
    "partnership": _business("Partners' capital", ("3100", "Opening equity", None),
                             ("3200", "Partners' capital accounts", "retained_earnings"),
                             ("3300", "Partner contributions", "owner_contribution"),
                             ("3400", "Partner distributions", "owner_distribution")),
    "s_corporation": _business("Shareholders' equity", ("3100", "Common stock", None),
                               ("3150", "Additional paid-in capital", "owner_contribution"),
                               ("3200", "Retained earnings", "retained_earnings"),
                               ("3400", "Shareholder distributions", "owner_distribution")),
    "c_corporation": _business("Shareholders' equity", ("3100", "Common stock", None),
                               ("3150", "Additional paid-in capital", "owner_contribution"),
                               ("3200", "Retained earnings", "retained_earnings"),
                               ("3400", "Dividends paid", "owner_distribution")),
    "hoa": _chart(
        _assets("Operating bank", extra_bank="Reserve bank", inventory=False), _liabilities(),
        _equity("Fund balances", ("3100", "Operating fund balance", "retained_earnings"),
                ("3200", "Reserve fund balance", None)),
        [A("4000", "Income", "INCOME", placeholder=True),
         A("4100", "Assessments", "INCOME", "4000"),
         A("4150", "Special assessments", "INCOME", "4000"),
         A("4200", "Other income", "INCOME", "4000"),
         A("6000", "Expenses", "EXPENSE", placeholder=True),
         A("6100", "Maintenance", "EXPENSE", "6000"),
         A("6200", "Office and administration", "EXPENSE", "6000"),
         A("6300", "Repairs and maintenance", "EXPENSE", "6000", role="repairs_maintenance"),
         A("6350", "Reserve expenditures", "EXPENSE", "6000"),
         A("6400", "Depreciation", "EXPENSE", "6000", role="depreciation_expense"),
         A("6500", "Interest", "EXPENSE", "6000", role="interest_expense")]),
    "nonprofit": _chart(
        _assets("Operating bank", inventory=False), _liabilities(),
        _equity("Net assets",
                ("3100", "Net assets without donor restrictions", "retained_earnings"),
                ("3200", "Net assets with donor restrictions", None)),
        [A("4000", "Revenue and support", "INCOME", placeholder=True),
         A("4100", "Contributions without donor restrictions", "INCOME", "4000"),
         A("4150", "Contributions with donor restrictions", "INCOME", "4000"),
         A("4200", "Grants", "INCOME", "4000"),
         A("4300", "Program service revenue", "INCOME", "4000"),
         A("4400", "Other income", "INCOME", "4000"),
         A("6000", "Expenses", "EXPENSE", placeholder=True),
         A("6100", "Program services", "EXPENSE", "6000"),
         A("6200", "Management and general", "EXPENSE", "6000"),
         A("6250", "Fundraising", "EXPENSE", "6000"),
         A("6300", "Repairs and maintenance", "EXPENSE", "6000", role="repairs_maintenance"),
         A("6400", "Depreciation", "EXPENSE", "6000", role="depreciation_expense"),
         A("6500", "Interest", "EXPENSE", "6000", role="interest_expense")]),
    "government": _chart(
        _assets("General fund bank", inventory=False), _liabilities(),
        _equity("Fund balances", ("3100", "Nonspendable fund balance", None),
                ("3150", "Restricted fund balance", None),
                ("3200", "Committed fund balance", None),
                ("3250", "Assigned fund balance", None),
                ("3300", "Unassigned fund balance", "retained_earnings")),
        [A("4000", "Revenues", "INCOME", placeholder=True),
         A("4100", "Property taxes", "INCOME", "4000"),
         A("4150", "Intergovernmental revenue", "INCOME", "4000"),
         A("4200", "Charges for services", "INCOME", "4000"),
         A("4300", "Other revenue", "INCOME", "4000"),
         A("6000", "Expenditures", "EXPENSE", placeholder=True),
         A("6100", "General government", "EXPENSE", "6000"),
         A("6150", "Public safety", "EXPENSE", "6000"),
         A("6200", "Public works", "EXPENSE", "6000"),
         A("6250", "Capital outlay", "EXPENSE", "6000"),
         A("6300", "Repairs and maintenance", "EXPENSE", "6000", role="repairs_maintenance"),
         A("6400", "Depreciation", "EXPENSE", "6000", role="depreciation_expense"),
         A("6500", "Debt service interest", "EXPENSE", "6000", role="interest_expense")]),
})

# Organizations whose owners are taxed on business income themselves, so
# federal income tax paid from the business is an owner distribution.
# "business" has no tax type, so it is neither pass-through nor a C corporation;
# reports leave its federal tax unchanged and say a tax type is needed.
PASS_THROUGH = frozenset({"sole_proprietorship", "partnership", "s_corporation"})


def roles_for(template):
    """Map each role to the account codes that carry it in a chart."""
    result = {}
    for account in TEMPLATES[template]:
        if account.role:
            result.setdefault(account.role, []).append(account.code)
    return result

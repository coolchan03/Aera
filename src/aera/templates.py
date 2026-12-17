"""Empty starter charts. Account names do not implement industry compliance."""
from dataclasses import dataclass
from types import MappingProxyType

@dataclass(frozen=True)
class TemplateAccount:
    code: str
    name: str
    account_type: str
    parent_code: str | None = None
    placeholder: bool = False

def _chart(bank, equity, income, expense, *, extra_bank=None, extra=()):
    accounts = [
        TemplateAccount("1000", "Assets", "ASSET", placeholder=True),
        TemplateAccount("1010", bank, "BANK", "1000"),
        TemplateAccount("1020", "Cash on hand", "CASH", "1000"),
        TemplateAccount("1100", "Accounts receivable", "RECEIVABLE", "1000"),
        TemplateAccount("1200", "Equipment", "ASSET", "1000"),
        TemplateAccount("2000", "Liabilities", "LIABILITY", placeholder=True),
        TemplateAccount("2010", "Accounts payable", "PAYABLE", "2000"),
        TemplateAccount("2100", "Credit card", "CREDIT", "2000"),
        TemplateAccount("2200", "Loans payable", "LIABILITY", "2000"),
        TemplateAccount("3000", equity, "EQUITY", placeholder=True),
        TemplateAccount("3100", "Opening equity", "EQUITY", "3000"),
        TemplateAccount("3200", "Accumulated results", "EQUITY", "3000"),
        TemplateAccount("4000", "Income", "INCOME", placeholder=True),
        TemplateAccount("4100", income, "INCOME", "4000"),
        TemplateAccount("4200", "Other income", "INCOME", "4000"),
        TemplateAccount("5000", "Expenses", "EXPENSE", placeholder=True),
        TemplateAccount("5100", expense, "EXPENSE", "5000"),
        TemplateAccount("5200", "Office and administration", "EXPENSE", "5000"),
    ]
    if extra_bank:
        accounts.insert(3, TemplateAccount("1030", extra_bank, "BANK", "1000"))
    for account in extra:
        index = next((position for position, item in enumerate(accounts)
                      if item.code > account.code), len(accounts))
        accounts.insert(index, account)
    return tuple(accounts)

TEMPLATES = MappingProxyType({
    "business": _chart("Operating bank", "Equity", "Sales", "Operating expenses",
                       extra=(TemplateAccount("1210", "Accumulated depreciation", "ASSET", "1000"),
                              TemplateAccount("1250", "Right-of-use assets", "ASSET", "1000"),
                              TemplateAccount("1300", "Loan escrow", "ASSET", "1000"),
                              TemplateAccount("2300", "Lease liabilities", "LIABILITY", "2000"),
                              TemplateAccount("4300", "Gain on asset disposal", "INCOME", "4000"),
                              TemplateAccount("5300", "Interest expense", "EXPENSE", "5000"),
                              TemplateAccount("5400", "Depreciation expense", "EXPENSE", "5000"),
                              TemplateAccount("5500", "Lease and rent expense", "EXPENSE", "5000"),
                              TemplateAccount("5600", "Loss on asset disposal", "EXPENSE", "5000"))),
    "hoa": _chart("Operating bank", "Fund balances", "Assessments",
                  "Maintenance", extra_bank="Reserve bank",
                  extra=(TemplateAccount("3300", "Operating fund", "EQUITY", "3000"),
                         TemplateAccount("3400", "Reserve fund", "EQUITY", "3000"))),
    "nonprofit": _chart("Operating bank", "Net assets", "Contributions",
                        "Program expenses",
                        extra=(TemplateAccount("4300", "Contributions with donor restrictions",
                                               "INCOME", "4000"),
                               TemplateAccount("4400", "Released from donor restrictions",
                                               "INCOME", "4000"),
                               TemplateAccount("4410", "Released to net assets without restrictions",
                                               "INCOME", "4000"))),
    "government": _chart("General fund bank", "Fund balances", "Revenues",
                         "Expenditures"),
})

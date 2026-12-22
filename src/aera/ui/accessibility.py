"""Spoken names for controls that have no visible label of their own, one entry per screen."""

NAMES = {
    "DashboardPage": {"tasks": "Tasks needing attention"},
    "AccountsPage": {"filter": "Filter accounts"},
    "RegisterPage": {"search": "Search transactions", "date_from": "Show from date", "date_to": "Show to date",
                     "entry_date": "New entry date", "entry_description": "New entry description",
                     "entry_deposit": "New entry deposit", "entry_withdrawal": "New entry withdrawal",
                     "account": "Register account", "entry_transfer": "New entry transfer account",
                     "table": "Transaction register"},
    "BankingPage": {"table": "Bank lines"},
    "PartiesPage": {"table": "Customers and vendors"},
    "DocumentsPage": {"table": "Invoices and bills"},
    "ReportsPage": {"template_name": "Template name", "table": "Report"},
    "PayrollPage": {"role_table": "Payroll journal accounts", "table": "Pay runs"},
    "BudgetsPage": {"name_edit": "Budget name", "reason_edit": "Reason for the change",
                    "budget_choice": "Budget", "version_choice": "Budget version", "variance": "Budget variance",
                    "lines": "Budget lines"},
    "TaxesPage": {"year": "Tax year", "wages": "Wages per employee", "table": "Estimated taxes"},
    "AttachmentsPage": {"table": "Attachments"},
    "BackupPage": {"table": "Backups"},
    "ChecksPage": {"payee": "Payee", "amount": "Amount", "memo": "Memo", "day": "Check date",
                   "account_name": "Expense account", "first_number": "First check number",
                   "offset_x": "Move right in millimetres", "offset_y": "Move down in millimetres"},
}


def name_controls(page):
    for attribute, spoken in NAMES.get(type(page).__name__, {}).items():
        widget = getattr(page, attribute, None)
        if widget is not None and not widget.accessibleName():
            widget.setAccessibleName(spoken)

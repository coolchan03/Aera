"""Main window: menu bar, collapsible navigation, tabbed workspace, company status bar.

Widgets only call services in aera.ui.services and settings in aera.ui.settings.
"""
from dataclasses import replace
from datetime import date
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import (QToolBar, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton,
                               QSplitter, QTableWidget, QTableWidgetItem, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from aera import __version__, encryption, security
from aera.storage import CompanyStore
from aera import account_view, bank_review, list_status
from aera.account_merge import FAMILIES
from aera.account_changes import EDITABLE_TYPES
from aera.engine import NativeEngineError, NativeRuntimeUnavailable
from aera.upgrade_copy import try_copy
from aera.icons import TOOLBAR
from aera.ui.icon_art import icon
from aera.ui import entry_service, recovery, register, services, theme as ui_theme
from aera.ui.banking import BankingPage
from aera.ui.home_page import HomePage
from aera.ui.work_area import WorkArea
from aera.ui.backup_page import BackupPage
from aera.ui.assets_page import AssetsLoansPage
from aera.ui.attachments_page import AttachmentsPage
from aera.ui.budgets_page import BudgetsPage
from aera.ui.taxes_page import TaxesPage
from aera.ui.accessibility import name_controls
from aera.ui.inventory_page import InventoryPage
from aera.ui.rules_page import RulesPage
from aera.ui import worksheets
from aera.ui.employees_page import EmployeesPage, EmployerRatesPage, OpeningPayrollPage, DelawareDepositsPage, PayoffPage, PeriodLockPage, ExchangePage, LoanApprovalPage
from aera.ui.checks_page import ChecksPage
from aera.ui.ai_page import AIPage
from aera.ui.tax_forms_page import TaxFormsPage
from aera.ui.services import EngineUnavailable
from aera.ui.dialogs import COMPANY_FILTER, CompanySwitcher
from aera.ui.payroll_page import PayrollPage
from aera.ui.receivables_pages import DocumentsPage, PartiesPage
from aera.ui.reports_page import ReportsPage
from aera.ui.settings_page import SettingsPage
from aera.ui.settings import Settings, SettingsError, load_settings, save_settings, with_recent_company

# (navigation label, key, what is missing when not built)
NAV = (
    ("Home", "home", "bank lines to review, workflow and balances"),
    ("Dashboard", "dashboard", "balances, income and expenses from the report functions, recent transactions, tasks"),
    ("Chart of accounts", "accounts", "account create/edit and hierarchy; needs an account list read from the engine"),
    ("Transactions", "transactions", "register and journal entry screens over the posting boundary"),
    ("Banking", "banking", "feed review: categorise, match to entry, post, reconcile (controlled engine)"),
    ("Customers and vendors", "parties", "customer and vendor contact records"),
    ("Invoices and bills", "documents", "invoice, bill, payment and deposit records (not posted to a ledger)"),
    ("Reports", "reports", "P&L, balance sheet, general ledger, trial balance and cash flow screens"),
    ("Payroll", "payroll", "pay-run creation, correction and reversal screens"),
    ("Company", "company", "company details"),
    ("Budgets", "budgets", "budget and forecast screens over the existing budgets module"),
    ("Taxes", "taxes", "employer payroll tax estimate from the draft table; not for filing"),
    ("Tax forms", "taxforms", "2026 federal payroll forms and 1099-NEC"),
    ("Inventory", "inventory", "stock costing"),
    ("Rules and recurring", "rules", "bank rules and recurring items"),
    ("AI assistant", "ai", "AI proposals you approve"),
    ("Employees", "employees", "saved employees for pay runs"),
    ("Employer rates", "employerrates", "dated unemployment rates"),
    ("Payroll before Aera", "openingpayroll", "this year's wages and tax paid before this file"),
    ("Exchange gain or loss", "exchange", "Foreign currency differences"),
    ("Lock a period", "periodlock", "Preview a period and lock it"),
    ("Loan payment approval", "loanapproval", "Require a second person for loan payments"),
    ("Loan payoff", "payoffquote", "What it would take to pay a loan off on a date"),
    ("Delaware withholding", "dewithholding", "Delaware filing frequency and due dates"),
    ("Checks", "checks", "write and print checks"),
    ("Variable-rate loans", "loanrates", "rate-change schedules"),
    ("Accruals", "accruals", "prepaid and accrual schedules"),
    ("Forecasts", "forecasts", "customer and vendor forecasts"),
    ("Workpapers", "workpapers", "review notes"),
    ("Owners", "owners", "owners, partners and shareholders"),
    ("Taxora export", "taxora", "send the books to Taxora for the tax return"),
    ("Estimates and orders", "orders", "nonposting estimates and purchase orders"),
    ("Mileage", "mileage", "vehicles and trips"),
    ("Sales receipt", "salesreceipt", "sales paid on the spot"),
    ("Finance charges", "financecharge", "late-payment charges"),
    ("Copy invoice or bill", "copydoc", "duplicate a transaction"),
    ("Memorized transactions", "memorized", "scheduled invoices, bills and entries"),
    ("Pay bills", "paybills", "pay several bills at once"),
    ("Reconcile a statement", "statementreconcile", "tick entries against a bank or card statement"),
    ("Credits on account", "partycredits", "vendor and customer credits, and deposits not yet applied"),
    ("Pay sales tax", "paysalestax", "record sales tax paid to the agency"),
    ("Cancel a sales receipt", "cancelreceipt", "refund a receipt and reverse the sale"),
    ("Make deposits", "deposits", "deposit money you are holding"),
    ("Post depreciation", "bookdepreciation", "book depreciation to the ledger"),
    ("Sell or scrap an asset", "assetdisposal", "remove an asset from the books"),
    ("Receive payments", "receivepayments", "one payment across several invoices"),
    ("Products and services", "products", "usual prices and accounts"),
    ("Price levels", "pricelevels", "discounts and markups by customer"),
    ("Credit limits", "creditlimits", "customer limits and notes"),
    ("Early-payment discount", "discount", "discounts promised by terms"),
    ("Find", "search", "search transactions, customers and vendors"),
    ("Company information", "businessinfo", "name and address on printed documents"),
    ("Opening balances", "openingbalances", "starting balances for a new company"),
    ("Write off", "writeoff", "bad debts"),
    ("Funds and HOA", "funds", "fund balances and owner accounts"),
    ("Job costing", "jobs", "costs by job"),
    ("Group companies", "group", "intercompany and consolidation"),
    ("Close checklist", "close", "period close tasks"),
    ("Attachments", "attachments", "source documents per transaction: needs attachment storage in the company file"),
    ("Assets and loans", "assets", "fixed-asset and loan register: needs record groups in the company file"),
    ("Backup and restore", "backup", "backup creation and listing over aera.backup; restore to a new file"),
)
# One navigation, in the destinations of design-system/aera/pages/desktop-workspace.md. Same groups as the web app.
NAV_GROUPS = (
    ("Overview", ("home", "dashboard")),
    ("Transactions", ("transactions", "accounts", "checks", "statementreconcile", "attachments", "mileage")),
    ("Import inbox", ("banking", "rules")),
    ("Customers and vendors", ("parties", "documents", "salesreceipt", "financecharge", "copydoc", "memorized",
                               "paybills", "partycredits", "writeoff", "receivepayments", "deposits", "paysalestax", "cancelreceipt", "search",
                               "businessinfo", "openingbalances", "products", "pricelevels", "creditlimits",
                               "discount", "orders")),
    ("Payroll", ("employees", "employerrates", "openingpayroll", "dewithholding", "payroll", "taxforms", "taxes")),
    ("Reports", ("reports", "budgets", "forecasts")),
    ("Accountant tools", ("assets", "bookdepreciation", "assetdisposal", "loanrates", "inventory", "accruals", "jobs", "funds", "group", "close",
                          "payoffquote", "periodlock", "exchange", "loanapproval",
                          "workpapers", "owners", "taxora")),
    ("Settings", ("company", "backup", "ai")),
)
MENUS = ("File", "Edit", "Lists", "Company", "Customers", "Vendors", "Payroll", "Banking", "Reports", "Accountant",
         "Window", "Help")
# Every screen has a place in a menu, so nothing depends on scrolling the navigation. A screen used from two sides,
# such as invoices and bills, is in both menus.
MENU_SCREENS = {
    "Lists": ("accounts", "parties", "products", "pricelevels", "creditlimits", "employees", "memorized", "rules"),
    "Company": ("home", "dashboard", "company", "businessinfo", "openingbalances", "backup", "attachments", "budgets",
                "forecasts", "funds", "group", "mileage", "ai"),
    "Customers": ("parties", "documents", "orders", "salesreceipt", "receivepayments", "deposits", "partycredits",
                  "financecharge", "discount", "writeoff", "cancelreceipt", "copydoc", "paysalestax"),
    "Vendors": ("parties", "documents", "orders", "paybills", "checks", "partycredits", "discount", "inventory"),
    "Payroll": ("employees", "payroll", "employerrates", "openingpayroll", "dewithholding", "taxes", "taxforms"),
    "Banking": ("banking", "transactions", "checks", "deposits", "statementreconcile", "rules"),
    "Reports": ("reports", "dashboard", "budgets", "forecasts"),
    "Accountant": ("assets", "bookdepreciation", "assetdisposal", "loanrates", "payoffquote", "loanapproval",
                   "accruals", "jobs", "exchange", "close", "periodlock", "workpapers", "owners", "taxora"),
}
SHORTCUTS = {"documents": "Ctrl+I", "checks": "Ctrl+W", "transactions": "Ctrl+R", "parties": "Ctrl+J"}

# Shown on the Company page and under Help. Mirrors docs/architecture/v1-scope.md ("Not in v1").
VERSION_SCOPE_NOTICE = (
    "Company file encryption and user roles (admin, manager, user) are available for company files "
    "created with a password and in the Aera web service. The desktop app opens an encrypted company "
    "file with its password. Multi-user access goes through one owning service: open one company "
    "file in one writer at a time, and use the web client for several users."
)


class Navigation(QListWidget):
    """Enter opens the highlighted screen, so the navigation works without a mouse."""
    enter_pressed = Signal(object)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.enter_pressed.emit(self.currentItem())
            return
        super().keyPressEvent(event)


class NotBuiltPage(QWidget):
    def __init__(self, title, missing):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"<h2>{title}</h2>"))
        layout.addWidget(QLabel("Not built yet."))
        layout.addWidget(QLabel(f"Missing: {missing}."))
        layout.addStretch(1)


class CompanyPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.scope = QLabel(VERSION_SCOPE_NOTICE)
        self.scope.setWordWrap(True)
        self.scope.setObjectName("version-scope-notice")
        layout = QVBoxLayout(self)
        layout.addWidget(self.body)
        layout.addStretch(1)
        layout.addWidget(self.scope)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        if ws is None:
            self.body.setText("No company is open. Use File > New company, Open company or Load demo company.")
            return
        s = ws.summary()
        flag = "  (DEMO data)" if s["demo"] else ""
        try:
            secure = ("Encrypted (company password set)" if encryption.is_encrypted(s["path"])
                      else "Plaintext on disk (not encrypted)")
        except OSError as error:
            secure = f"not available ({error})"
        self.body.setText(f"<b>{s['name']}</b>{flag}<br>File: {s['path']}<br>"
                          f"Currency: {s['currency']}<br>Revision: {s['generation']}<br>"
                          f"File encryption: {secure}<br>Aera version: {__version__}")


class DashboardPage(QWidget):
    """Balances, income and expenses from saved postings, plus a task card and a reconciliation card.
    Shows no-data text rather than zeros; a value that cannot be read shows 'not available'."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.tasks = QTableWidget(0, 3)
        self.tasks.setHorizontalHeaderLabels(["Task", "Outstanding", "Note"])
        self.tasks.horizontalHeader().setStretchLastSection(True)
        self.tasks.verticalHeader().setVisible(False)
        self.reconciliation = QLabel()
        self.reconciliation.setWordWrap(True)
        tasks_box = QGroupBox("Tasks")
        tasks_layout = QVBoxLayout(tasks_box)
        tasks_layout.addWidget(self.tasks)
        reconciliation_box = QGroupBox("Reconciliation")
        reconciliation_layout = QVBoxLayout(reconciliation_box)
        reconciliation_layout.addWidget(self.reconciliation)
        layout = QVBoxLayout(self)
        layout.addWidget(self.body)
        layout.addWidget(tasks_box)
        layout.addWidget(reconciliation_box)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        self._refresh_cards(ws)
        if ws is None:
            self.body.setText("No company is open. Use File > New company, Open company or Load demo company.")
            return
        try:
            summary = services.read_dashboard(ws)
        except ValueError as error:
            self.body.setText(f"Dashboard unavailable: {error}")
            return
        flag = " (DEMO data)" if ws.demo else ""
        if not summary["has_data"]:
            self.body.setText(f"<b>{ws.name}</b>{flag}<br>No data yet: nothing has been posted to this company.")
            return
        rows = "".join(f"<li>{acct}: {bal}</li>" for acct, bal in sorted(summary["balances"].items()))
        self.body.setText(
            f"<b>{ws.name}</b>{flag}<br>As of {summary['as_of']}<br>"
            f"Income: {summary['income']}<br>Expenses: {summary['expenses']}<br>"
            f"Net income: {summary['net_income']}<br><b>Balances</b><ul>{rows}</ul>"
            f"<b>Recent</b><ul>" + "".join(f"<li>{r['posted_on']} {r['description']}</li>"
                                          for r in summary["recent"]) + "</ul>")

    def _refresh_cards(self, ws):
        self.tasks.setRowCount(0)
        if ws is None:
            self.reconciliation.setText("No company is open.")
            return
        for task in services.read_tasks(ws, date.today().isoformat()):
            row = self.tasks.rowCount()
            self.tasks.insertRow(row)
            value = "not available" if task["value"] is None else str(task["value"])
            for column, text in enumerate((task["label"], value, task["note"])):
                self.tasks.setItem(row, column, QTableWidgetItem(text))
        self.tasks.resizeColumnsToContents()
        self.reconciliation.setText(self._reconciliation_text(services.read_reconciliation(ws)))

    @staticmethod
    def _reconciliation_text(state):
        if state["status"] == "reconciled":
            return (f"Last reconciliation: statement {state['statement_date']}, "
                    f"difference {state['difference']}.")
        if state["status"] == "not reconciled yet":
            return "Last reconciliation: not reconciled yet."
        return f"Last reconciliation: not available ({state.get('note', 'unknown reason')})."


class HistoryPage(QWidget):
    """Lines for one account from saved postings, with a running balance."""

    def __init__(self, title, lines):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(title))
        table = QTableWidget(len(lines), 4)
        table.setHorizontalHeaderLabels(["Date", "Transaction", "Amount", "Balance"])
        for row, line in enumerate(lines):
            for col, value in enumerate((line["posted_on"], line["transaction_id"],
                                         str(line["amount"]), str(line["balance"]))):
                table.setItem(row, col, QTableWidgetItem(value))
        layout.addWidget(table)
        if not lines:
            layout.addWidget(QLabel("No postings for this account yet."))


class AccountDialog(QDialog):
    """New or edited account. Returns the values to the caller; the caller calls the service."""

    def __init__(self, action, data, account_id=None, parent=None):
        super().__init__(parent)
        self.action = action
        self.account_id = account_id
        self.command_id = str(uuid4())  # one command per dialog: a retry after an error reuses it
        self.setWindowTitle("New account" if action == "create" else "Edit account")
        form = QFormLayout(self)
        chart = data.get("chart") or {}
        current = {a["account_id"]: a for a in chart.get("accounts", [])}
        self.name = QLineEdit()
        self.code = QLineEdit()
        self.kind = QComboBox()
        self.kind.addItems(EDITABLE_TYPES)
        self.parent = QComboBox()
        self.placeholder = QCheckBox("Group account (no postings)")
        form.addRow("Name", self.name)
        form.addRow("Code", self.code)
        form.addRow("Type", self.kind)
        if action == "create":
            self.parent.addItem("(top level)", chart.get("root_id"))
            for account in chart.get("accounts", []):
                if account["placeholder"]:
                    self.parent.addItem(account["name"], account["account_id"])
            form.addRow("Parent", self.parent)
            form.addRow("", self.placeholder)
            groups = {}
            for account in chart.get("accounts", []):
                if account["placeholder"]:
                    groups.setdefault(ui_group(account["account_type"]), account["account_id"])

            def follow_type(kind):
                self.parent.setCurrentIndex(max(self.parent.findData(groups.get(ui_group(kind))), 0))
            self.kind.currentTextChanged.connect(follow_type)
            self.kind.setCurrentText("EXPENSE")
        else:
            target = current.get(account_id, {})
            self.name.setText(target.get("name", ""))
            self.code.setText(target.get("code", ""))
            self.placeholder.setChecked(bool(target.get("placeholder", False)))
            index = self.kind.findText(target.get("account_type", ""))
            self.kind.setCurrentIndex(max(index, 0))
            excluded = {account_id}
            changed = True
            while changed:
                changed = False
                for account in chart.get("accounts", []):
                    if account["parent_id"] in excluded and account["account_id"] not in excluded:
                        excluded.add(account["account_id"])
                        changed = True
            self.parent.addItem("(top level)", chart.get("root_id"))
            for account in chart.get("accounts", []):
                if account["placeholder"] and account["account_id"] not in excluded:
                    self.parent.addItem(account["name"], account["account_id"])
            parent_index = self.parent.findData(target.get("parent_id"))
            self.parent.setCurrentIndex(max(parent_index, 0))
            form.addRow("Parent", self.parent)
            form.addRow("", self.placeholder)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        values = {"name": self.name.text(), "code": self.code.text(), "account_type": self.kind.currentText(),
                  "parent_id": self.parent.currentData(), "placeholder": self.placeholder.isChecked()}
        return values


def ui_group(kind):
    """The statement section an account type belongs to, to suggest its group."""
    return {"BANK": "ASSET", "CASH": "ASSET", "RECEIVABLE": "ASSET", "CREDIT": "LIABILITY",
            "PAYABLE": "LIABILITY"}.get(kind, kind)


def add_account(window, parent=None):
    """New-account dialog used by the chart and by every account box. Returns the new account ID, or None."""
    try:
        account_view.check_account_change(window.workspace, "create")
        dialog = AccountDialog("create", services.read_accounts(window.workspace), None, parent)
        while dialog.exec() == QDialog.Accepted:
            try:
                return services.change_account(window.workspace, "create", command_id=dialog.command_id,
                                               **dialog.values()).native_transaction_id
            except ValueError as error:  # keep what was typed
                QMessageBox.warning(dialog, "Account not saved", str(error))
    except (account_view.AccountChangeRefused, PermissionError, EngineUnavailable, NativeRuntimeUnavailable,
            NativeEngineError) as error:
        QMessageBox.warning(parent, "Account not saved", str(error))
    return None


class MergeDialog(QDialog):
    """Choose the account that stays. Says what will happen before anything does."""

    def __init__(self, name, choices, note, parent=None, title="Merge accounts", moves=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        moves = moves or f"Every transaction, bank feed, rule and budget of '{name}' moves to the account you choose"
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Merge '{name}' into:"))
        self.target = QComboBox()
        for identity, label in choices:
            self.target.addItem(label, identity)
        layout.addWidget(self.target)
        text = QLabel(f"{moves}, and '{name}' is removed. {note}This cannot be undone; make a backup first if unsure.")
        text.setWordWrap(True)
        layout.addWidget(text)
        buttons = QDialogButtonBox()
        buttons.addButton(title, QDialogButtonBox.AcceptRole)
        buttons.addButton("Keep both", QDialogButtonBox.RejectRole).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class AccountsPage(QWidget):
    """Chart of accounts grouped by type. Double-click opens history. New account and Edit account use the
    native engine for a real company; the demo and companies without an engine are refused."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name or id")
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Account"])
        self.tree.itemDoubleClicked.connect(self._open_history)
        self.filter.textChanged.connect(lambda _text: self.refresh())
        self.create_button = QPushButton("New account")
        self.edit_button = QPushButton("Edit account")
        self.delete_button = QPushButton("Delete account")
        self.import_button = QPushButton("Import chart...")
        self.create_button.clicked.connect(lambda: self._change("create"))
        self.edit_button.clicked.connect(lambda: self._change("edit"))
        self.delete_button.clicked.connect(self._delete)
        self.import_button.clicked.connect(self._import_chart)
        self.merge_button = QPushButton("Merge into...")
        self.merge_button.clicked.connect(self._merge)
        self.active_button = QPushButton("Make inactive")
        self.active_button.clicked.connect(self._toggle_active)
        self.show_inactive = QCheckBox("Show inactive")
        self.show_inactive.toggled.connect(lambda _on: self.refresh())
        self.tree.currentItemChanged.connect(lambda _new, _old: self._mark_active_button())
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.create_button)
        row.addWidget(self.edit_button)
        row.addWidget(self.delete_button)
        row.addWidget(self.merge_button)
        row.addWidget(self.active_button)
        row.addWidget(self.import_button)
        row.addStretch(1)
        row.addWidget(self.show_inactive)
        for widget in (self.filter, self.tree, row, self.notice):
            layout.addLayout(row) if widget is row else layout.addWidget(widget)
        self.refresh()

    def refresh(self):
        self.tree.clear()
        data = services.read_accounts(self.window.workspace)
        if not data["types"]:
            if self.window.workspace is not None and not self.window.workspace.demo:
                self.notice.setText("This company file has no saved chart of accounts, so none can be shown.")
            else:
                self.notice.setText("No accounts to show. Open a company or load the demo company.")
            return
        self._closed = list_status.inactive(CompanyStore(self.window.workspace.path), "accounts")
        shown = {a: kind for a, kind in data["types"].items() if self.show_inactive.isChecked() or a not in self._closed}
        names = {a: f"{name} (inactive)" if a in self._closed else name for a, name in data["names"].items()}
        for group in account_view.group_accounts(shown, names, self.filter.text()):
            parent = QTreeWidgetItem([group["type"]])
            self.tree.addTopLevelItem(parent)
            for account in group["accounts"]:
                child = QTreeWidgetItem([account["name"]])
                child.setData(0, Qt.UserRole, account["id"])
                parent.addChild(child)
            parent.setExpanded(True)

    def _selected(self):
        item = self.tree.currentItem()
        return None if item is None else item.data(0, Qt.UserRole)

    def _mark_active_button(self):
        self.active_button.setText("Make active" if self._selected() in getattr(self, "_closed", ()) else
                                   "Make inactive")

    def _merge(self):
        ws, source = self.window.workspace, self._selected()
        try:
            account_view.check_account_change(ws, "merge")
            if source is None:
                self.notice.setText("Select the account to merge away first.")
                return
            data = services.read_accounts(ws)
            family = next((f for f in FAMILIES if data["types"][source] in f), ())
            choices = [(a, n) for a, n, kind in entry_service.accounts(ws) if kind in family and a != source]
            if not choices:
                self.notice.setText("There is no other active account of this kind to merge into.")
                return
            book = bank_review.read_book(CompanyStore(ws.path))
            fed = book is not None and book.bank_account_id == source
            dialog = MergeDialog(data["names"][source], choices,
                                 "Its bank feed keeps working in the account you choose. " if fed else "", self)
            if dialog.exec() == QDialog.Accepted:
                self.do_merge(source, dialog.target.currentData())
        except account_view.AccountChangeRefused as error:
            self.notice.setText(str(error))

    def do_merge(self, source, target):
        try:
            services.merge_accounts(self.window.workspace, source, target)
        except (ValueError, PermissionError, EngineUnavailable, NativeRuntimeUnavailable, NativeEngineError) as error:
            self.notice.setText(f"Accounts not merged: {error}")
            return
        self.refresh()
        self.notice.setText("Accounts merged. Every transaction and the bank feed moved with it.")

    def _toggle_active(self):
        ws, account_id = self.window.workspace, self._selected()
        if account_id is None:
            self.notice.setText("Select an account first.")
            return
        try:
            if account_id in self._closed:
                self.do_set_active(account_id, True)
                return
            found = services.account_closing(ws, account_id)
            name = services.read_accounts(ws)["names"][account_id]
            close_to = None
            if found["needs_closing"]:
                choices = [(a, n) for a, n, _k in entry_service.accounts(ws) if a != account_id]
                labels = ["Leave the balance where it is"] + [n for _a, n in choices]
                equity = next((i + 1 for i, (_a, n) in enumerate(choices) if "equity" in n.lower()), 0)
                picked, ok = QInputDialog.getItem(
                    self, "Make inactive",
                    f"'{name}' still has a balance of {abs(found['balance']):,.2f}. Aera can move it to another account "
                    f"on {found['last']}, the date of its last transaction. Move it to:", labels, equity, False)
                if not ok:
                    return
                index = labels.index(picked)
                close_to = choices[index - 1][0] if index else None
            self.do_set_active(account_id, False, close_to)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Nothing was changed: {error}")

    def do_set_active(self, account_id, active, close_to=None):
        services.set_account_active(self.window.workspace, account_id, active, close_to=close_to)
        closed = list_status.inactive(CompanyStore(self.window.workspace.path), "accounts").get(account_id)
        self.refresh()
        self.notice.setText("Account is active again." if active else
                            "Account is inactive" + (f" as of {closed}, its last transaction" if closed else "") +
                            ". It is no longer offered when you enter transactions.")

    def _open_history(self, item, _column):
        account_id = item.data(0, Qt.UserRole)
        if account_id is None:
            return
        data = services.read_accounts(self.window.workspace)
        lines = account_view.account_history(data["postings"], account_id)
        page = HistoryPage(f"History: {data['names'].get(account_id, account_id)}", lines)
        self.window.tabs.addTab(page, "History")
        self.window.tabs.setCurrentWidget(page)

    def _change(self, action):
        workspace = self.window.workspace
        selected = self.tree.currentItem()
        account_id = selected.data(0, Qt.UserRole) if selected is not None else None
        try:
            account_view.check_account_change(workspace, action)
            if action == "edit" and account_id is None:
                self.notice.setText("Select an account in the list to edit it.")
                return
            data = services.read_accounts(workspace)
            dialog = AccountDialog(action, data, account_id, self)
            if dialog.exec() != QDialog.Accepted:
                return
            services.change_account(workspace, action, command_id=dialog.command_id,
                                    account_id=dialog.account_id, **dialog.values())
        except account_view.AccountChangeRefused as error:
            self.notice.setText(str(error))
            return
        except (ValueError, PermissionError, EngineUnavailable, NativeRuntimeUnavailable,
                NativeEngineError) as error:
            self.notice.setText(f"Account not saved: {error}")
            return
        self.notice.setText("Account saved and read back from the native engine.")
        self.refresh()

    def _delete(self):
        workspace = self.window.workspace
        selected = self.tree.currentItem()
        account_id = selected.data(0, Qt.UserRole) if selected is not None else None
        try:
            account_view.check_account_change(workspace, "delete")
            if account_id is None:
                self.notice.setText("Select an account in the list to delete it.")
                return
            data = services.read_accounts(workspace)
            name = data["names"].get(account_id, account_id)
            answer = QMessageBox.question(
                self, "Delete account",
                f"Delete the account '{name}'? This cannot be undone. Accounts with postings or child accounts "
                "are refused.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
            services.delete_account(workspace, account_id)
        except account_view.AccountChangeRefused as error:
            self.notice.setText(str(error))
            return
        except (ValueError, PermissionError, EngineUnavailable, NativeRuntimeUnavailable,
                NativeEngineError) as error:
            self.notice.setText(f"Account not deleted: {error}")
            return
        self.notice.setText("Account deleted and read back from the native engine.")
        self.refresh()

    def _import_chart(self):
        workspace = self.window.workspace
        try:
            account_view.check_account_change(workspace, "import")
            path, _filter = QFileDialog.getOpenFileName(self, "Import chart of accounts", "",
                                                        "Chart files (*.csv)")
            if not path:
                return
            from aera.chart_import import parse_chart_csv
            try:
                text = Path(path).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as error:
                raise ValueError(f"The chart file cannot be read: {error}") from None
            rows = parse_chart_csv(text)
            services.import_chart(workspace, rows)
        except account_view.AccountChangeRefused as error:
            self.notice.setText(str(error))
            return
        except (ValueError, PermissionError, EngineUnavailable, NativeRuntimeUnavailable,
                NativeEngineError) as error:
            self.notice.setText(f"Chart not imported: {error}. Nothing was imported.")
            return
        self.notice.setText(f"Imported {len(rows)} account(s) and read them back from the native engine.")
        self.refresh()


class MainWindow(QMainWindow):
    def __init__(self, config_folder, engine=None):
        super().__init__()
        self.config_folder = Path(config_folder)
        self.engine = engine
        self.workspace = None
        self.pages = {}
        try:
            self.settings = load_settings(self.config_folder)
        except SettingsError:
            self.settings = Settings()
        self._build_menus()
        self._build_body()
        self._status = QLabel()
        self.statusBar().addPermanentWidget(self._status)
        app = QApplication.instance()
        if app is not None:
            try:
                app.styleHints().colorSchemeChanged.connect(self._system_scheme_changed)
            except AttributeError:
                pass
        self.apply_appearance()
        self.refresh_chrome()

    # --- construction -------------------------------------------------
    def _build_menus(self):
        bar = self.menuBar()
        self.menus = {}
        for name in MENUS:
            self.menus[name] = bar.addMenu(name)
        actions = {
            "File": [("New company...", self.new_company_requested, "Ctrl+N"),
                     ("Open company...", self.open_company_requested, "Ctrl+O"),
                     ("Switch company...", self.switch_company_requested, "Ctrl+Shift+O"),
                     ("Open test company", self.open_test_company, ""),
                     ("Load demo company", self.load_demo_company, ""),
                     ("Rename company...", self.rename_company_requested, ""),
                     ("Close company", self.close_company, ""),
                     ("Settings...", self.open_settings_page, "Ctrl+,"),
                     ("Quit", self.close, "Ctrl+Q")],
            "Window": [("Another window of this screen", self.open_another, "Ctrl+Shift+N"),
                       ("Side by side", lambda: self.tabs.show_windows("tile"), "Ctrl+Shift+T"),
                       ("Cascade", lambda: self.tabs.show_windows("cascade"), ""),
                       ("Show as tabs", self.tabs_requested, ""),
                       ("Move this screen to its own window", self.separate_current, "Ctrl+Shift+D"),
                       ("Close this screen", self.close_current, "Ctrl+F4"),
                       ("Toggle navigation", self.toggle_navigation),
                       ("Save workspace...", self.save_workspace_requested),
                       ("Open workspace...", self.open_workspace_requested)],
            "Help": [("About Aera", self.show_about), ("What is not in this version", self.show_version_scope)],
            "Edit": [("Find...", lambda: self.open_page("search"), "Ctrl+F"),
                     ("Use system theme", lambda: self.set_theme("system")),
                     ("Use light theme", lambda: self.set_theme("light")),
                     ("Use dark theme", lambda: self.set_theme("dark"))],
        }
        for menu, items in actions.items():
            for label, handler, *rest in items:
                action = self.menus[menu].addAction(label, handler)
                if rest and rest[0]:
                    action.setShortcut(rest[0])
        labels = {key: label for label, key, _ in NAV}
        for menu, keys in MENU_SCREENS.items():
            for key in keys:
                action = self.menus[menu].addAction(labels[key], lambda k=key: self.open_page(k))
                if SHORTCUTS.get(key) and menu != "Vendors":  # one shortcut, shown where it is first listed
                    if not any(a.shortcut().toString() == SHORTCUTS[key] for m in self.menus.values()
                               for a in m.actions() if a is not action):
                        action.setShortcut(SHORTCUTS[key])
        self.open_screens = self.menus["Window"].addSection("Open screens")
        self.menus["Window"].aboutToShow.connect(self._list_open_screens)

    def _build_toolbar(self):
        """One-click access to everyday tasks, along the top."""
        bar = QToolBar("Toolbar")
        bar.setObjectName("toolbar")
        bar.setMovable(False)
        bar.setIconSize(QSize(24, 24))
        bar.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        for label, key, art in TOOLBAR:
            action = bar.addAction(icon(art, 24), label)
            action.triggered.connect(lambda _checked=False, k=key: self.open_page(k))
        self.addToolBar(bar)
        self.toolbar = bar

    def _build_body(self):
        self.nav = Navigation()
        self.nav.setObjectName("navigation")
        self.nav.setMinimumWidth(232)
        self.nav.setMaximumWidth(272)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        labels = {key: label for label, key, _ in NAV}
        for title, keys in NAV_GROUPS:
            heading = QListWidgetItem(title)
            heading.setFlags(Qt.NoItemFlags)  # a heading: arrow keys and clicks pass over it
            self.nav.addItem(heading)
            for key in keys:
                item = QListWidgetItem(labels[key])
                item.setData(Qt.UserRole, key)
                self.nav.addItem(item)
        self.nav.itemClicked.connect(self._open_nav_item)
        self.nav.enter_pressed.connect(self._open_nav_item)
        self.tabs = WorkArea()
        self.tabs.currentChanged.connect(lambda index: index >= 0 and name_controls(self.tabs.widget(index)))
        self.tabs.currentChanged.connect(self._mark_nav)
        self.tabs.currentChanged.connect(self._refresh_views)
        splitter = QSplitter()
        splitter.addWidget(self.nav)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setCollapsible(0, False)
        splitter.setSizes([252, 900])
        self.setCentralWidget(splitter)
        self._build_toolbar()
        self.splitter = splitter
        self.nav.setVisible(self.settings.nav_visible)
        self.open_page("company")

    # --- navigation and tabs ------------------------------------------
    def _open_nav_item(self, item):
        if item is not None and item.data(Qt.UserRole):
            self.open_page(item.data(Qt.UserRole))

    def _mark_nav(self, index):
        """Keep the navigation showing the screen in front, however it was opened."""
        name = self.tabs.widget(index).objectName() if index >= 0 else ""
        for row in range(self.nav.count()):
            if name and self.nav.item(row).data(Qt.UserRole) == name:
                self.nav.setCurrentRow(row)
                return

    def close_current(self):
        index = self.tabs.currentIndex()
        if index >= 0:
            self.tabs.removeTab(index)

    def _list_open_screens(self):
        """The Window menu ends with every open screen, the one in front marked."""
        menu = self.menus["Window"]
        actions = menu.actions()
        for action in actions[actions.index(self.open_screens) + 1:]:
            menu.removeAction(action)
        labels = {key: label for label, key, _ in NAV}
        for page in self.tabs.pages():
            index = self.tabs.indexOf(page)
            title = self.tabs.tabText(index) if index >= 0 else labels.get(page.objectName(), "Screen")
            action = menu.addAction(title, lambda p=page: self.tabs.bring_forward(p))
            action.setCheckable(True)
            action.setChecked(page is self.tabs.currentWidget())

    def open_another(self):
        """A second window of the current screen, for example two registers next to each other."""
        page = self.tabs.currentWidget()
        if page is None or page.objectName() not in {key for _l, key, _m in NAV}:
            self.show_message("This screen opens in one window only.")
            return
        if page.objectName() == "transactions":
            another = register.RegisterPage(self, None)
            another.setObjectName("transactions")
            self.tabs.addTab(another, "Register")
            self.tabs.setCurrentWidget(another)
        else:
            self.open_page(page.objectName(), another=True)
        self.tabs.show_windows("tile")

    def tabs_requested(self):
        self.tabs.show_tabs()

    def separate_current(self):
        if self.tabs.currentWidget() is not None:
            self.tabs.move_to_own_window(self.tabs.currentWidget())

    def _refresh_views(self, _index=0):
        """Redraw open read-only views when the books changed since they were drawn. Entry forms are left alone,
        so nothing half typed is lost."""
        if self.workspace is None:
            return
        try:
            store = CompanyStore(self.workspace.path)
            stamp = (str(self.workspace.path), store.read().generation, store.records_hash())
        except (OSError, ValueError):
            return
        if stamp == getattr(self, "_drawn", None):
            return
        self._drawn = stamp
        for page in self.tabs.pages():
            if page.objectName() in ("home", "dashboard", "accounts", "banking"):
                page.refresh()

    def closeEvent(self, event):
        for window in list(self.tabs.separate):
            window.close()
        super().closeEvent(event)

    def open_page(self, key, another=False):
        for page in () if another else self.tabs.pages():
            if page.objectName() == key:
                self.tabs.bring_forward(page)
                return
        label = next(l for l, k, _ in NAV if k == key)
        if key == "company":
            page = CompanyPage(self)
            self.pages[key] = page
        elif key == "home":
            page = HomePage(self)
            self.pages[key] = page
        elif key == "accounts":
            page = AccountsPage(self)
            self.pages[key] = page
        elif key == "dashboard":
            page = DashboardPage(self)
            self.pages[key] = page
        elif key == "transactions":
            register.open_register(self)
            return
        elif key == "banking":
            page = BankingPage(self)
            self.pages[key] = page
        elif key == "reports":
            page = ReportsPage(self)
            self.pages[key] = page
        elif key == "payroll":
            page = PayrollPage(self)
        elif key == "parties":
            page = PartiesPage(self)
            self.pages[key] = page
        elif key == "documents":
            page = DocumentsPage(self)
            self.pages[key] = page
        elif key == "budgets":
            page = BudgetsPage(self)
            self.pages[key] = page
        elif key == "backup":
            page = BackupPage(self)
            self.pages[key] = page
        elif key == "taxes":
            page = TaxesPage(self)
            self.pages[key] = page
        elif key == "taxforms":
            page = TaxFormsPage(self)
            self.pages[key] = page
        elif key in worksheets.PAGES:
            page = worksheets.PAGES[key](self)
            self.pages[key] = page
        elif key == "ai":
            page = AIPage(self)
            self.pages[key] = page
        elif key == "employees":
            page = EmployeesPage(self)
            self.pages[key] = page
        elif key == "employerrates":
            page = EmployerRatesPage(self)
            self.pages[key] = page
        elif key == "openingpayroll":
            page = OpeningPayrollPage(self)
            self.pages[key] = page
        elif key == "loanapproval":
            page = LoanApprovalPage(self)
        elif key == "exchange":
            page = ExchangePage(self)
        elif key == "periodlock":
            page = PeriodLockPage(self)
        elif key == "payoffquote":
            page = PayoffPage(self)
        elif key == "dewithholding":
            page = DelawareDepositsPage(self)
            self.pages[key] = page
        elif key == "checks":
            page = ChecksPage(self)
            self.pages[key] = page
        elif key == "inventory":
            page = InventoryPage(self)
            self.pages[key] = page
        elif key == "rules":
            page = RulesPage(self)
            self.pages[key] = page
        elif key == "assets":
            page = AssetsLoansPage(self)
            self.pages[key] = page
        elif key == "attachments":
            page = AttachmentsPage(self)
            self.pages[key] = page
        else:
            missing = next(m for _, k, m in NAV if k == key)
            page = NotBuiltPage(label, missing)
        page.setObjectName(key)
        self.tabs.addTab(page, label)
        self.tabs.setCurrentWidget(page)

    def refresh_receivables(self):
        """Refresh the customer, vendor and invoice screens after any change or company switch."""
        for key in ("home", "accounts", "parties", "documents", "budgets", "backup", "attachments", "taxforms",
                    "inventory", "rules", "employees", "employerrates", "openingpayroll", "dewithholding", "payoffquote", "periodlock", "exchange", "loanapproval", "checks", "ai",
                    *worksheets.PAGES):
            if key in self.pages:
                self.pages[key].refresh()

    # --- saved workspaces: which screens are open and which is in front ---------------------
    def _saved_workspaces(self):
        out = {}
        for entry in self.settings.workspaces:
            parts = entry.split("|")
            if len(parts) == 3:
                out[parts[0]] = (parts[1], [k for k in parts[2].split(",") if k])
        return out

    def workspace_names(self):
        return sorted(self._saved_workspaces())

    def save_workspace(self, name):
        name = name.strip()
        if not name or "|" in name:
            self.show_message("A workspace needs a name without the | character.")
            return
        known = {key for _label, key, _text in NAV}
        keys = [self.tabs.widget(i).objectName() for i in range(self.tabs.count())]
        current = self.tabs.currentWidget().objectName() if self.tabs.count() else ""
        saved = self._saved_workspaces()
        saved[name] = (current, [k for k in keys if k in known])
        self._save(replace(self.settings, workspaces=tuple(
            f"{n}|{c}|{','.join(k)}" for n, (c, k) in sorted(saved.items()))))
        self.show_message(f"Saved workspace {name}.")

    def apply_workspace(self, name):
        entry = self._saved_workspaces().get(name)
        if entry is None:
            self.show_message(f"There is no saved workspace called {name}.")
            return
        current, keys = entry
        known = {key for _label, key, _text in NAV}
        self.tabs.clear()
        for key in keys:
            if key in known:
                self.open_page(key)
        if current in keys and current in known:
            self.open_page(current)

    def save_workspace_requested(self):
        name, ok = QInputDialog.getText(self, "Save workspace", "Name:")
        if ok:
            self.save_workspace(name)

    def open_workspace_requested(self):
        names = self.workspace_names()
        if not names:
            self.show_message("No workspaces are saved yet. Use Window > Save workspace.")
            return
        name, ok = QInputDialog.getItem(self, "Open workspace", "Workspace:", names, 0, False)
        if ok:
            self.apply_workspace(name)

    def toggle_navigation(self):
        visible = self.nav.isHidden()
        self.nav.setVisible(visible)
        self._save(replace(self.settings, nav_visible=visible))

    # --- company lifecycle --------------------------------------------
    def rename_company_requested(self):
        if self.workspace is None:
            self.show_message("No company is open.")
            return
        name, ok = QInputDialog.getText(self, "Rename company", "Name:", text=self.workspace.name)
        if ok:
            self.rename_company(name)

    def rename_company(self, name):
        try:
            self.workspace = services.rename_company(self.workspace, name)
        except (ValueError, PermissionError) as error:
            self.show_message(str(error))
            return
        self.refresh_chrome()
        self.show_message(f"Renamed to {self.workspace.name}.")

    def open_test_company(self):
        """The built-in synthetic company: no password, no sign-in. Built the first time."""
        from aera.ui import sample_company
        if self.engine is None:
            self.show_message("The test company needs the native GnuCash engine. Use Load demo company.")
            return
        folder = Path(self.config_folder) / "test-company"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / sample_company.FILE_NAME
        existed = path.exists()
        if not existed:  # each record is a real engine operation, so this takes a while
            self.show_message("Creating the test company. This can take a minute...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            workspace = sample_company.open_or_create(path, self.engine)
        except Exception as error:  # startup must survive any failure here
            if not existed:
                path.unlink(missing_ok=True)
            self.show_message(f"The test company was not created: {error}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._open(workspace)

    def open_test_company_on_first_run(self):
        if self.engine is not None and not self.settings.recent_companies:
            self.open_test_company()

    def load_demo_company(self):
        self._open(services.load_demo(self.config_folder))

    def open_company_path(self, path):
        self._open(services.open_company(path, self.engine))

    def _start_dir(self):
        folder = self.settings.default_folder
        return folder if folder and Path(folder).is_dir() else str(Path.home())

    def new_company_requested(self):
        if self.engine is None:
            self.show_message("New company needs the native GnuCash engine, which is not configured "
                              "(set AERA_GNUCASH_PYTHON). Nothing was created.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "New company", self._start_dir(), COMPANY_FILTER)
        if not path:
            return
        if not path.lower().endswith(".aera"):
            path += ".aera"
        if Path(path).exists():
            self.show_message(f"{Path(path).name} already exists. Choose a new file name. Nothing was created.")
            return
        name, ok = QInputDialog.getText(self, "New company", "Company name:", text=Path(path).stem)
        if not ok or not name.strip():
            return
        password, ok = QInputDialog.getText(
            self, "Protect the company", "Password that encrypts the file (leave blank for none). "
            "A lost password cannot be recovered:", QLineEdit.Password)
        if not ok:
            return
        if password:
            again, ok = QInputDialog.getText(self, "Protect the company", "Repeat the password:",
                                             QLineEdit.Password)
            if not ok or again != password:
                self.show_message("The passwords did not match. Nothing was created.")
                return
        try:
            workspace = services.create_company(path, name.strip(), self.engine, password=password or None)
        except (services.EngineUnavailable, ValueError, OSError, RuntimeError) as error:
            self.show_message(f"Company was not created: {error}")
            return
        self._open(workspace)

    def open_company_requested(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open company", self._start_dir(), COMPANY_FILTER)
        if path:
            self._open_path_or_report(path)

    def switch_company_requested(self):
        recent = services.existing_recent(self.settings.recent_companies)
        dialog = CompanySwitcher(recent, self._start_dir(), self)
        if dialog.exec() != QDialog.Accepted or not dialog.selected_path:
            return
        self._open_path_or_report(dialog.selected_path)

    def _open_path_or_report(self, path):
        from aera.storage import CompanyLocked
        try:
            try:
                workspace = services.open_company(path, self.engine)
            except CompanyLocked as error:
                password, ok = QInputDialog.getText(self, "Unlock company",
                                                    f"Company password for {Path(path).name}:",
                                                    QLineEdit.Password)
                if not ok:
                    self.show_message("Company was not opened: no password was given.")
                    return False
                workspace = services.open_company(path, self.engine, password=password)
        except (ValueError, OSError) as error:
            self.show_message(f"Could not open {Path(path).name}: {error}")
            return False
        return self._open(workspace)

    def ask_sign_in(self, path):
        """(username, password) from the user, or None when cancelled."""
        name, ok = QInputDialog.getText(self, "Sign in", f"Username for {Path(path).name}:")
        if not ok:
            return None
        password, ok = QInputDialog.getText(self, "Sign in", f"Password for {name}:", QLineEdit.Password)
        return (name, password) if ok else None

    def _sign_in(self, workspace):
        """True when the company may be opened: it has no users, or one signed in."""
        store = CompanyStore(workspace.path)
        if workspace.demo or security.user_count(store) == 0:
            security.sign_out_all()
            return True
        answer = self.ask_sign_in(workspace.path)
        if answer is None:
            self.show_message("Company was not opened: sign-in was cancelled.")
            return False
        try:
            user = security.authenticate(store, *answer)
        except security.SecurityError as error:
            self.show_message(f"Company was not opened: {error}")
            return False
        security.sign_out_all()
        security.sign_in(workspace.path, user)
        return True

    def close_company(self):
        security.sign_out_all()
        self.workspace = None
        for key in ("company", "home"):
            if key in self.pages:
                self.pages[key].refresh()
        self.refresh_chrome()

    def _open(self, workspace):
        if not self._sign_in(workspace):
            return False
        if not workspace.demo:  # before anything in this version can write to the file
            told = try_copy(workspace.path, services.backup_root(self.config_folder))
            if told:
                self.statusBar().showMessage(told, 20000)
        self.workspace = workspace
        if not workspace.demo:
            self._save(with_recent_company(self.settings, workspace.path))
        if "company" in self.pages:
            self.pages["company"].refresh()
        if "dashboard" in self.pages:
            self.pages["dashboard"].refresh()
        if "banking" in self.pages:
            self.pages["banking"].refresh()
        if "reports" in self.pages:
            self.pages["reports"].run()
        self.refresh_receivables()
        self.refresh_chrome()
        self.open_page("home")
        recovery.offer_on_open(self, workspace)
        self._scheduled_backup(workspace)
        return True

    def _scheduled_backup(self, workspace):
        """Take the company's scheduled backup when it is due. A failure is reported, never hidden."""
        if workspace.demo:
            return
        try:
            if services.read_backup_schedule(workspace).get("external_folder"):
                if services.run_backup_schedule(workspace).get("ran"):
                    self.statusBar().showMessage("Scheduled backup taken.", 20000)
        except PermissionError:
            pass  # this user's role may not take backups
        except (ValueError, OSError) as error:
            self.show_message(f"The scheduled backup did not run: {error}")

    # --- appearance and settings --------------------------------------
    def set_theme(self, theme):
        self._save(replace(self.settings, theme=theme))
        self.apply_appearance()

    def set_accent(self, colour):
        self._save(replace(self.settings, accent=colour))
        self.apply_appearance()

    def _system_scheme(self):
        app = QApplication.instance()
        if app is None:
            return "light"
        try:
            return "dark" if app.styleHints().colorScheme() == Qt.ColorScheme.Dark else "light"
        except (AttributeError, TypeError):
            return "light"

    def _system_scheme_changed(self, _scheme):
        if self.settings.theme == "system":
            self.apply_appearance()

    def resolved_theme(self):
        return ui_theme.resolve_theme(self.settings.theme, self._system_scheme())

    def apply_appearance(self):
        """Apply the reviewed design tokens: palette, Fusion style, font and style sheet."""
        name = self.resolved_theme()
        colours = ui_theme.resolved(name, self.settings.accent)
        palette = QPalette()
        roles = {
            QPalette.Window: "background", QPalette.WindowText: "text", QPalette.Base: "surface",
            QPalette.AlternateBase: "surface_alt", QPalette.ToolTipBase: "text",
            QPalette.ToolTipText: "background", QPalette.Text: "text", QPalette.Button: "surface",
            QPalette.ButtonText: "text", QPalette.Highlight: "primary",
            QPalette.HighlightedText: "on_primary", QPalette.Link: "primary",
            QPalette.PlaceholderText: "muted_text", QPalette.Mid: "border",
            QPalette.Midlight: "border", QPalette.Dark: "control_border",
            QPalette.Light: "surface", QPalette.Shadow: "control_border",
        }
        for role, key in roles.items():
            palette.setColor(role, QColor(colours[key]))
        self.setPalette(palette)
        stylesheet = ui_theme.stylesheet(name, self.settings.accent)
        app = QApplication.instance()
        if app is None:
            self.setStyleSheet(stylesheet)
            return
        # Application-wide style, font, palette and sheet change only when the resolved theme changes.
        # Re-applying the sheet for every window would restyle all existing widgets again.
        key = (name, self.settings.accent.upper())
        if getattr(app, "_aera_appearance", None) != key:
            if app.style().objectName().lower() != "fusion":
                app.setStyle("Fusion")
            font = QFont(ui_theme.TOKENS["font"]["body"][0])
            font.setPixelSize(ui_theme.TOKENS["font"]["body_px"])
            app.setFont(font)
            app.setPalette(palette)
            app.setStyleSheet(stylesheet)
            app._aera_appearance = key

    def _save(self, settings):
        self.settings = settings
        save_settings(self.config_folder, settings)

    def apply_settings(self, settings):
        """Save every setting, then apply theme, accent and navigation visibility at once."""
        self._save(settings)
        self.apply_appearance()
        self.nav.setVisible(settings.nav_visible)

    def open_settings_page(self):
        for index in range(self.tabs.count()):
            if self.tabs.widget(index).objectName() == "settings":
                self.tabs.removeTab(index)
                break
        page = SettingsPage(self)
        page.setObjectName("settings")
        self.tabs.addTab(page, "Settings")
        self.tabs.setCurrentWidget(page)

    # --- status and chrome --------------------------------------------
    def refresh_chrome(self):
        ws = self.workspace
        if ws is None:
            self.setWindowTitle("Aera")
            self._status.setText("No company open")
            return
        tag = " [DEMO]" if ws.demo else ""
        self.setWindowTitle(f"Aera - {ws.name}{tag}")
        self._status.setText(f"{ws.name}{tag}  |  {ws.path}")

    def show_about(self):
        QMessageBox.information(self, "About Aera", "Aera desktop shell. Built on GnuCash as the sole ledger.")

    def show_version_scope(self):
        QMessageBox.information(self, "Not in this version", VERSION_SCOPE_NOTICE)

    def show_message(self, text):
        self.statusBar().showMessage(text, 10000)

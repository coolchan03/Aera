"""Main window: menu bar, collapsible navigation, tabbed workspace, company status bar.

Widgets only call services in aera.ui.services and settings in aera.ui.settings.
"""
from dataclasses import replace
from datetime import date
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton,
                               QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from aera import account_view
from aera.account_changes import EDITABLE_TYPES
from aera.engine import NativeEngineError, NativeRuntimeUnavailable
from aera.ui import recovery, register, services
from aera.ui.banking import BankingPage
from aera.ui.backup_page import BackupPage
from aera.ui.assets_page import AssetsLoansPage
from aera.ui.attachments_page import AttachmentsPage
from aera.ui.budgets_page import BudgetsPage
from aera.ui.taxes_page import TaxesPage
from aera.ui.services import EngineUnavailable
from aera.ui.dialogs import COMPANY_FILTER, CompanySwitcher
from aera.ui.payroll_page import PayrollPage
from aera.ui.analytics_page import AnalyticsPage
from aera.ui.audit_page import AuditPage
from aera.ui.prepaid_page import PrepaidPage
from aera.ui.sales_tax_page import SalesTaxPage
from aera.ui.vehicle_page import VehiclePage
from aera.ui.collections_page import CollectionsPage
from aera.ui.time_page import TimePage
from aera.ui.data_transfer_page import DataTransferPage
from aera.ui.donations_page import DonationsPage
from aera.ui.estimates_page import EstimatesPage
from aera.ui.expense_reports_page import ExpenseReportsPage
from aera.ui.forecast_page import ForecastPage
from aera.ui.functional_page import FunctionalPage
from aera.ui.fund_summary_page import FundSummaryPage
from aera.ui.hr_page import HrPage
from aera.ui.inventory_page import InventoryPage
from aera.ui.jobs_page import JobsPage
from aera.ui.leases_page import LeasesPage
from aera.ui.purchases_page import PurchasesPage
from aera.ui.pay_bills_page import PayBillsPage
from aera.ui.payroll_summary_page import PayrollSummaryPage
from aera.ui.state_tax_page import StateTaxPage
from aera.ui.check_print_page import CheckPrintPage
from aera.ui.mobile_sync_page import MobileSyncPage
from aera.ui.tax_forms_page import TaxFormsPage
from aera.ui.period_lock_page import PeriodLockPage
from aera.ui.sales_tax_report_page import SalesTaxReportPage
from aera.ui.search_page import SearchPage
from aera.ui.vendor_tax_page import VendorTaxPage
from aera.ui.receivables_pages import DocumentsPage, PartiesPage
from aera.ui.recurring_docs_page import RecurringDocsPage
from aera.ui.recurring_page import RecurringPage
from aera.ui.reorder_page import ReorderPage
from aera.ui.reports_page import ReportsPage
from aera.ui.report_designer_page import ReportDesignerPage
from aera.ui.closing_page import ClosingPage
from aera.ui.settings_page import SettingsPage
from aera.ui.settings import Settings, SettingsError, load_settings, save_settings, with_recent_company

# (navigation label, key, what is missing when not built)
NAV = (
    ("Dashboard", "dashboard", "balances, income and expenses from the report functions, recent transactions, tasks"),
    ("Chart of accounts", "accounts", "account create/edit and hierarchy; needs an account list read from the engine"),
    ("Transactions", "transactions", "register and journal entry screens over the posting boundary"),
    ("Recurring", "recurring", "memorized transaction templates that post one occurrence at a time"),
    ("Recurring invoices", "recurring_docs", "saved invoice templates that create invoice records on schedule"),
    ("Banking", "banking", "feed review: categorise, match to entry, post, reconcile (controlled engine)"),
    ("Customers and vendors", "parties", "customer and vendor contact records"),
    ("Invoices and bills", "documents", "invoice, bill, payment and deposit records (not posted to a ledger)"),
    ("Estimates", "estimates", "quotes with line items and convert-to-invoice once"),
    ("Pay bills", "pay_bills", "open vendor bills with payment recording and posting"),
    ("Expense reports", "expense_reports", "employee expense reports with an approval workflow, saved in the company file"),
    ("Purchases", "purchases", "purchase orders, vendor credits and paid-now expenses"),
    ("Inventory", "inventory", "items, weighted-average stock value and reorder points"),
    ("Reorder report", "reorder", "low-stock items below their reorder point, with purchase order creation"),
    ("Jobs and projects", "jobs", "jobs, job costs, billing flags and margins saved in the company file"),
    ("Vendor W-9 and 1099", "vendor_tax", "vendor 1099 eligibility, W-9 status and paid totals with a typed threshold"),
    ("Donations", "donations", "donors, gifts, receipts and year-end giving statements"),
    ("Fund summary", "fund_summary", "gift totals by fund and restriction, with posted gift totals"),
    ("Functional expenses", "functional_expenses", "expense pools allocated across program, management and fundraising"),
    ("Collections", "collections", "overdue invoices with reminder letters and email"),
    ("Time", "time", "billable time entries and invoicing unbilled time"),
    ("Export and import", "data_transfer", "IIF export and customer/vendor CSV export and import"),
    ("Search", "search", "read-only search across saved records, documents, items and transactions"),
    ("Reports", "reports", "P&L, balance sheet, general ledger, trial balance and cash flow screens"),
    ("Report designer", "report_designer", "saved custom reports with chosen rows and computed formula rows"),
    ("Closing entries", "closing", "year-end closing entry preview to retained earnings; preview only"),
    ("Analytics", "analytics", "revenue trend, expenses by category, AR/AP aging and cash forecast"),
    ("Forecast", "forecast", "mean of past invoice or bill months, with no growth assumed"),
    ("Payroll", "payroll", "pay-run creation, correction and reversal screens"),
    ("Payroll summary", "payroll_summary", "saved pay-run totals by calendar quarter; no tax form"),
    ("State tax payments", "state_tax", "state wages and state tax withheld from saved pay runs, with payment details you type"),
    ("Check printer", "check_print", "choose a blank check type, fill one check and print a PDF"),
    ("Mobile sync", "mobile_sync", "export and import a sync file for the Aera Mobile Android app"),
    ("Tax forms", "tax_forms", "draft W-2, W-3, 1099-NEC and 1099-MISC worksheets from saved records; not for filing"),
    ("Company", "company", "company details"),
    ("Budgets", "budgets", "budget and forecast screens over the existing budgets module"),
    ("Taxes", "taxes", "employer payroll tax estimate from the draft table; not for filing"),
    ("Sales tax", "sales_tax", "sales tax rates with sources, exemptions and tax collected summary"),
    ("Sales tax report", "sales_tax_report", "tax charged by rate for a period compared with ledger postings"),
    ("Attachments", "attachments", "source documents saved in the company file per transaction"),
    ("Assets and loans", "assets", "saved fixed-asset and loan registers in the company file"),
    ("Prepaid expenses", "prepaid", "prepaid expense schedules saved in the company file"),
    ("Leases", "leases", "lease register classified with the user's own rule thresholds"),
    ("Mileage and vehicles", "vehicles", "vehicles, trips and yearly business-use summaries"),
    ("HR", "hr", "employee directory and paid-time-off ledger saved in the company file"),
    ("Period lock", "period_lock", "view and move forward the calendar lock date, with an audit event"),
    ("Audit log", "audit", "saved audit events and hash-chained entries, with CSV export"),
    ("Backup and restore", "backup", "backup creation and listing over aera.backup; restore to a new file"),
)
MENUS = ("File", "Edit", "Lists", "Banking", "Reports", "Payroll", "Company", "Window", "Help")

# Shown on the Company page and under Help. Mirrors docs/architecture/v1-scope.md ("Not in v1").
VERSION_SCOPE_NOTICE = (
    "Not in this version: file encryption and multi-user access. Company files are saved as plain files "
    "on this computer, and only one user can work in a company file at a time. Encryption and "
    "multi-user access are planned for a later version."
)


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
        self.body.setText(f"<b>{s['name']}</b>{flag}<br>File: {s['path']}<br>"
                          f"Currency: {s['currency']}<br>Revision: {s['generation']}")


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
        accounts = chart.get("accounts", [])
        current = {a["account_id"]: a for a in accounts}
        self.name = QLineEdit()
        self.code = QLineEdit()
        self.kind = QComboBox()
        self.kind.addItems(EDITABLE_TYPES)
        self.parent = QComboBox()
        self.placeholder = QCheckBox("Group account (no postings)")
        form.addRow("Name", self.name)
        form.addRow("Code", self.code)
        form.addRow("Type", self.kind)
        self.parent.addItem("(top level)", chart.get("root_id"))
        excluded = set()
        if action == "edit":
            # The account itself and every descendant are not valid new parents.
            excluded.add(account_id)
            grew = True
            while grew:
                grew = False
                for account in accounts:
                    if account.get("parent_id") in excluded and account["account_id"] not in excluded:
                        excluded.add(account["account_id"])
                        grew = True
        for account in accounts:
            if account["account_id"] in excluded:
                continue
            if action == "create" and not account["placeholder"]:
                continue
            self.parent.addItem(account["name"], account["account_id"])
        target = current.get(account_id, {}) if action == "edit" else {}
        if action == "edit":
            self.name.setText(target.get("name", ""))
            self.code.setText(target.get("code", ""))
            index = self.kind.findText(target.get("account_type", ""))
            self.kind.setCurrentIndex(max(index, 0))
            parent_id = target.get("parent_id")
            parent_index = self.parent.findData(parent_id)
            if parent_index < 0 and parent_id in current:
                self.parent.addItem(current[parent_id]["name"] + " (current parent)", parent_id)
                parent_index = self.parent.findData(parent_id)
            self.parent.setCurrentIndex(max(parent_index, 0))
        self.placeholder.setChecked(bool(target.get("placeholder", False)))
        form.addRow("Parent", self.parent)
        form.addRow("", self.placeholder)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"name": self.name.text(), "code": self.code.text(), "account_type": self.kind.currentText(),
                "parent_id": self.parent.currentData(), "placeholder": self.placeholder.isChecked()}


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
        self.delete_button.clicked.connect(lambda: self._change("delete"))
        self.import_button.clicked.connect(self._on_import_chart)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.create_button)
        row.addWidget(self.edit_button)
        row.addWidget(self.delete_button)
        row.addWidget(self.import_button)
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
        for group in account_view.group_accounts(data["types"], data["names"], self.filter.text()):
            parent = QTreeWidgetItem([group["type"]])
            self.tree.addTopLevelItem(parent)
            for account in group["accounts"]:
                child = QTreeWidgetItem([account["name"]])
                child.setData(0, Qt.UserRole, account["id"])
                parent.addChild(child)
            parent.setExpanded(True)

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
            if action in ("edit", "delete") and account_id is None:
                self.notice.setText(f"Select an account in the list to {action} it.")
                return
            data = services.read_accounts(workspace)
            if action == "delete":
                name = data["names"].get(account_id, account_id)
                answer = QMessageBox.question(self, "Delete account",
                                              f"Delete account {name}? This cannot be undone. "
                                              "Accounts with postings or child accounts are refused.")
                if answer != QMessageBox.Yes:
                    return
                services.change_account(workspace, "delete", command_id=str(uuid4()), account_id=account_id)
            else:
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
        self.notice.setText("Account deleted and read back from the native engine." if action == "delete"
                            else "Account saved and read back from the native engine.")
        self.refresh()

    def do_import_chart(self, csv_text):
        """Import accounts from CSV text through the native create path. Shows the refused row on error."""
        try:
            created = services.import_chart_csv(self.window.workspace, csv_text)
        except (account_view.AccountChangeRefused, ValueError, PermissionError, EngineUnavailable,
                NativeRuntimeUnavailable, NativeEngineError) as error:
            self.notice.setText(f"Chart not imported: {error}")
            self.refresh()
            return None
        self.refresh()
        self.notice.setText(f"Imported {len(created)} account(s), each saved and read back from the native "
                            f"engine.")
        return created

    def _on_import_chart(self):
        try:
            account_view.check_account_change(self.window.workspace, "create")
            path, _ = QFileDialog.getOpenFileName(self, "Import chart of accounts", "", "CSV files (*.csv)")
            if not path:
                return
            try:
                text = Path(path).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as error:
                raise ValueError(f"could not read the file: {error}") from None
            self.do_import_chart(text)
        except (account_view.AccountChangeRefused, ValueError) as error:
            self.notice.setText(f"Chart not imported: {error}")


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
                     ("Load demo company", self.load_demo_company, ""),
                     ("Close company", self.close_company, ""),
                     ("Settings...", self.open_settings_page, "Ctrl+,"),
                     ("Quit", self.close, "Ctrl+Q")],
            "Window": [("Toggle navigation", self.toggle_navigation)],
            "Help": [("About Aera", self.show_about), ("What is not in this version", self.show_version_scope)],
            "Edit": [("Use light theme", lambda: self.set_theme("light")),
                     ("Use dark theme", lambda: self.set_theme("dark"))],
        }
        for menu, items in actions.items():
            for label, handler, *rest in items:
                action = self.menus[menu].addAction(label, handler)
                if rest and rest[0]:
                    action.setShortcut(rest[0])

    def _build_body(self):
        self.nav = QListWidget()
        self.nav.setMaximumWidth(220)
        for label, key, _ in NAV:
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, key)
            self.nav.addItem(item)
        self.nav.itemClicked.connect(lambda item: self.open_page(item.data(Qt.UserRole)))
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self.tabs.removeTab)
        splitter = QSplitter()
        splitter.addWidget(self.nav)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(1, 1)
        self.setCentralWidget(splitter)
        self.splitter = splitter
        self.nav.setVisible(self.settings.nav_visible)
        self.open_page("company")

    # --- navigation and tabs ------------------------------------------
    def open_page(self, key):
        for index in range(self.tabs.count()):
            if self.tabs.widget(index).objectName() == key:
                self.tabs.setCurrentIndex(index)
                return
        label = next(l for l, k, _ in NAV if k == key)
        if key == "company":
            page = CompanyPage(self)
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
        elif key == "recurring":
            page = RecurringPage(self)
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
        elif key == "purchases":
            page = PurchasesPage(self)
            self.pages[key] = page
        elif key == "inventory":
            page = InventoryPage(self)
            self.pages[key] = page
        elif key == "donations":
            page = DonationsPage(self)
            self.pages[key] = page
        elif key == "collections":
            page = CollectionsPage(self)
            self.pages[key] = page
        elif key == "time":
            page = TimePage(self)
            self.pages[key] = page
        elif key == "data_transfer":
            page = DataTransferPage(self)
            self.pages[key] = page
        elif key == "analytics":
            page = AnalyticsPage(self)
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
        elif key == "assets":
            page = AssetsLoansPage(self)
            self.pages[key] = page
        elif key == "attachments":
            page = AttachmentsPage(self)
            self.pages[key] = page
        elif key == "sales_tax":
            page = SalesTaxPage(self)
            self.pages[key] = page
        elif key == "prepaid":
            page = PrepaidPage(self)
            self.pages[key] = page
        elif key == "vehicles":
            page = VehiclePage(self)
            self.pages[key] = page
        elif key == "audit":
            page = AuditPage(self)
            self.pages[key] = page
        elif key == "jobs":
            page = JobsPage(self)
            self.pages[key] = page
        elif key == "leases":
            page = LeasesPage(self)
            self.pages[key] = page
        elif key == "vendor_tax":
            page = VendorTaxPage(self)
            self.pages[key] = page
        elif key == "search":
            page = SearchPage(self)
            self.pages[key] = page
        elif key == "estimates":
            page = EstimatesPage(self)
            self.pages[key] = page
        elif key == "functional_expenses":
            page = FunctionalPage(self)
            self.pages[key] = page
        elif key == "hr":
            page = HrPage(self)
            self.pages[key] = page
        elif key == "sales_tax_report":
            page = SalesTaxReportPage(self)
            self.pages[key] = page
        elif key == "period_lock":
            page = PeriodLockPage(self)
            self.pages[key] = page
        elif key == "recurring_docs":
            page = RecurringDocsPage(self)
            self.pages[key] = page
        elif key == "reorder":
            page = ReorderPage(self)
            self.pages[key] = page
        elif key == "pay_bills":
            page = PayBillsPage(self)
            self.pages[key] = page
        elif key == "expense_reports":
            page = ExpenseReportsPage(self)
            self.pages[key] = page
        elif key == "payroll_summary":
            page = PayrollSummaryPage(self)
            self.pages[key] = page
        elif key == "state_tax":
            page = StateTaxPage(self)
            self.pages[key] = page
        elif key == "check_print":
            page = CheckPrintPage(self)
            self.pages[key] = page
        elif key == "mobile_sync":
            page = MobileSyncPage(self)
            self.pages[key] = page
        elif key == "tax_forms":
            page = TaxFormsPage(self)
            self.pages[key] = page
        elif key == "forecast":
            page = ForecastPage(self)
            self.pages[key] = page
        elif key == "fund_summary":
            page = FundSummaryPage(self)
            self.pages[key] = page
        elif key == "report_designer":
            page = ReportDesignerPage(self)
            self.pages[key] = page
        elif key == "closing":
            page = ClosingPage(self)
            self.pages[key] = page
        else:
            missing = next(m for _, k, m in NAV if k == key)
            page = NotBuiltPage(label, missing)
        page.setObjectName(key)
        self.tabs.addTab(page, label)
        self.tabs.setCurrentWidget(page)

    def refresh_receivables(self):
        """Refresh the customer, vendor and invoice screens after any change or company switch."""
        for key in ("parties", "documents", "budgets", "backup", "attachments"):
            if key in self.pages:
                self.pages[key].refresh()

    def toggle_navigation(self):
        visible = self.nav.isHidden()
        self.nav.setVisible(visible)
        self._save(replace(self.settings, nav_visible=visible))

    # --- company lifecycle --------------------------------------------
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
                              "(set AERA_GNUCASH_PYTHON or add the bundled gnucash-runtime folder). Nothing was created.")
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
        try:
            workspace = services.create_company(path, name.strip(), self.engine)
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
        try:
            workspace = services.open_company(path, self.engine)
        except (ValueError, OSError) as error:
            self.show_message(f"Could not open {Path(path).name}: {error}")
            return False
        self._open(workspace)
        return True

    def close_company(self):
        self.workspace = None
        self.pages.get("company") and self.pages["company"].refresh()
        self.refresh_chrome()

    def _open(self, workspace):
        self.workspace = workspace
        if not workspace.demo:
            self._save(with_recent_company(self.settings, workspace.path))
        if "company" in self.pages:
            self.pages["company"].refresh()
        if "dashboard" in self.pages:
            self.pages["dashboard"].refresh()
        if "banking" in self.pages:
            self.pages["banking"].refresh()
        if "recurring" in self.pages:
            self.pages["recurring"].refresh()
        if "purchases" in self.pages:
            self.pages["purchases"].refresh()
        if "inventory" in self.pages:
            self.pages["inventory"].refresh()
        if "donations" in self.pages:
            self.pages["donations"].refresh()
        if "collections" in self.pages:
            self.pages["collections"].refresh()
        if "time" in self.pages:
            self.pages["time"].refresh()
        if "data_transfer" in self.pages:
            self.pages["data_transfer"].refresh()
        if "analytics" in self.pages:
            self.pages["analytics"].refresh()
        if "sales_tax" in self.pages:
            self.pages["sales_tax"].refresh()
        if "prepaid" in self.pages:
            self.pages["prepaid"].refresh()
        if "vehicles" in self.pages:
            self.pages["vehicles"].refresh()
        if "audit" in self.pages:
            self.pages["audit"].refresh()
        if "jobs" in self.pages:
            self.pages["jobs"].refresh()
        if "leases" in self.pages:
            self.pages["leases"].refresh()
        if "vendor_tax" in self.pages:
            self.pages["vendor_tax"].refresh()
        if "search" in self.pages:
            self.pages["search"].refresh()
        if "estimates" in self.pages:
            self.pages["estimates"].refresh()
        if "functional_expenses" in self.pages:
            self.pages["functional_expenses"].refresh()
        if "hr" in self.pages:
            self.pages["hr"].refresh()
        if "sales_tax_report" in self.pages:
            self.pages["sales_tax_report"].refresh()
        if "period_lock" in self.pages:
            self.pages["period_lock"].refresh()
        if "recurring_docs" in self.pages:
            self.pages["recurring_docs"].refresh()
        if "reorder" in self.pages:
            self.pages["reorder"].refresh()
        if "pay_bills" in self.pages:
            self.pages["pay_bills"].refresh()
        if "expense_reports" in self.pages:
            self.pages["expense_reports"].refresh()
        if "payroll_summary" in self.pages:
            self.pages["payroll_summary"].refresh()
        if "state_tax" in self.pages:
            self.pages["state_tax"].refresh()
        if "check_print" in self.pages:
            self.pages["check_print"].refresh()
        if "mobile_sync" in self.pages:
            self.pages["mobile_sync"].refresh()
        if "tax_forms" in self.pages:
            self.pages["tax_forms"].refresh()
        if "forecast" in self.pages:
            self.pages["forecast"].refresh()
        if "fund_summary" in self.pages:
            self.pages["fund_summary"].refresh()
        if "reports" in self.pages:
            self.pages["reports"].run()
        if "report_designer" in self.pages:
            self.pages["report_designer"].refresh()
        if "closing" in self.pages:
            self.pages["closing"].refresh()
        self.refresh_receivables()
        self.refresh_chrome()
        if not workspace.demo and self.settings.auto_backup:
            self._auto_backup(workspace)
        recovery.offer_on_open(self, workspace)

    def _auto_backup(self, workspace):
        """Automatic backup of a real company when it is opened; rotation keeps the newest backups.
        A failure is reported in the status bar and never blocks opening the company."""
        from aera.backup import BackupError, backup_company
        try:
            result = backup_company(
                workspace.path, services.backup_root(self.config_folder, self.settings.backup_folder),
                keep=self.settings.backup_keep)
            self.show_message(f"Automatic backup created and verified: {result['folder']}")
        except (BackupError, OSError, ValueError) as error:
            self.show_message(f"Automatic backup failed: {error}")

    # --- appearance and settings --------------------------------------
    def set_theme(self, theme):
        self._save(replace(self.settings, theme=theme))
        self.apply_appearance()

    def set_accent(self, colour):
        self._save(replace(self.settings, accent=colour))
        self.apply_appearance()

    def apply_appearance(self):
        palette = QPalette()
        dark = self.settings.theme == "dark"
        if dark:
            palette.setColor(QPalette.Window, QColor("#1e1e1e"))
            palette.setColor(QPalette.WindowText, QColor("#e6e6e6"))
            palette.setColor(QPalette.Base, QColor("#262626"))
            palette.setColor(QPalette.Text, QColor("#e6e6e6"))
        accent = QColor(self.settings.accent)
        palette.setColor(QPalette.Highlight, accent)
        palette.setColor(QPalette.Link, accent)
        self.setPalette(palette)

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

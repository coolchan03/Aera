"""Main window: menu bar, collapsible navigation, tabbed workspace, company status bar.

Widgets only call services in aera.ui.services and settings in aera.ui.settings.
"""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from aera.ui import services
from aera.ui.settings import Settings, SettingsError, load_settings, save_settings

# (navigation label, key, what is missing when not built)
NAV = (
    ("Dashboard", "dashboard", "balances, income and expenses from the report functions, recent transactions, tasks"),
    ("Chart of accounts", "accounts", "account create/edit and hierarchy; needs an account list read from the engine"),
    ("Transactions", "transactions", "register and journal entry screens over the posting boundary"),
    ("Banking", "banking", "bank account view, feed categorise/match/reconcile screens"),
    ("Reports", "reports", "P&L, balance sheet, general ledger, trial balance and cash flow screens"),
    ("Payroll", "payroll", "payroll screens; the payroll engine exists but is not wired to the UI"),
    ("Company", "company", "company details"),
)
MENUS = ("File", "Edit", "Lists", "Banking", "Reports", "Payroll", "Company", "Window", "Help")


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
        layout = QVBoxLayout(self)
        layout.addWidget(self.body)
        layout.addStretch(1)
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
    """Balances, income and expenses from saved postings. Shows no-data text rather than zeros."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.body = QLabel()
        self.body.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.body)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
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
            "File": [("New company", self.new_company_requested), ("Open company", self.open_company_requested),
                     ("Load demo company", self.load_demo_company), ("Close company", self.close_company),
                     ("Quit", self.close)],
            "Window": [("Toggle navigation", self.toggle_navigation)],
            "Help": [("About Aera", self.show_about)],
            "Edit": [("Use light theme", lambda: self.set_theme("light")),
                     ("Use dark theme", lambda: self.set_theme("dark"))],
        }
        for menu, items in actions.items():
            for label, handler in items:
                self.menus[menu].addAction(label, handler)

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
        elif key == "dashboard":
            page = DashboardPage(self)
            self.pages[key] = page
        else:
            missing = next(m for _, k, m in NAV if k == key)
            page = NotBuiltPage(label, missing)
        page.setObjectName(key)
        self.tabs.addTab(page, label)
        self.tabs.setCurrentWidget(page)

    def toggle_navigation(self):
        visible = self.nav.isHidden()
        self.nav.setVisible(visible)
        self._save(replace(self.settings, nav_visible=visible))

    # --- company lifecycle --------------------------------------------
    def load_demo_company(self):
        self._open(services.load_demo(self.config_folder))

    def open_company_path(self, path):
        self._open(services.open_company(path, self.engine))

    def new_company_requested(self):
        if self.engine is None:
            self.show_message("New company needs the native GnuCash engine, which is not configured "
                              "(set AERA_GNUCASH_PYTHON). Nothing was created.")
            return
        self.show_message("Choose a file path in the dialog once the file dialog is wired. "
                          "Use services.create_company directly for now.")

    def open_company_requested(self):
        self.show_message("Open company: choose a .aera file. Use open_company_path(path) for now.")

    def close_company(self):
        self.workspace = None
        self.pages.get("company") and self.pages["company"].refresh()
        self.refresh_chrome()

    def _open(self, workspace):
        self.workspace = workspace
        if not workspace.demo:
            self._save(replace(self.settings, last_company=str(workspace.path)))
        if "company" in self.pages:
            self.pages["company"].refresh()
        if "dashboard" in self.pages:
            self.pages["dashboard"].refresh()
        self.refresh_chrome()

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

    def show_message(self, text):
        self.statusBar().showMessage(text, 10000)

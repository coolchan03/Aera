"""Home: bank lines waiting for review, everyday tasks laid out as a workflow, and account balances."""
from datetime import date

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea,
                               QSizePolicy,
                               QTableWidget, QTableWidgetItem, QToolButton,
                               QVBoxLayout, QWidget)

from aera.ui import services
from aera.ui.icon_art import icon

# (label, icon) for each step, and the figures shown across the top.
STEP_ICONS = {"Purchase orders": "order", "Enter bills": "bill", "Pay bills": "pay", "Estimates": "order",
              "Create invoices": "invoice", "Receive payments": "receive", "Employees": "person",
              "Pay employees": "pay", "Payroll tax forms": "form", "Review bank lines": "bank", "Register": "register",
              "Write checks": "check", "Chart of accounts": "accounts", "Reports": "report",
              "Close checklist": "close"}
SNAPSHOT = (("cash", "Cash and bank"), ("receivable", "Owed to you"), ("overdue", "Overdue over 30 days"),
            ("payable", "You owe"))
# (group, ((step label, screen key), ...)). Steps joined by an arrow usually follow each other.
WORKFLOW = (
    ("Vendors", (("Purchase orders", "orders"), ("Enter bills", "documents"), ("Pay bills", "documents"))),
    ("Customers", (("Estimates", "orders"), ("Create invoices", "documents"), ("Receive payments", "documents"))),
    ("Employees", (("Employees", "employees"), ("Pay employees", "payroll"), ("Payroll tax forms", "taxforms"))),
    ("Banking", (("Review bank lines", "banking"), ("Register", "transactions"), ("Write checks", "checks"))),
    ("Company", (("Chart of accounts", "accounts"), ("Reports", "reports"), ("Close checklist", "close"))),
)


class HomePage(QScrollArea):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        self.setWidget(body)
        self.title = QLabel()
        self.title.setObjectName("page-title")
        self.bank_text = QLabel()
        self.bank_text.setWordWrap(True)
        self.bank_button = QPushButton("Review bank transactions")
        self.bank_button.setDefault(True)
        self.bank_button.clicked.connect(lambda: window.open_page("banking"))
        bank = QGroupBox("Bank transactions")
        row = QHBoxLayout(bank)
        row.addWidget(self.bank_text, 1)
        row.addWidget(self.bank_button)
        self.steps = {}
        flow = QVBoxLayout()
        for name, steps in WORKFLOW:
            box = QGroupBox(name)
            line = QHBoxLayout(box)
            for position, (label, key) in enumerate(steps):
                if position and name != "Company":
                    arrow = QLabel("\u2192")
                    arrow.setAccessibleName("then")
                    line.addWidget(arrow)
                button = QToolButton()
                button.setText(label)
                button.setIcon(icon(STEP_ICONS[label]))
                button.setIconSize(QSize(32, 32))
                button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                button.setMinimumHeight(72)
                button.clicked.connect(lambda _checked=False, k=key: window.open_page(k))
                self.steps[label] = button
                line.addWidget(button, 1)
            flow.addWidget(box)
        flow.addStretch(1)
        self.balances = QTableWidget(0, 2)
        self.balances.setHorizontalHeaderLabels(["Account", "Balance"])
        self.balances.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.balances.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.balances.setWordWrap(False)
        self.balances.verticalHeader().setVisible(False)
        self.balances.setEditTriggers(QTableWidget.NoEditTriggers)
        self.balances.setAccessibleName("Account balances; press Enter to open the register")
        self.balances.cellActivated.connect(self._open_register)
        self.reminders = QLabel()
        self.reminders.setWordWrap(True)
        side = QVBoxLayout()
        for name, widget in (("Account balances", self.balances), ("Reminders", self.reminders)):
            box = QGroupBox(name)
            QVBoxLayout(box).addWidget(widget)
            side.addWidget(box, 1 if widget is self.balances else 0)
        cards = QHBoxLayout()
        self.figures = {}
        for key, name in SNAPSHOT:
            card = QGroupBox(name)
            value = QLabel("-")
            value.setObjectName("page-title")
            QVBoxLayout(card).addWidget(value)
            self.figures[key] = value
            cards.addWidget(card, 1)
        columns = QGridLayout()
        columns.addLayout(flow, 0, 0)
        columns.addLayout(side, 0, 1)
        columns.setColumnStretch(0, 3)
        columns.setColumnStretch(1, 2)
        layout = QVBoxLayout(body)
        layout.addWidget(self.title)
        layout.addWidget(bank)
        layout.addLayout(cards)
        layout.addLayout(columns, 1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        self.balances.setRowCount(0)
        self.bank_button.setEnabled(ws is not None)
        for label in self.figures.values():
            label.setText("-")
        if ws is None:
            self.title.setText("Home")
            self.bank_text.setText("No company is open. Use File > Open company, or File > Open test company.")
            self.reminders.setText("")
            return
        self.title.setText(ws.name + (" (DEMO data)" if ws.demo else ""))
        home = services.read_home(ws, date.today().isoformat())
        for key, value in home["snapshot"].items():
            self.figures[key].setText(f"{value:,.2f}")
        waiting = home["to_review"]
        self.bank_text.setText(
            "No bank transactions have been imported yet." if waiting is None else
            "Every bank transaction is in the books." if not waiting else
            f"{waiting} transaction{'s' if waiting != 1 else ''} to review: choose a category and add "
            f"{'them' if waiting != 1 else 'it'} to the books.")
        for account in home["balances"]:
            row = self.balances.rowCount()
            self.balances.insertRow(row)
            name = QTableWidgetItem(account["name"])
            name.setData(Qt.UserRole, account["id"])
            amount = QTableWidgetItem(f"{account['balance']:,.2f}")
            amount.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.balances.setItem(row, 0, name)
            self.balances.setItem(row, 1, amount)
        self.reminders.setText("\n".join(home["reminders"]) or "Nothing needs attention.")

    def _open_register(self, row, _column):
        from aera.ui.register import open_register
        open_register(self.window, self.balances.item(row, 0).data(Qt.UserRole))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

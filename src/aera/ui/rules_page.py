"""Bank rules and recurring items over the saved bank lines. Suggestions change nothing until accepted.

Calculations are aera.rules, aera.categorize and aera.recurring."""
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTabWidget, QVBoxLayout, QWidget)

from aera.ui import rules_service, services
from aera.ui.inventory_page import add_row, editable_table


class RulesPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._suggested = []  # (provider id, account id) per suggestion row
        self.suggestions = editable_table(("Date", "Description", "Amount", "Suggested account", "Why", "How sure"),
                                          "Suggested categories for new bank lines")
        self.rules = editable_table(("Description contains", "Account"), "Saved rules")
        self.recurring = editable_table(("Payee", "How often", "Typical amount", "Next expected"),
                                        "Recurring items")
        for table in (self.suggestions, self.rules, self.recurring):
            table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.text = QLineEdit()
        self.account = QComboBox()
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        accept = QPushButton("Accept selected suggestion")
        accept.clicked.connect(lambda _c=False: self.accept_selected())
        first = QWidget()
        box = QVBoxLayout(first)
        box.addWidget(self.suggestions)
        box.addWidget(accept)
        second = QWidget()
        box = QVBoxLayout(second)
        row = QHBoxLayout()
        for label, widget in (("When the description contains", self.text), ("suggest account", self.account)):
            caption = QLabel(label)
            caption.setBuddy(widget)
            row.addWidget(caption)
            row.addWidget(widget)
        add = QPushButton("Add rule")
        add.clicked.connect(lambda _c=False: self.add_rule())
        row.addWidget(add)
        box.addLayout(row)
        box.addWidget(self.rules)
        self.tabs = QTabWidget()
        self.tabs.addTab(first, "Suggestions")
        self.tabs.addTab(second, "Rules")
        self.tabs.addTab(self.recurring, "Recurring")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Rules and recurring</h2>"))
        layout.addWidget(self.tabs)
        layout.addWidget(self.notice)
        self.refresh()

    def refresh(self):
        for table in (self.suggestions, self.rules, self.recurring):
            table.setRowCount(0)
        self._suggested = []
        self.account.clear()
        self.notice.setText("")
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open.")
            return
        types, names, _cash = services.company_types(workspace)
        for identity in sorted(types, key=lambda a: names.get(a, a)):
            if types[identity] in ("INCOME", "EXPENSE"):
                self.account.addItem(names.get(identity, identity), identity)
        for rule in rules_service.saved_rules(workspace):
            add_row(self.rules, (rule.conditions[0].value,
                                 names.get(rule.actions.get("category_account_id"), "")))
        review = rules_service.review(workspace)
        if review is None:
            self.notice.setText("Import a bank file on the Banking screen to get suggestions.")
            return
        suggestions, recurring = review
        for provider_id, on, description, amount, account, why, sure in suggestions:
            self._suggested.append((provider_id, account))
            add_row(self.suggestions, (on, description, amount, names.get(account, ""), why, sure))
        for row in recurring:
            add_row(self.recurring, row)

    def add_rule(self):
        workspace = self.window.workspace
        if workspace is None:
            return
        try:
            services.require(workspace, "records")
            rules_service.add_rule(workspace, self.text.text(), self.account.currentData())
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.text.clear()
        self.refresh()

    def accept_selected(self):
        selected = self.suggestions.selectionModel().selectedRows()
        if not selected:
            self.notice.setText("Select a suggestion first.")
            return
        provider_id, account = self._suggested[selected[0].row()]
        if not account:
            self.notice.setText("That line has no suggestion. Categorise it on the Banking screen.")
            return
        try:
            services.require(self.window.workspace, "records")
            services.bank_categorise(self.window.workspace, provider_id, account)
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.refresh()
        self.notice.setText("Categorised. Post it from the Banking screen.")

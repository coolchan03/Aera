"""Bank rules and recurring items over the saved bank lines. Suggestions change nothing until accepted.

Calculations are aera.rules, aera.categorize and aera.recurring."""
from datetime import date
from fractions import Fraction
import uuid

from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTabWidget, QVBoxLayout, QWidget)

from aera import recurring, rules
from aera.categorize import Categorizer
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.inventory_page import add_row, editable_table


def _line(raw):
    return rules.BankLine(raw["provider_id"], date.fromisoformat(raw["date"]), raw["description"],
                          Fraction(str(raw["amount"])),
                          category_account_id=raw.get("category_account_id") or "")


class RulesPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._suggested = []  # (provider id, account id) per suggestion row
        self.suggestions = editable_table(("Date", "Description", "Amount", "Suggested account", "Why"),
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

    def _saved_rules(self):
        saved = load_state(CompanyStore(self.window.workspace.path)).get("bank_rules") or []
        return [rules.rule_from_dict(r) for r in saved]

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
        saved = self._saved_rules()
        for rule in saved:
            add_row(self.rules, (rule.conditions[0].value,
                                 names.get(rule.actions.get("category_account_id"), "")))
        book = services.banking_state(workspace)["book"]
        if not book:
            self.notice.setText("Import a bank file on the Banking screen to get suggestions.")
            return
        lines = [_line(raw) for raw in book["lines"]]
        history = Categorizer()
        history.learn(lines)
        for line in lines:
            if line.category_account_id:
                continue
            account, why = "", "no rule or past example matched"
            result = rules.apply_rules(saved, line)
            if result.proposal.get("category_account_id"):
                account, why = result.proposal["category_account_id"], result.explanation
            else:
                guess = history.suggest(line)
                if guess is not None:
                    account, why = guess.category_account_id, guess.reason
            self._suggested.append((line.line_id, account))
            add_row(self.suggestions, (line.on.isoformat(), line.description,
                                       f"{float(line.amount):.2f}", names.get(account, ""), why))
        for series in recurring.find_recurring(lines):
            data = series.as_dict()
            add_row(self.recurring, (series.label, series.cadence, data["typical_amount"],
                                     series.next_expected.isoformat()))

    def add_rule(self):
        workspace = self.window.workspace
        text, account = self.text.text().strip(), self.account.currentData()
        if workspace is None or not text or not account:
            self.notice.setText("Enter the description text and choose an account.")
            return
        try:
            services.require(workspace, "records")
        except PermissionError as error:
            self.notice.setText(str(error))
            return
        rule = rules.Rule(uuid.uuid4().hex, text, len(self._saved_rules()) + 1,
                          ({"field": "description", "operator": "contains", "value": text},),
                          {"category_account_id": account})

        def mutate(current):
            return list(current) + [rule.as_dict()], rule

        update_group(CompanyStore(workspace.path), "bank_rules", list, mutate)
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

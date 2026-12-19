"""Leases screen: saved in the company file's records group "leases".

Classification uses aera.leases.classify_lease with the saved rule the user typed: no
threshold or rule text is built in, and the result is not an accounting-standard determination.
Nothing here posts to the ledger.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import lease_store
from aera.lease_store import LeaseStoreError
from aera.storage import CompanyStore

RULE_COLUMNS = ("Reference", "Term threshold", "PV threshold", "Note")
LEASE_COLUMNS = ("Name", "Lessor", "Start", "Term months", "Economic life months", "PV", "Fair value",
                 "Transfers ownership", "Purchase option", "Rule", "Classification", "Criteria met")
STATUS = ("Leases are saved inside this company file. Classification uses only the user's saved rule "
          "reference and thresholds; it is not an accounting-standard determination. Nothing posts to "
          "the ledger.")


def _yes_no(flag):
    return "Yes" if flag else "No"


class RuleDialog(QDialog):
    """Inputs for one classification rule. The user supplies the reference and thresholds."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add rule")
        form = QFormLayout(self)
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("e.g. owner-supplied policy reference")
        self.term = QLineEdit()
        self.term.setPlaceholderText("0 to 1, e.g. 0.75")
        self.pv = QLineEdit()
        self.pv.setPlaceholderText("0 to 1, e.g. 0.9")
        self.note = QLineEdit()
        for label, widget in (("Rule reference", self.reference), ("Term threshold", self.term),
                              ("Present value threshold", self.pv), ("Note", self.note)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"rule_reference": self.reference.text(), "term_fraction_threshold": self.term.text(),
                "pv_fraction_threshold": self.pv.text(), "note": self.note.text()}


class LeaseDialog(QDialog):
    """Inputs for one saved lease."""

    def __init__(self, rules, lease=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit lease" if lease is not None else "Add lease")
        form = QFormLayout(self)
        self.name = QLineEdit()
        self.lessor = QLineEdit()
        self.start = QLineEdit()
        self.start.setPlaceholderText("YYYY-MM-DD")
        self.term = QLineEdit()
        self.life = QLineEdit()
        self.pv = QLineEdit()
        self.fair = QLineEdit()
        self.monthly = QLineEdit("0.00")
        self.ownership = QCheckBox("Ownership transfers to the lessee")
        self.purchase = QCheckBox("Purchase option is reasonably certain")
        self.rule = QComboBox()
        for saved in rules:
            self.rule.addItem(f"{saved['rule_reference']} (term {saved['term_fraction_threshold']}, "
                              f"PV {saved['pv_fraction_threshold']})", saved["rule_id"])
        self.note = QLineEdit()
        for label, widget in (("Lease name", self.name), ("Lessor", self.lessor), ("Start date", self.start),
                              ("Term months", self.term), ("Economic life months", self.life),
                              ("Present value of payments", self.pv), ("Fair value", self.fair),
                              ("Monthly payment", self.monthly), ("", self.ownership), ("", self.purchase),
                              ("Rule", self.rule), ("Note", self.note)):
            form.addRow(label, widget)
        if lease is not None:
            self.name.setText(lease["name"])
            self.lessor.setText(lease["lessor"])
            self.start.setText(lease["start_date"])
            self.term.setText(str(lease["term_months"]))
            self.life.setText(str(lease["economic_life_months"]))
            self.pv.setText(format(lease["pv_of_payments"], "f"))
            self.fair.setText(format(lease["fair_value"], "f"))
            self.monthly.setText(format(lease["monthly_payment"], "f"))
            self.ownership.setChecked(lease["transfers_ownership"])
            self.purchase.setChecked(lease["purchase_option_reasonably_certain"])
            index = self.rule.findData(lease["rule_id"])
            if index >= 0:
                self.rule.setCurrentIndex(index)
            self.note.setText(lease["note"])
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"name": self.name.text(), "lessor": self.lessor.text(), "start_date": self.start.text().strip(),
                "term_months": self.term.text().strip(), "economic_life_months": self.life.text().strip(),
                "pv_of_payments": self.pv.text(), "fair_value": self.fair.text(),
                "monthly_payment": self.monthly.text(),
                "transfers_ownership": self.ownership.isChecked(),
                "purchase_option_reasonably_certain": self.purchase.isChecked(),
                "rule_id": self.rule.currentData() or "", "note": self.note.text()}


class LeasesPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Leases</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.rules_table = QTableWidget(0, len(RULE_COLUMNS))
        self.rules_table.setHorizontalHeaderLabels(list(RULE_COLUMNS))
        self.rules_table.horizontalHeader().setStretchLastSection(True)
        self.rules_table.verticalHeader().setVisible(False)
        self.rules_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.rules_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.rules_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.leases_table = QTableWidget(0, len(LEASE_COLUMNS))
        self.leases_table.setHorizontalHeaderLabels(list(LEASE_COLUMNS))
        self.leases_table.horizontalHeader().setStretchLastSection(True)
        self.leases_table.verticalHeader().setVisible(False)
        self.leases_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.leases_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.leases_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        rule_row = QHBoxLayout()
        for label, handler in (("Add rule...", self._on_add_rule), ("Remove rule...", self._on_remove_rule)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            rule_row.addWidget(button)
        rule_row.addStretch(1)
        lease_row = QHBoxLayout()
        for label, handler in (("Add lease...", self._on_add_lease), ("Edit lease...", self._on_edit_lease),
                               ("Remove lease...", self._on_remove_lease), ("Classify", self._on_classify)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            lease_row.addWidget(button)
        lease_row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(QLabel("Rules (typed by the user; no defaults)"))
        layout.addWidget(self.rules_table)
        layout.addLayout(rule_row)
        layout.addWidget(QLabel("Leases"))
        layout.addWidget(self.leases_table)
        layout.addLayout(lease_row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self._rules = []
        self._leases = []
        self._results = {}
        self.refresh()

    def _store(self):
        return CompanyStore(self.window.workspace.path)

    def refresh(self):
        self.rules_table.setRowCount(0)
        self.leases_table.setRowCount(0)
        self._rules, self._leases, self._results = [], [], {}
        ws = self.window.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            state = lease_store._load(self._store())
        except LeaseStoreError as error:
            self.notice.setText(str(error))
            return
        self._rules = list(state["rules"])
        self._leases = list(state["leases"])
        rule_names = {rule["rule_id"]: rule["rule_reference"] for rule in self._rules}
        for rule in self._rules:
            row = self.rules_table.rowCount()
            self.rules_table.insertRow(row)
            values = (rule["rule_reference"], format(rule["term_fraction_threshold"], "f"),
                      format(rule["pv_fraction_threshold"], "f"), rule["note"])
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, rule["rule_id"])
                self.rules_table.setItem(row, column, item)
        for lease in self._leases:
            try:
                result = lease_store.classification_for(self._store(), lease["lease_id"])
            except LeaseStoreError as error:
                self.notice.setText(str(error))
                return
            self._results[lease["lease_id"]] = result
            row = self.leases_table.rowCount()
            self.leases_table.insertRow(row)
            values = (lease["name"], lease["lessor"], lease["start_date"], str(lease["term_months"]),
                      str(lease["economic_life_months"]), format(lease["pv_of_payments"], "f"),
                      format(lease["fair_value"], "f"), _yes_no(lease["transfers_ownership"]),
                      _yes_no(lease["purchase_option_reasonably_certain"]),
                      rule_names.get(lease["rule_id"], ""), result["classification"],
                      ", ".join(result["criteria_met"]) or "none")
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, lease["lease_id"])
                self.leases_table.setItem(row, column, item)
        self.rules_table.resizeColumnsToContents()
        self.leases_table.resizeColumnsToContents()
        if not self._rules and not self._leases:
            self.notice.setText("No lease rules or leases saved yet.")

    def _show(self, text):
        self.notice.setText(text)

    def _find_lease(self, lease_id):
        return next((lease for lease in self._leases if lease["lease_id"] == lease_id), None)

    def selected_rule_id(self):
        row = self.rules_table.currentRow()
        if row < 0:
            return None
        item = self.rules_table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def selected_lease_id(self):
        row = self.leases_table.currentRow()
        if row < 0:
            return None
        item = self.leases_table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def do_add_rule(self, fields):
        if self.window.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            rule = lease_store.add_rule(self._store(), fields)
        except LeaseStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self._show(f"Rule {rule['rule_reference']!r} saved. Nothing was posted.")
        return rule

    def do_remove_rule(self, rule_id):
        if self.window.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        try:
            lease_store.remove_rule(self._store(), rule_id)
        except LeaseStoreError as error:
            self._show(str(error))
            return False
        self.refresh()
        self._show("Rule removed.")
        return True

    def do_add_lease(self, fields):
        if self.window.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            lease = lease_store.add_lease(self._store(), fields)
        except LeaseStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_classify(lease["lease_id"])
        return lease

    def do_update_lease(self, lease_id, fields):
        if self.window.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            lease = lease_store.update_lease(self._store(), lease_id, fields)
        except LeaseStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_classify(lease["lease_id"])
        return lease

    def do_remove_lease(self, lease_id):
        if self.window.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        try:
            lease_store.remove_lease(self._store(), lease_id)
        except LeaseStoreError as error:
            self._show(str(error))
            return False
        self.refresh()
        self._show("Lease removed.")
        return True

    def do_classify(self, lease_id):
        if self.window.workspace is None:
            self._show("No company is open.")
            return None
        try:
            result = lease_store.classification_for(self._store(), lease_id)
        except LeaseStoreError as error:
            self._show(str(error))
            return None
        self._results[lease_id] = result
        criteria = ", ".join(result["criteria_met"]) or "none"
        self._show(f"{result['name']!r}: {result['classification']} under {result['rule_reference']} "
                   f"(criteria met: {criteria}). Nothing was posted.")
        return result

    def _on_add_rule(self):
        if self.window.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        dialog = RuleDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_rule(dialog.values())

    def _on_remove_rule(self):
        rule_id = self.selected_rule_id()
        if rule_id is None:
            self._show("Select a rule in the table first.")
            return
        self.do_remove_rule(rule_id)

    def _on_add_lease(self):
        if self.window.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        if not self._rules:
            self._show("Add a rule first. A lease needs a saved rule with the user's thresholds.")
            return
        dialog = LeaseDialog(self._rules, None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_lease(dialog.values())

    def _on_edit_lease(self):
        lease_id = self.selected_lease_id()
        lease = self._find_lease(lease_id) if lease_id else None
        if lease is None:
            self._show("Select a lease in the table first.")
            return
        dialog = LeaseDialog(self._rules, lease, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_update_lease(lease_id, dialog.values())

    def _on_remove_lease(self):
        lease_id = self.selected_lease_id()
        if lease_id is None:
            self._show("Select a lease in the table first.")
            return
        self.do_remove_lease(lease_id)

    def _on_classify(self):
        lease_id = self.selected_lease_id()
        if lease_id is None:
            self._show("Select a lease in the table first.")
            return
        self.do_classify(lease_id)

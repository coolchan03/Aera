"""Prepaid expenses screen: records saved inside the company file.

Prepaids are saved as inputs in the records group "prepaid". Schedules come from
aera.prepaid_store (exact monthly amounts, final month takes the rounding remainder).
Posting is opt-in: Post due entries posts one journal per due row through the common
posting boundary when a ledger engine is available. Nothing else posts.
"""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera.prepaid_store import (PrepaidStoreError, as_of_schedule, list_prepaids, post_amortization,
                                schedule)
from aera.ui import entry_service
from aera.storage import CompanyStore
from aera import prepaid_store

COLUMNS = ("Description", "Payee", "Start", "Months", "Cost", "Amortized", "Remaining")
SCHEDULE_COLUMNS = ("Month", "Date", "Amount", "Cumulative", "Remaining", "Posted")
STATUS = ("Prepaids are saved inside this company file. Schedules use exact monthly amounts. "
          "Posting is opt-in: Post due entries posts one journal per due row when a ledger engine "
          "is available.")


class PrepaidDialog(QDialog):
    """Inputs for one saved prepaid record."""

    def __init__(self, accounts, record=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit prepaid" if record is not None else "Add prepaid")
        form = QFormLayout(self)
        self.description = QLineEdit()
        self.payee = QLineEdit()
        self.cost = QLineEdit()
        self.cost.setPlaceholderText("0.00")
        self.start = QLineEdit()
        self.start.setPlaceholderText("YYYY-MM-DD")
        self.months = QLineEdit("12")
        self.expense = QComboBox()
        self.prepaid = QComboBox()
        self.prepaid.addItem("(not set)", "")
        for acct_id, name, _type in accounts:
            self.expense.addItem(f"{name} ({acct_id})", acct_id)
            self.prepaid.addItem(f"{name} ({acct_id})", acct_id)
        self.note = QLineEdit()
        for label, widget in (("Description", self.description), ("Payee", self.payee),
                              ("Cost", self.cost), ("Start date", self.start), ("Months", self.months),
                              ("Expense account", self.expense), ("Prepaid account", self.prepaid),
                              ("Note", self.note)):
            form.addRow(label, widget)
        if record is not None:
            self.description.setText(record["description"])
            self.payee.setText(record["payee"])
            self.cost.setText(format(record["cost"], "f"))
            self.start.setText(record["start_date"])
            self.months.setText(str(record["months"]))
            self.expense.setCurrentIndex(max(self.expense.findData(record["expense_account_id"]), 0))
            self.prepaid.setCurrentIndex(max(self.prepaid.findData(record["prepaid_account_id"]), 0))
            if self.prepaid.findData(record["prepaid_account_id"]) < 0:
                self.prepaid.addItem(record["prepaid_account_id"], record["prepaid_account_id"])
                self.prepaid.setCurrentIndex(self.prepaid.findData(record["prepaid_account_id"]))
            self.note.setText(record["note"])
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"description": self.description.text(), "payee": self.payee.text(), "cost": self.cost.text(),
                "start_date": self.start.text().strip(), "months": self.months.text().strip(),
                "expense_account_id": self.expense.currentData(), "prepaid_account_id": self.prepaid.currentData(),
                "note": self.note.text()}


class PrepaidPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Prepaid expenses</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.schedule = QTableWidget(0, len(SCHEDULE_COLUMNS))
        self.schedule.setHorizontalHeaderLabels(list(SCHEDULE_COLUMNS))
        self.schedule.horizontalHeader().setStretchLastSection(True)
        self.schedule.verticalHeader().setVisible(False)
        self.schedule.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        row = QHBoxLayout()
        for label, handler in (("Add prepaid...", self._on_add), ("Edit prepaid...", self._on_edit),
                               ("Remove prepaid...", self._on_remove)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            row.addWidget(button)
        row.addSpacing(12)
        row.addWidget(QLabel("Post through"))
        self.through_date = QLineEdit(date.today().isoformat())
        self.through_date.setPlaceholderText("YYYY-MM-DD")
        row.addWidget(self.through_date)
        self.post_button = QPushButton("Post due entries...")
        self.post_button.clicked.connect(self._on_post)
        row.addWidget(self.post_button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addWidget(QLabel("Schedule"))
        layout.addWidget(self.schedule)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self._records = []
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _accounts(self):
        if self.workspace is None:
            return []
        return entry_service.accounts(self.workspace)

    def refresh(self):
        self.table.setRowCount(0)
        self.schedule.setRowCount(0)
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            records = list_prepaids(self._store())
        except PrepaidStoreError as error:
            self._records = []
            self.notice.setText(str(error))
            return
        self._records = list(records)
        today = date.today().isoformat()
        for record in records:
            state = as_of_schedule(record, today)
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (record["description"], record["payee"], record["start_date"], str(record["months"]),
                      format(record["cost"], "f"), format(state["amortized"], "f"),
                      format(state["remaining"], "f"))
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, record["prepaid_id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        if records:
            self.do_select(records[0]["prepaid_id"])
        else:
            self.notice.setText("No prepaids saved yet.")

    def _find(self, prepaid_id):
        return next((r for r in self._records if r["prepaid_id"] == prepaid_id), None)

    def do_select(self, prepaid_id):
        """Show the schedule for one saved prepaid. Returns its rows or None."""
        record = self._find(prepaid_id)
        if record is None:
            self.notice.setText("Select a prepaid in the table first.")
            return None
        self.schedule.setRowCount(0)
        rows = schedule(record)
        for row_data in rows:
            row = self.schedule.rowCount()
            self.schedule.insertRow(row)
            values = (str(row_data["month"]), row_data["date"], format(row_data["amount"], "f"),
                      format(row_data["cumulative"], "f"), format(row_data["remaining"], "f"),
                      "Posted" if row_data.get("posted") else "")
            for column, text in enumerate(values):
                self.schedule.setItem(row, column, QTableWidgetItem(text))
        self.schedule.resizeColumnsToContents()
        return rows

    def selected_prepaid_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def _show(self, text):
        self.notice.setText(text)

    def do_add(self, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = prepaid_store.add_prepaid(self._store(), fields)
        except PrepaidStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["prepaid_id"])
        self._show(f"Prepaid {record['description']!r} saved. Nothing was posted.")
        return record

    def do_update(self, prepaid_id, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = prepaid_store.update_prepaid(self._store(), prepaid_id, fields)
        except PrepaidStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["prepaid_id"])
        self._show(f"Prepaid {record['description']!r} updated. Nothing was posted.")
        return record

    def do_remove(self, prepaid_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        try:
            prepaid_store.remove_prepaid(self._store(), prepaid_id)
        except PrepaidStoreError as error:
            self._show(str(error))
            return False
        self.refresh()
        self._show("Prepaid removed. Nothing was posted.")
        return True

    def do_post(self, prepaid_id, through_date=None):
        """Post due amortization rows up to through_date (default: the through-date field).
        Returns the posting summary dict, or None when nothing was posted or it was refused."""
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was posted.")
            return None
        day = (self.through_date.text() if through_date is None else through_date).strip()
        try:
            result = post_amortization(self._store(), prepaid_id, day, service=ws.service)
        except PrepaidStoreError as error:
            self.refresh()
            self.do_select(prepaid_id)
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(prepaid_id)
        total = format(result["total"], "f")
        if result["posted"]:
            self._show(f"Posted {result['posted']} entries, total {total}. "
                       f"{result['already_posted']} were already posted.")
        else:
            self._show(f"No entries were due to post. {result['already_posted']} were already posted.")
        return result

    def _on_post(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was posted.")
            return
        prepaid_id = self.selected_prepaid_id()
        if prepaid_id is None:
            self._show("Select a prepaid in the table first.")
            return
        self.do_post(prepaid_id, self.through_date.text())

    def _on_add(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        dialog = PrepaidDialog(self._accounts(), None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add(dialog.values())

    def _on_edit(self):
        prepaid_id = self.selected_prepaid_id()
        record = self._find(prepaid_id) if prepaid_id else None
        if record is None:
            self._show("Select a prepaid in the table first.")
            return
        dialog = PrepaidDialog(self._accounts(), record, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_update(prepaid_id, dialog.values())

    def _on_remove(self):
        prepaid_id = self.selected_prepaid_id()
        if prepaid_id is None:
            self._show("Select a prepaid in the table first.")
            return
        self.do_remove(prepaid_id)

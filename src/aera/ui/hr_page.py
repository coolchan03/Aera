"""HR screen: employee directory and PTO ledger saved inside the company file.

Records are stored in the records group "hr" through aera.hr_store. This directory is separate
from payroll tax records. Nothing here posts to the ledger and no pay or tax is computed.
"""
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import hr_store
from aera.hr_store import HrError
from aera.storage import CompanyStore

COLUMNS = ("Name", "Role", "Start", "End", "Status", "Email", "Phone", "PTO balance")
PTO_COLUMNS = ("Date", "Kind", "Hours", "Note")
STATUS = ("HR records are saved inside this company file and are separate from payroll tax records. "
          "Nothing posts to the ledger and no pay or tax is calculated.")


def _hours_text(value):
    return format(value, "f")


class EmployeeDialog(QDialog):
    """Inputs for one employee."""

    def __init__(self, record=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit employee" if record is not None else "Add employee")
        form = QFormLayout(self)
        self.name = QLineEdit()
        self.role = QLineEdit()
        self.start = QLineEdit()
        self.start.setPlaceholderText("YYYY-MM-DD")
        self.end = QLineEdit()
        self.end.setPlaceholderText("YYYY-MM-DD (optional)")
        self.email = QLineEdit()
        self.phone = QLineEdit()
        self.status = QComboBox()
        self.status.addItem("Active", "active")
        self.status.addItem("Inactive", "inactive")
        self.note = QLineEdit()
        for label, widget in (("Name", self.name), ("Role", self.role), ("Start date", self.start),
                              ("End date", self.end), ("Email", self.email), ("Phone", self.phone),
                              ("Status", self.status), ("Note", self.note)):
            form.addRow(label, widget)
        if record is not None:
            self.name.setText(record["name"])
            self.role.setText(record["role"])
            self.start.setText(record["start_date"])
            self.end.setText(record["end_date"])
            self.email.setText(record["email"])
            self.phone.setText(record["phone"])
            self.status.setCurrentIndex(max(self.status.findData(record["status"]), 0))
            self.note.setText(record["note"])
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"name": self.name.text(), "role": self.role.text(), "start_date": self.start.text().strip(),
                "end_date": self.end.text().strip(), "email": self.email.text(), "phone": self.phone.text(),
                "status": self.status.currentData(), "note": self.note.text()}


class PtoDialog(QDialog):
    """Inputs for one PTO entry."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add PTO entry")
        form = QFormLayout(self)
        self.date = QLineEdit()
        self.date.setPlaceholderText("YYYY-MM-DD")
        self.kind = QComboBox()
        for label, key in (("Accrual (adds hours)", "accrual"), ("Used (subtracts hours)", "used"),
                           ("Adjustment (adds or subtracts)", "adjustment")):
            self.kind.addItem(label, key)
        self.hours = QLineEdit()
        self.hours.setPlaceholderText("hours, e.g. 8.00")
        self.note = QLineEdit()
        for label, widget in (("Date", self.date), ("Kind", self.kind), ("Hours", self.hours),
                              ("Note", self.note)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self, employee_id):
        return {"employee_id": employee_id, "date": self.date.text().strip(),
                "kind": self.kind.currentData(), "hours": self.hours.text(), "note": self.note.text()}


class HrPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>HR</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.pto_table = QTableWidget(0, len(PTO_COLUMNS))
        self.pto_table.setHorizontalHeaderLabels(list(PTO_COLUMNS))
        self.pto_table.horizontalHeader().setStretchLastSection(True)
        self.pto_table.verticalHeader().setVisible(False)
        self.pto_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        row = QHBoxLayout()
        for label, handler in (("Add employee...", self._on_add_employee),
                               ("Edit employee...", self._on_edit_employee),
                               ("Activate / deactivate", self._on_toggle_status),
                               ("Remove employee...", self._on_remove_employee),
                               ("Add PTO entry...", self._on_add_pto),
                               ("Remove PTO entry", self._on_remove_pto)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addWidget(QLabel("PTO entries for the selected employee"))
        layout.addWidget(self.pto_table)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self._employees = []
        self._pto = []
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _show(self, text):
        self.notice.setText(text)

    def refresh(self):
        self.table.setRowCount(0)
        self.pto_table.setRowCount(0)
        self._employees = []
        self._pto = []
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self._show("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            summary = hr_store.pto_summary(self._store())
            pto = hr_store.list_pto(self._store())
        except HrError as error:
            self._show(str(error))
            return
        by_id = {row["employee_id"]: row for row in summary}
        self._employees = list(hr_store.list_employees(self._store()))
        self._pto = list(pto)
        for employee in self._employees:
            row = self.table.rowCount()
            self.table.insertRow(row)
            row_data = by_id.get(employee["employee_id"], {})
            values = (employee["name"], employee["role"], employee["start_date"], employee["end_date"],
                      employee["status"], employee["email"], employee["phone"],
                      _hours_text(row_data.get("balance", Decimal("0.00"))))
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, employee["employee_id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        if self._employees:
            first = self.selected_employee_id() or self._employees[0]["employee_id"]
            if first not in {e["employee_id"] for e in self._employees}:
                first = self._employees[0]["employee_id"]
            self.do_select_employee(first)
        else:
            self._show("No employees saved yet.")

    def _find(self, employee_id):
        return next((e for e in self._employees if e["employee_id"] == employee_id), None)

    def selected_employee_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def selected_pto_id(self):
        row = self.pto_table.currentRow()
        if row < 0:
            return None
        item = self.pto_table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def do_select_employee(self, employee_id):
        """Show the PTO entries for one saved employee. Returns its entries or None."""
        if self._find(employee_id) is None:
            self._show("Select an employee in the table first.")
            return None
        self.pto_table.setRowCount(0)
        entries = [p for p in self._pto if p["employee_id"] == employee_id]
        for entry in entries:
            row = self.pto_table.rowCount()
            self.pto_table.insertRow(row)
            values = (entry["date"], entry["kind"], _hours_text(entry["hours"]), entry["note"])
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.UserRole, entry["pto_id"])
                self.pto_table.setItem(row, column, item)
        self.pto_table.resizeColumnsToContents()
        if entries:
            self.pto_table.selectRow(0)
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == employee_id:
                self.table.selectRow(row)
                break
        return entries

    def do_add_employee(self, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = hr_store.add_employee(self._store(), fields)
        except HrError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select_employee(record["employee_id"])
        self._show(f"Employee {record['name']!r} saved. Nothing was posted.")
        return record

    def do_update_employee(self, employee_id, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = hr_store.update_employee(self._store(), employee_id, fields)
        except HrError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select_employee(employee_id)
        self._show(f"Employee {record['name']!r} updated. Nothing was posted.")
        return record

    def do_set_status(self, employee_id, status):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = hr_store.set_employee_status(self._store(), employee_id, status)
        except HrError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select_employee(employee_id)
        self._show(f"Employee {record['name']!r} is now {record['status']}. Nothing was posted.")
        return record

    def do_remove_employee(self, employee_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        try:
            hr_store.remove_employee(self._store(), employee_id)
        except HrError as error:
            self._show(str(error))
            return False
        self.refresh()
        self._show("Employee removed. Nothing was posted.")
        return True

    def do_add_pto(self, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = hr_store.add_pto(self._store(), fields)
        except HrError as error:
            self._show(str(error))
            return None
        employee_id = record["employee_id"]
        self.refresh()
        self.do_select_employee(employee_id)
        self._show(f"PTO entry saved: {_hours_text(record['hours'])} hours. Nothing was posted.")
        return record

    def do_remove_pto(self, pto_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        employee_id = self.selected_employee_id()
        try:
            hr_store.remove_pto(self._store(), pto_id)
        except HrError as error:
            self._show(str(error))
            return False
        self.refresh()
        if employee_id is not None:
            self.do_select_employee(employee_id)
        self._show("PTO entry removed. Nothing was posted.")
        return True

    # --- dialogs ----------------------------------------------------------

    def _on_add_employee(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        dialog = EmployeeDialog(None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_employee(dialog.values())

    def _on_edit_employee(self):
        employee_id = self.selected_employee_id()
        record = self._find(employee_id) if employee_id else None
        if record is None:
            self._show("Select an employee in the table first.")
            return
        dialog = EmployeeDialog(record, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_update_employee(employee_id, dialog.values())

    def _on_toggle_status(self):
        employee_id = self.selected_employee_id()
        record = self._find(employee_id) if employee_id else None
        if record is None:
            self._show("Select an employee in the table first.")
            return
        new_status = "inactive" if record["status"] == "active" else "active"
        self.do_set_status(employee_id, new_status)

    def _on_remove_employee(self):
        employee_id = self.selected_employee_id()
        if employee_id is None:
            self._show("Select an employee in the table first.")
            return
        self.do_remove_employee(employee_id)

    def _on_add_pto(self):
        employee_id = self.selected_employee_id()
        if employee_id is None:
            self._show("Select an employee in the table first.")
            return
        dialog = PtoDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_pto(dialog.values(employee_id))

    def _on_remove_pto(self):
        pto_id = self.selected_pto_id()
        if pto_id is None:
            self._show("Select a PTO entry in the table first.")
            return
        self.do_remove_pto(pto_id)

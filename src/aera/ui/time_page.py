"""Time tracking screen: billable time entries saved in the company file.

Entries are saved in the company file's "time_tracking" record group (aera.time_tracking).
Invoicing unbilled time creates a real saved invoice through party_book; it does not post to a
ledger. The demo company stores entries in its own demo file and stays labelled [DEMO].
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import party_book, time_tracking
from aera.storage import CompanyStore
from aera.time_tracking import TimeError

COLUMNS = ("Date", "Person", "Customer", "Description", "Hours", "Rate", "Amount", "Billable", "Billed")
STATUS = ("Time entries are saved inside this company file. For billable entries the amount is hours times "
          "rate. Invoicing unbilled time creates a saved invoice (not posted to a ledger).")


def _today():
    return date.today().isoformat()


def _display_amount(text):
    try:
        return f"{Decimal(str(text)):.2f}"
    except InvalidOperation:
        return str(text)


def _customers(parties):
    """(id, name) pairs for saved customers in saved order."""
    return [(party["id"], party["name"]) for party in parties if party.get("kind") == "customer"]


class TimeEntryDialog(QDialog):
    """New time entry: date, person, optional customer, description, hours, rate and billable."""

    def __init__(self, parties, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New time entry")
        form = QFormLayout(self)
        self.date = QLineEdit(_today())
        self.person = QLineEdit()
        self.person.setPlaceholderText("required")
        self.customer = QComboBox()
        self.customer.addItem("(no customer)", "")
        for party_id, name in _customers(parties):
            self.customer.addItem(f"{name} ({party_id})", party_id)
        self.description = QLineEdit()
        self.description.setPlaceholderText("required")
        self.hours = QLineEdit()
        self.hours.setPlaceholderText("e.g. 1.5")
        self.rate = QLineEdit()
        self.rate.setPlaceholderText("e.g. 80.00")
        self.billable = QCheckBox("Billable (needs a customer)")
        self.billable.setChecked(True)
        for label, widget in (("Date (YYYY-MM-DD)", self.date), ("Person", self.person),
                              ("Customer", self.customer), ("Description", self.description),
                              ("Hours", self.hours), ("Rate", self.rate), ("", self.billable)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"date": self.date.text().strip(), "person": self.person.text(),
                "customer_id": self.customer.currentData() or "", "description": self.description.text(),
                "hours": self.hours.text(), "rate": self.rate.text(), "billable": self.billable.isChecked()}


class InvoiceTimeDialog(QDialog):
    """Choose a customer with unbilled time, the invoice date and optional terms."""

    def __init__(self, parties, summary, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Invoice unbilled time")
        form = QFormLayout(self)
        names = dict(_customers(parties))
        self.customer = QComboBox()
        for customer_id, bucket in summary.items():
            label = f"{names.get(customer_id, customer_id)} ({bucket['count']} entries, {bucket['total']:.2f})"
            self.customer.addItem(label, customer_id)
        if not summary:
            self.customer.addItem("(no unbilled billable time)", "")
        self.date = QLineEdit(_today())
        self.terms = QLineEdit()
        self.terms.setPlaceholderText("optional, e.g. Net 30; blank uses the customer's default terms")
        for label, widget in (("Customer", self.customer), ("Invoice date (YYYY-MM-DD)", self.date),
                              ("Terms (optional)", self.terms)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"customer_id": self.customer.currentData() or "", "posted_on": self.date.text().strip(),
                "terms": self.terms.text()}


class TimePage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.entries = []
        self.heading = QLabel("<h2>Time tracking</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}
        row = QHBoxLayout()
        for label, handler in (("New entry...", self._on_new), ("Delete entry", self._on_delete),
                               ("Invoice unbilled time...", self._on_invoice)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        self.table.setRowCount(0)
        self.entries = []
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Open or create a company to see its time entries.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            self.entries = time_tracking.list_entries(CompanyStore(ws.path))
            names = {party["id"]: party["name"] for party in party_book.list_parties(CompanyStore(ws.path))}
        except (TimeError, ValueError) as error:
            self.notice.setText(f"Time entries not available: {error}")
            return
        for entry in self.entries:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (entry["date"], entry["person"], names.get(entry["customer_id"], entry["customer_id"]),
                      entry["description"], entry["hours"], entry["rate"], entry["amount"],
                      "yes" if entry["billable"] else "no", entry["billed_invoice_id"])
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, entry["entry_id"])
                self.table.setItem(index, column, cell)
        self.table.resizeColumnsToContents()
        self.notice.setText("" if self.entries else "No time entries saved yet.")

    def _store(self):
        ws = self.window.workspace
        if ws is None:
            raise TimeError("No company is open. Nothing was changed.")
        return CompanyStore(ws.path)

    def _parties(self):
        return party_book.list_parties(self._store())

    def _selected_entry(self):
        row = self.table.currentRow()
        if row < 0:
            raise TimeError("Select a time entry first. Nothing was changed.")
        entry_id = self.table.item(row, 0).data(Qt.UserRole)
        match = next((entry for entry in self.entries if entry["entry_id"] == entry_id), None)
        if match is None:
            raise TimeError("Select a time entry first. Nothing was changed.")
        return match

    # --- actions (dialogs only choose values; the do_* methods do the work) ----
    def do_create(self, fields):
        try:
            entry = time_tracking.create_entry(self._store(), fields)
        except (TimeError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Time entry not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Time entry saved: {entry['hours']} h for {entry['person']}.")
        return entry

    def do_delete(self, entry_id):
        try:
            entry = time_tracking.delete_entry(self._store(), entry_id)
        except (TimeError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Time entry not deleted: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Time entry deleted: {entry['date']} {entry['person']}.")
        return entry

    def do_invoice(self, customer_id, posted_on, terms=None):
        try:
            count = len(time_tracking.list_entries(self._store(), customer_id=customer_id, unbilled_only=True))
            invoice_id = time_tracking.invoice_unbilled_time(self._store(), customer_id, posted_on, terms=terms)
        except (TimeError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Invoice not created: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Invoice {invoice_id} created from {count} time entry(ies). It is a saved "
                            "invoice; nothing was posted.")
        return invoice_id

    # --- dialogs ----------------------------------------------------------
    def _on_new(self):
        try:
            parties = self._parties()
        except (TimeError, ValueError) as error:
            self.notice.setText(str(error))
            return
        dialog = TimeEntryDialog(parties, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_create(dialog.values())

    def _on_delete(self):
        try:
            entry = self._selected_entry()
        except (TimeError, ValueError) as error:
            self.notice.setText(str(error))
            return
        self.do_delete(entry["entry_id"])

    def _on_invoice(self):
        try:
            store = self._store()
            parties = party_book.list_parties(store)
            summary = time_tracking.unbilled_summary(store)
        except (TimeError, ValueError) as error:
            self.notice.setText(str(error))
            return
        if not summary:
            self.notice.setText("No unbilled billable time to invoice.")
            return
        dialog = InvoiceTimeDialog(parties, summary, self)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_invoice(values["customer_id"], values["posted_on"], values["terms"] or None)

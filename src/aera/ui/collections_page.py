"""Overdue invoices and collections reminders screen.

The list comes from saved invoice balances (aera.party_book). A reminder is a PDF letter for one
customer's overdue invoices; email uses aera.email_send settings. Nothing here adds fees,
interest or postings.
"""
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import collections_reminders, party_book
from aera.collections_reminders import CollectionsError
from aera.storage import CompanyStore

COLUMNS = ("Customer", "Email", "Invoices", "Oldest due", "Days overdue", "Total due")
STATUS = ("Overdue invoices come from saved invoice balances. A reminder lists the overdue invoices; "
          "no fee, interest or posting is added.")


def _money(value):
    return f"{Decimal(str(value)):.2f}"


def _safe_name(text):
    safe = "".join(ch if ch.isalnum() or ch in "- _" else "-" for ch in str(text or "")).strip() or "customer"
    return safe.replace(" ", "-")


class CollectionsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.groups = []
        self.heading = QLabel("<h2>Overdue invoices and reminders</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("As of (YYYY-MM-DD)"))
        self.as_of = QLineEdit(date.today().isoformat())
        controls.addWidget(self.as_of)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(lambda: self.refresh())
        controls.addWidget(self.refresh_button)
        controls.addStretch(1)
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
        for label, handler in (("Print reminder PDF...", self._on_print), ("Email reminder...", self._on_email)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(controls)
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def _store(self):
        ws = self.window.workspace
        if ws is None:
            raise CollectionsError("No company is open. Nothing was read.")
        return CompanyStore(ws.path)

    def _as_of(self, as_of=None):
        day = self.as_of.text().strip() if as_of is None else str(as_of).strip()
        if not day:
            raise CollectionsError("Enter the as-of date (YYYY-MM-DD).")
        return day

    def refresh(self):
        """Reload overdue invoices for the chosen as-of date. Returns the rows, or None when refused."""
        ws = self.window.workspace
        self.table.setRowCount(0)
        self.groups = []
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Open or load a demo company to see overdue invoices.")
            return None
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        day = self.as_of.text().strip() or date.today().isoformat()
        try:
            rows = collections_reminders.overdue_invoices(self._store(), day)
        except CollectionsError as error:
            self.notice.setText(f"Overdue invoices not available: {error}")
            return None
        self.groups = collections_reminders.by_party(rows)
        for group in self.groups:
            index = self.table.rowCount()
            self.table.insertRow(index)
            oldest = min(row["due_on"] for row in group["rows"])
            days = max(row["days_overdue"] for row in group["rows"])
            values = (group["party_name"], group["party_email"], len(group["rows"]), oldest, days,
                      _money(group["total_balance"]))
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, group["party_id"])
                self.table.setItem(index, column, cell)
        self.table.resizeColumnsToContents()
        if not self.groups:
            self.notice.setText(f"No overdue invoices as of {day}.")
        return rows

    def selected_party_id(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.groups):
            raise CollectionsError("Select a customer in the table first.")
        return self.table.item(row, 0).data(Qt.UserRole)

    # --- actions (dialogs only choose paths; the do_* methods do the work) ---
    def do_print(self, party_id, path, as_of=None):
        """Write one customer's reminder letter PDF. Returns the path, or None when refused."""
        try:
            day = self._as_of(as_of)
            store = self._store()
            rows = [row for row in collections_reminders.overdue_invoices(store, day)
                    if row["party_id"] == party_id]
            if not rows:
                raise CollectionsError(f"No overdue invoices for this customer as of {day}. Nothing was written.")
            party = next((p for p in party_book.list_parties(store) if p["id"] == party_id), None)
            if party is None:
                raise CollectionsError("The customer record was not found. Nothing was written.")
            name = self._store().read().metadata.get("name", "") or ""
            pdf = collections_reminders.reminder_pdf(name, party, rows, day)
            Path(path).write_bytes(pdf)
        except CollectionsError as error:
            self._show(str(error))
            return None
        except OSError as error:
            self._show(f"Reminder PDF not saved: {error}")
            return None
        total = sum((row["balance"] for row in rows), Decimal("0"))
        self._show(f"Reminder PDF saved to {Path(path).name}: {len(rows)} invoice(s), total {_money(total)}.")
        return path

    def do_email(self, party_id, as_of=None, transport=None):
        """Email one customer their reminder. Returns the send result dict, or None when refused."""
        try:
            day = self._as_of(as_of)
            result = collections_reminders.reminder_email(getattr(self.window, "config_folder", None),
                                                          self._store(), party_id, day, transport=transport)
        except CollectionsError as error:
            self._show(str(error))
            return None
        self._show(f"Reminder emailed to {result['to']}.")
        return result

    def _show(self, text):
        self.notice.setText(text)

    # --- dialogs ----------------------------------------------------------
    def _on_print(self):
        try:
            party_id = self.selected_party_id()
        except CollectionsError as error:
            self._show(str(error))
            return
        party = next((p for p in self.groups if p["party_id"] == party_id), None)
        name = _safe_name(party["party_name"] if party else "customer")
        path, _ = QFileDialog.getSaveFileName(self, "Print reminder PDF", f"reminder-{name}.pdf",
                                              "PDF files (*.pdf)")
        if path:
            self.do_print(party_id, path)

    def _on_email(self):
        try:
            party_id = self.selected_party_id()
        except CollectionsError as error:
            self._show(str(error))
            return
        self.do_email(party_id)

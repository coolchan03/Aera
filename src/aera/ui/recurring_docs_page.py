"""Recurring invoices screen: templates saved inside the company file.

Templates are saved in records group "recurring_docs". Creating an invoice makes one saved invoice
record through aera.party_book; nothing posts to the ledger.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import party_book, recurring_docs
from aera.recurring import FREQUENCIES, FREQUENCY_LABELS
from aera.recurring_docs import RecurringDocError
from aera.storage import CompanyStore

COLUMNS = ("Number", "Name", "Customer", "Frequency", "Next date", "Status", "Total", "Last invoice")
STATUS = ("Recurring invoices are saved inside this company file. Creating an invoice makes a saved "
          "invoice record only; nothing is posted to the ledger.")


class TemplateDialog(QDialog):
    """New or edited recurring invoice template: name, customer, frequency, dates, terms and lines."""

    def __init__(self, customers, record=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit recurring invoice" if record is not None else "New recurring invoice")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("required, e.g. Monthly retainer")
        self.customer = QComboBox()
        for party in customers:
            self.customer.addItem(party["name"], party["id"])
        if not customers:
            self.customer.addItem("(no customers saved yet)", "")
        self.frequency = QComboBox()
        for frequency in FREQUENCIES:
            self.frequency.addItem(FREQUENCY_LABELS[frequency], frequency)
        self.next_date = QLineEdit(date.today().isoformat())
        self.terms = QLineEdit()
        self.terms.setPlaceholderText("optional, e.g. Net 30")
        form.addRow("Name", self.name)
        form.addRow("Customer", self.customer)
        form.addRow("Frequency", self.frequency)
        form.addRow("Next invoice date", self.next_date)
        form.addRow("Terms", self.terms)
        layout.addLayout(form)
        self.lines = QTableWidget(0, 2)
        self.lines.setHorizontalHeaderLabels(["Description", "Amount"])
        self.lines.horizontalHeader().setStretchLastSection(True)
        self.lines.verticalHeader().setVisible(False)
        self.lines.setFixedHeight(120)
        self.lines.itemChanged.connect(lambda _item: self._total())
        layout.addWidget(self.lines)
        row = QHBoxLayout()
        self.add_button = QPushButton("Add line")
        self.remove_button = QPushButton("Remove line")
        self.add_button.clicked.connect(lambda: self.add_line())
        self.remove_button.clicked.connect(self._remove_line)
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.total_label = QLabel("Total: 0.00")
        layout.addWidget(self.total_label)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if record is not None:
            self.name.setText(record["name"])
            index = self.customer.findData(record["customer_id"])
            if index < 0:
                self.customer.addItem(f"{record['customer_id']} (current)", record["customer_id"])
                index = self.customer.findData(record["customer_id"])
            self.customer.setCurrentIndex(index)
            self.frequency.setCurrentIndex(max(self.frequency.findData(record["frequency"]), 0))
            self.next_date.setText(record["next_date"])
            self.terms.setText(record["terms"])
            for line in record["lines"]:
                self.add_line(line["description"], line["amount"])
        else:
            self.add_line()
        self._total()

    def add_line(self, description="", amount=""):
        row = self.lines.rowCount()
        self.lines.insertRow(row)
        self.lines.setItem(row, 0, QTableWidgetItem(description))
        self.lines.setItem(row, 1, QTableWidgetItem(str(amount)))

    def _remove_line(self):
        row = self.lines.currentRow()
        if row >= 0:
            self.lines.removeRow(row)
            self._total()

    def _total(self):
        total = Decimal("0")
        try:
            for row in range(self.lines.rowCount()):
                item = self.lines.item(row, 1)
                text = item.text().strip() if item is not None else ""
                if text:
                    total += Decimal(text)
        except InvalidOperation:
            self.total_label.setText("Total: check the line amounts")
            return
        self.total_label.setText(f"Total: {total.quantize(Decimal('0.01'))}")

    def values(self):
        lines = []
        for row in range(self.lines.rowCount()):
            description = (self.lines.item(row, 0).text() if self.lines.item(row, 0) else "").strip()
            amount = (self.lines.item(row, 1).text() if self.lines.item(row, 1) else "").strip()
            if not description and not amount:
                continue
            lines.append({"description": description, "amount": amount})
        return {"name": self.name.text(), "customer_id": self.customer.currentData() or "",
                "frequency": self.frequency.currentData(), "next_date": self.next_date.text().strip(),
                "terms": self.terms.text(), "lines": lines}


class RecurringDocsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._records = []
        self.heading = QLabel("<h2>Recurring invoices</h2>")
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
        for label, handler in (("New template...", self._on_new), ("Edit template...", self._on_edit),
                               ("Pause / Resume", self._on_toggle_paused),
                               ("Create invoice now", self._on_create_now),
                               ("Delete template", self._on_remove)):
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

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _customers(self):
        if self.workspace is None:
            return []
        try:
            return [party for party in party_book.list_parties(self._store()) if party["kind"] == "customer"]
        except Exception:
            return []

    def refresh(self):
        self.table.setRowCount(0)
        self._records = []
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            records = recurring_docs.list_templates(self._store())
            parties = {party["id"]: party["name"] for party in party_book.list_parties(self._store())}
        except (RecurringDocError, party_book.RecordError, Exception) as error:
            self.notice.setText(f"Recurring invoices not available: {error}")
            return
        self._records = list(records)
        for record in records:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (record["number"], record["name"], parties.get(record["customer_id"], record["customer_id"]),
                      FREQUENCY_LABELS.get(record["frequency"], record["frequency"]), record["next_date"],
                      "Paused" if record["paused"] else "Active", record["total"], record["last_invoice_id"])
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.UserRole, record["template_id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        self.notice.setText("" if records else "No recurring invoice templates saved yet.")

    def selected_template_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def _find(self, template_id):
        return next((r for r in self._records if r["template_id"] == template_id), None)

    def do_select(self, template_id):
        """Select one template in the table. Returns the record or None."""
        record = self._find(template_id)
        if record is None:
            self.notice.setText("Select a template in the table first.")
            return None
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.UserRole) == template_id:
                self.table.selectRow(row)
                break
        return record

    def _show(self, text):
        self.notice.setText(text)

    def do_create(self, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = recurring_docs.create_template(self._store(), fields)
        except RecurringDocError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["template_id"])
        self._show(f"Recurring invoice {record['number']} saved. Nothing was posted.")
        return record

    def do_update(self, template_id, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = recurring_docs.update_template(self._store(), template_id, fields)
        except RecurringDocError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["template_id"])
        self._show(f"Recurring invoice {record['number']} updated. Nothing was posted.")
        return record

    def do_set_paused(self, template_id, paused):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = recurring_docs.set_paused(self._store(), template_id, paused)
        except RecurringDocError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(template_id)
        self._show(f"Template {record['number']} is now {'paused' if record['paused'] else 'active'}. "
                   "Nothing was posted.")
        return record

    def do_create_now(self, template_id, on_date=None):
        if self.workspace is None:
            self._show("No company is open. Nothing was created.")
            return None
        try:
            invoice_id = recurring_docs.create_now(self._store(), template_id, on_date)
        except RecurringDocError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(template_id)
        self._show(f"Created saved invoice {invoice_id}. The invoice is a record only and is not posted.")
        return invoice_id

    def do_remove(self, template_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        try:
            recurring_docs.delete_template(self._store(), template_id)
        except RecurringDocError as error:
            self._show(str(error))
            return False
        self.refresh()
        self._show("Template removed. Nothing was posted.")
        return True

    # --- dialog handlers (the do_* methods do the work) --------------------
    def _require_selection(self):
        template_id = self.selected_template_id() or (
            self._records[0]["template_id"] if len(self._records) == 1 else None)
        if template_id is None:
            self._show("Select a template in the table first.")
            return None
        return template_id

    def _on_new(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        dialog = TemplateDialog(self._customers(), None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_create(dialog.values())

    def _on_edit(self):
        template_id = self._require_selection()
        if template_id is None:
            return
        record = self._find(template_id)
        dialog = TemplateDialog(self._customers(), record, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_update(template_id, dialog.values())

    def _on_toggle_paused(self):
        template_id = self._require_selection()
        if template_id is not None:
            record = self._find(template_id)
            self.do_set_paused(template_id, not bool(record["paused"]))

    def _on_create_now(self):
        template_id = self._require_selection()
        if template_id is not None:
            self.do_create_now(template_id)

    def _on_remove(self):
        template_id = self._require_selection()
        if template_id is not None:
            self.do_remove(template_id)

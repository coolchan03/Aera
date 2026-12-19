"""Estimates screen: quotes saved inside the company file.

Estimates are saved in records group "estimates" and never post to the ledger. Converting an open
estimate makes one saved invoice record in the receivables book (aera.party_book); it is not posted.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import email_send, estimate_pdf, estimate_store, party_book
from aera.email_send import EmailError
from aera.estimate_store import EstimateStoreError
from aera.storage import CompanyStore

COLUMNS = ("Number", "Customer", "Date", "Expires", "Status", "Total", "Invoice")
STATUS = ("Estimates are saved inside this company file and are not posted to the ledger. "
          "Converting an open estimate creates a saved invoice record only; nothing is posted. "
          "An estimate PDF is a quote, not an invoice.")


def _fmt_money(value):
    try:
        return f"{Decimal(str(value)):.2f}"
    except (InvalidOperation, ValueError):
        return str(value if value is not None else "")


class EstimateDialog(QDialog):
    """New or edited estimate: customer, dates, terms, note and lines with a running total."""

    def __init__(self, customers, record=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit estimate" if record is not None else "New estimate")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.customer = QComboBox()
        for party in customers:
            self.customer.addItem(party["name"], party["id"])
        if not customers:
            self.customer.addItem("(no customers saved yet)", "")
        self.date = QLineEdit(date.today().isoformat())
        self.expiry = QLineEdit()
        self.expiry.setPlaceholderText("optional YYYY-MM-DD")
        self.terms = QLineEdit()
        self.terms.setPlaceholderText("optional, e.g. Net 30")
        self.note = QLineEdit()
        form.addRow("Customer", self.customer)
        form.addRow("Date", self.date)
        form.addRow("Expires", self.expiry)
        form.addRow("Terms", self.terms)
        form.addRow("Note", self.note)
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
            index = self.customer.findData(record["customer_id"])
            if index < 0:
                self.customer.addItem(f"{record['customer_id']} (current)", record["customer_id"])
                index = self.customer.findData(record["customer_id"])
            self.customer.setCurrentIndex(index)
            self.date.setText(record["date"])
            self.expiry.setText(record["expiry_date"])
            self.terms.setText(record["terms"])
            self.note.setText(record["note"])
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
        return {"customer_id": self.customer.currentData() or "", "date": self.date.text().strip(),
                "expiry_date": self.expiry.text().strip(), "terms": self.terms.text(),
                "note": self.note.text(), "lines": lines}


class EstimatesPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._records = []
        self.heading = QLabel("<h2>Estimates</h2>")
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
        for label, handler in (("New estimate...", self._on_new), ("Edit estimate...", self._on_edit),
                               ("Refuse", self._on_refuse), ("Mark expired", self._on_expire),
                               ("Convert to invoice...", self._on_convert), ("Remove estimate", self._on_remove),
                               ("Save PDF...", self._on_pdf), ("Email estimate...", self._on_email)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        self.recipient = QLineEdit()
        self.recipient.setPlaceholderText("leave blank to use the customer's saved email")
        email_row = QHBoxLayout()
        email_row.addWidget(QLabel("Email to"))
        email_row.addWidget(self.recipient, 1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addLayout(email_row)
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

    def _customer_name(self, customer_id):
        party = next((p for p in party_book.list_parties(self._store()) if p["id"] == customer_id), None)
        return party["name"] if party is not None else customer_id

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
            records = estimate_store.list_estimates(self._store())
            parties = {party["id"]: party["name"] for party in party_book.list_parties(self._store())}
        except (EstimateStoreError, party_book.RecordError, Exception) as error:
            if isinstance(error, (EstimateStoreError, party_book.RecordError)):
                self.notice.setText(f"Estimates not available: {error}")
                return
            self.notice.setText(f"Estimates not available: {error}")
            return
        self._records = list(records)
        for record in records:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (record["number"], parties.get(record["customer_id"], record["customer_id"]),
                      record["date"], record["expiry_date"], record["status"], record["total"],
                      record["invoice_id"])
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.UserRole, record["estimate_id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        self.notice.setText("" if records else "No estimates saved yet.")

    def selected_estimate_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def _find(self, estimate_id):
        return next((r for r in self._records if r["estimate_id"] == estimate_id), None)

    def do_select(self, estimate_id):
        """Select one saved estimate in the table. Returns the record or None."""
        record = self._find(estimate_id)
        if record is None:
            self.notice.setText("Select an estimate in the table first.")
            return None
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.UserRole) == estimate_id:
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
            record = estimate_store.create_estimate(self._store(), fields)
        except EstimateStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["estimate_id"])
        self._show(f"Estimate {record['number']} saved. Nothing was posted.")
        return record

    def do_update(self, estimate_id, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = estimate_store.update_estimate(self._store(), estimate_id, fields)
        except EstimateStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["estimate_id"])
        self._show(f"Estimate {record['number']} updated. Nothing was posted.")
        return record

    def do_set_status(self, estimate_id, status):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = estimate_store.set_status(self._store(), estimate_id, status)
        except EstimateStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(estimate_id)
        self._show(f"Estimate {record['number']} is now {record['status']}. Nothing was posted.")
        return record

    def do_convert(self, estimate_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was converted.")
            return None
        try:
            invoice_id = estimate_store.convert_to_invoice(self._store(), estimate_id)
        except EstimateStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(estimate_id)
        self._show(f"Converted to saved invoice {invoice_id}. The invoice is a record only and is not posted.")
        return invoice_id

    def do_remove(self, estimate_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        try:
            estimate_store.remove_estimate(self._store(), estimate_id)
        except EstimateStoreError as error:
            self._show(str(error))
            return False
        self.refresh()
        self._show("Estimate removed. Nothing was posted.")
        return True

    # --- PDF and email -----------------------------------------------------
    def _company_name(self):
        try:
            return CompanyStore(self.workspace.path).read().metadata.get("name", "") or ""
        except Exception:
            return ""

    def _customer(self, customer_id):
        try:
            return next((p for p in party_book.list_parties(self._store()) if p["id"] == customer_id), None)
        except Exception:
            return None

    def _build_pdf(self, estimate_id):
        """(record, pdf bytes) for one saved estimate. Raises EstimateStoreError or a PDF error."""
        if self.workspace is None:
            raise EstimateStoreError("No company is open. Nothing was printed.")
        record = estimate_store.get_estimate(self._store(), estimate_id)
        data = estimate_pdf.estimate_pdf(self._company_name(), record, self._customer(record["customer_id"]))
        return record, data

    def do_pdf(self, estimate_id):
        """Return the estimate PDF bytes, or None when refused (the notice says why)."""
        try:
            _record, data = self._build_pdf(estimate_id)
        except (EstimateStoreError, ValueError, RuntimeError) as error:
            self._show(f"Not printed: {error}")
            return None
        return data

    def do_save_pdf(self, estimate_id, path):
        """Write the estimate PDF to path. Returns True when saved."""
        try:
            record, data = self._build_pdf(estimate_id)
        except (EstimateStoreError, ValueError, RuntimeError) as error:
            self._show(f"Not printed: {error}")
            return False
        try:
            Path(path).write_bytes(data)
        except OSError as error:
            self._show(f"Not printed: {error}")
            return False
        self._show(f"PDF saved to {Path(path).name} (estimate {record['number']}).")
        return True

    def do_email(self, estimate_id, recipient="", *, transport=None):
        """Email one saved estimate as a PDF. Uses the typed address, else the customer's saved email.
        Returns the send result, or None when refused. Never sends without email settings."""
        if self.workspace is None:
            self._show("No company is open. Nothing was sent.")
            return None
        config_folder = getattr(self.window, "config_folder", None)
        if config_folder is None:
            self._show("Email settings folder is not available. Nothing was sent.")
            return None
        try:
            record, data = self._build_pdf(estimate_id)
            customer = self._customer(record["customer_id"]) or {}
            to = str(recipient or "").strip() or str(customer.get("email", "") or "").strip()
            if not to:
                raise EmailError("Add an email address on the customer record first, or type one. "
                                 "Nothing was sent.")
            company_name = self._company_name() or "Aera"
            name = str(customer.get("name", "") or "").strip()
            subject = f"Estimate {record['number']} from {company_name}"
            lines = [f"Hello {name}," if name else "Hello,", "",
                     f"Please find estimate {record['number']} attached.",
                     f"Date: {record['date']}"]
            if record.get("expiry_date"):
                lines.append(f"Expires: {record['expiry_date']}")
            lines.append(f"Total: {_fmt_money(record['total'])}")
            if record.get("terms"):
                lines.append(f"Terms: {record['terms']}")
            lines += ["", "This is an estimate, not an invoice. Nothing has been posted to the ledger.", "",
                      company_name]
            body = "\n".join(lines).rstrip() + "\n"
            safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in record["number"]) or "estimate"
            settings = email_send.load_email_settings(config_folder)
            result = email_send.send_email(config_folder, settings, to=to, subject=subject, body=body,
                                           attachments=[(f"{safe}.pdf", data)], transport=transport)
        except (EstimateStoreError, EmailError, ValueError, RuntimeError) as error:
            self._show(f"Not emailed: {error}")
            return None
        self._show(f"Emailed estimate {record['number']} to {result['to']}.")
        return result

    # --- dialog handlers (the do_* methods do the work) --------------------
    def _require_selection(self):
        estimate_id = self.selected_estimate_id() or (self._records[0]["estimate_id"] if len(self._records) == 1 else None)
        if estimate_id is None:
            self._show("Select an estimate in the table first.")
            return None
        return estimate_id

    def _on_new(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        dialog = EstimateDialog(self._customers(), None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_create(dialog.values())

    def _on_edit(self):
        estimate_id = self._require_selection()
        if estimate_id is None:
            return
        record = self._find(estimate_id)
        dialog = EstimateDialog(self._customers(), record, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_update(estimate_id, dialog.values())

    def _on_refuse(self):
        estimate_id = self._require_selection()
        if estimate_id is not None:
            self.do_set_status(estimate_id, "refused")

    def _on_expire(self):
        estimate_id = self._require_selection()
        if estimate_id is not None:
            self.do_set_status(estimate_id, "expired")

    def _on_convert(self):
        estimate_id = self._require_selection()
        if estimate_id is not None:
            self.do_convert(estimate_id)

    def _on_remove(self):
        estimate_id = self._require_selection()
        if estimate_id is not None:
            self.do_remove(estimate_id)

    def _on_pdf(self):
        estimate_id = self._require_selection()
        if estimate_id is None:
            return
        record = self._find(estimate_id)
        number = record["number"] if record is not None else "estimate"
        path, _ = QFileDialog.getSaveFileName(self, "Save estimate PDF", f"{number}.pdf", "PDF files (*.pdf)")
        if path:
            self.do_save_pdf(estimate_id, path)

    def _on_email(self):
        estimate_id = self._require_selection()
        if estimate_id is not None:
            self.do_email(estimate_id, self.recipient.text())

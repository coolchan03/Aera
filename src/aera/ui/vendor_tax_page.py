"""Vendor W-9 and 1099 tracking screen (records only; no tax form; no built-in threshold)."""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import vendor_tax_store
from aera.storage import CompanyStore
from aera.vendor_tax_store import NOT_TRACKED, VendorTaxError
from aera.vendors import VendorError

COLUMNS = ("Vendor", "1099 eligible", "Reason", "W-9 status", "Requested", "Received",
           "Last four", "Paid this year")
STATUS = ("Vendor W-9 and 1099 tracking is saved inside this company file. Paid totals come from saved "
          "vendor bill payments and paid-now expenses. No tax form is produced, no threshold is built "
          "in, and nothing posts to the ledger. Only the last four digits of a tax id may be stored.")


class EligibilityDialog(QDialog):
    """Inputs for the 1099 eligibility flag and its required reason."""

    def __init__(self, vendor_name, entry=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"1099 eligibility: {vendor_name}")
        form = QFormLayout(self)
        self.eligible = QCheckBox("Track this vendor for 1099 reporting")
        self.eligible.setChecked(bool(entry and entry["eligible_1099"]))
        self.reason = QLineEdit(entry["eligibility_reason"] if entry else "")
        self.reason.setPlaceholderText("Required when tracked: why this vendor is eligible")
        form.addRow(self.eligible)
        form.addRow("Reason", self.reason)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return self.eligible.isChecked(), self.reason.text()


class DateDialog(QDialog):
    """One date input, e.g. the W-9 request date."""

    def __init__(self, title, label, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        form = QFormLayout(self)
        self.on = QLineEdit(date.today().isoformat())
        self.on.setPlaceholderText("YYYY-MM-DD")
        form.addRow(label, self.on)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return self.on.text().strip()


class W9ReceiveDialog(QDialog):
    """Inputs to mark a requested W-9 as received."""

    def __init__(self, vendor_name, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"W-9 received: {vendor_name}")
        form = QFormLayout(self)
        self.received_on = QLineEdit(date.today().isoformat())
        self.received_on.setPlaceholderText("YYYY-MM-DD")
        self.sha256 = QLineEdit()
        self.sha256.setPlaceholderText("64-character lowercase SHA-256 of the saved document")
        self.last_four = QLineEdit()
        self.last_four.setPlaceholderText("Last four digits only (optional)")
        for label, widget in (("Received on", self.received_on), ("Document SHA-256", self.sha256),
                              ("Last four", self.last_four)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"received_on": self.received_on.text().strip(), "document_sha256": self.sha256.text().strip(),
                "last_four": self.last_four.text().strip()}


class VendorTaxPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Vendor W-9 and 1099 tracking</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        picker = QHBoxLayout()
        self.year = QLineEdit(str(date.today().year))
        self.year.setMaximumWidth(80)
        self.threshold = QLineEdit()
        self.threshold.setPlaceholderText("Type the threshold you use")
        self.threshold_source = QLineEdit()
        self.threshold_source.setPlaceholderText("Source for this threshold (rule year or authority)")
        self.summary_button = QPushButton("Show summary")
        self.summary_button.clicked.connect(self._on_summary)
        for label, widget in (("Year", self.year), ("Threshold", self.threshold),
                              ("Threshold source", self.threshold_source)):
            picker.addWidget(QLabel(label))
            picker.addWidget(widget)
        picker.addWidget(self.summary_button)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        actions = QHBoxLayout()
        for label, handler in (("Set eligibility...", self._on_eligibility),
                               ("Request W-9...", self._on_request),
                               ("Mark W-9 received...", self._on_receive),
                               ("Mark W-9 missing...", self._on_missing),
                               ("Remove tracking", self._on_remove)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            actions.addWidget(button)
        actions.addStretch(1)
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(picker)
        layout.addWidget(self.table)
        layout.addLayout(actions)
        layout.addWidget(QLabel("Summary"))
        layout.addWidget(self.summary_label)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self._entries = {}
        self._vendors = {}
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _show(self, text):
        self.notice.setText(text)

    def _current_year(self):
        text = (self.year.text() if hasattr(self, "year") else str(date.today().year)).strip()
        try:
            return vendor_tax_store._year(text)
        except VendorTaxError:
            return None

    def refresh(self):
        self.table.setRowCount(0)
        self._entries = {}
        self._vendors = {}
        if self.workspace is None:
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if self.workspace.demo else "") + STATUS)
        store = self._store()
        try:
            vendors = vendor_tax_store._vendors(store)
            entries = vendor_tax_store.list_entries(store)
        except (VendorTaxError, VendorError) as error:
            self.notice.setText(str(error))
            return
        year = self._current_year()
        paid = {}
        year_note = ""
        if year is None:
            year_note = f" Year {self.year.text().strip()!r} is not valid; paid totals are not shown."
        else:
            try:
                paid = vendor_tax_store.paid_by_vendor(store, year)
            except (VendorTaxError, VendorError) as error:
                year_note = f" Paid totals are not available: {error}"
        self._entries = {e["party_id"]: e for e in entries}
        self._vendors = {p["id"]: p for p in vendors}
        for party in vendors:
            entry = self._entries.get(party["id"])
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (party.get("name", ""), "yes" if entry and entry["eligible_1099"] else "no",
                      entry["eligibility_reason"] if entry else "",
                      entry["w9_status"] if entry else NOT_TRACKED,
                      entry["requested_on"] if entry else "",
                      entry["received_on"] if entry else "",
                      entry["last_four"] if entry else "",
                      format(paid.get(party["id"], vendor_tax_store.Decimal("0.00")), "f"))
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, party["id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        if not vendors:
            self.notice.setText("No vendors are saved yet. Add vendors on the Customers and vendors page."
                                + year_note)
        elif year_note:
            self.notice.setText(year_note.strip())

    def selected_party_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def _refresh_and(self, party_id, message):
        self.refresh()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == party_id:
                self.table.selectRow(row)
                break
        self._show(message)

    def do_set_eligibility(self, party_id, eligible, reason):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            entry = vendor_tax_store.set_eligibility(self._store(), party_id, eligible, reason)
        except VendorTaxError as error:
            self._show(str(error))
            return None
        self._refresh_and(party_id, "1099 eligibility saved. Nothing was posted.")
        return entry

    def do_request_w9(self, party_id, requested_on):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            entry = vendor_tax_store.request_w9(self._store(), party_id, requested_on)
        except VendorTaxError as error:
            self._show(str(error))
            return None
        self._refresh_and(party_id, "W-9 marked as requested. Nothing was posted.")
        return entry

    def do_receive_w9(self, party_id, received_on, document_sha256, last_four=None):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            entry = vendor_tax_store.receive_w9(self._store(), party_id, received_on,
                                                document_sha256, last_four)
        except VendorTaxError as error:
            self._show(str(error))
            return None
        self._refresh_and(party_id, "W-9 marked as received. Nothing was posted.")
        return entry

    def do_mark_missing(self, party_id, on):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            entry = vendor_tax_store.mark_w9_missing(self._store(), party_id, on)
        except VendorTaxError as error:
            self._show(str(error))
            return None
        self._refresh_and(party_id, "W-9 marked as missing again. Nothing was posted.")
        return entry

    def do_remove(self, party_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        try:
            vendor_tax_store.remove_entry(self._store(), party_id)
        except VendorTaxError as error:
            self._show(str(error))
            return False
        self.refresh()
        self._show("Vendor tracking removed. The vendor record is unchanged. Nothing was posted.")
        return True

    def do_summary(self, year, threshold, threshold_source):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            summary = vendor_tax_store.w9_summary(self._store(), year, threshold, threshold_source)
        except (VendorTaxError, VendorError) as error:
            self.summary_label.setText("")
            self._show(str(error))
            return None
        flagged = [row["name"] for row in summary["rows"] if row["needs_w9"]]
        needed = ", ".join(flagged) if flagged else "none"
        self.summary_label.setText(
            f"Year {summary['year']}: total saved vendor payments {format(summary['total_paid'], '.2f')}. "
            f"Threshold {format(summary['threshold'], '.2f')} from source: {summary['threshold_source']}. "
            f"Vendors that need a W-9: {needed}.")
        self._show("Summary uses saved vendor bill payments and paid-now expenses. "
                   "Vendor refunds are not deducted. No tax form was produced.")
        return summary

    def _on_summary(self):
        self.do_summary(self.year.text(), self.threshold.text(), self.threshold_source.text())

    def _target(self):
        party_id = self.selected_party_id()
        if party_id is None:
            self._show("Select a vendor in the table first.")
            return None, None
        return party_id, self._vendors.get(party_id, {}).get("name", "Vendor")

    def _on_eligibility(self):
        party_id, name = self._target()
        if party_id is None:
            return
        dialog = EligibilityDialog(name, self._entries.get(party_id), self)
        if dialog.exec() == QDialog.Accepted:
            eligible, reason = dialog.values()
            self.do_set_eligibility(party_id, eligible, reason)

    def _on_request(self):
        party_id, name = self._target()
        if party_id is None:
            return
        dialog = DateDialog(f"Request W-9: {name}", "Request date", self)
        if dialog.exec() == QDialog.Accepted:
            self.do_request_w9(party_id, dialog.values())

    def _on_receive(self):
        party_id, name = self._target()
        if party_id is None:
            return
        dialog = W9ReceiveDialog(name, self)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_receive_w9(party_id, values["received_on"], values["document_sha256"],
                               values["last_four"])

    def _on_missing(self):
        party_id, name = self._target()
        if party_id is None:
            return
        dialog = DateDialog(f"Mark W-9 missing: {name}", "Date", self)
        if dialog.exec() == QDialog.Accepted:
            self.do_mark_missing(party_id, dialog.values())

    def _on_remove(self):
        party_id = self.selected_party_id()
        if party_id is None:
            self._show("Select a vendor in the table first.")
            return
        self.do_remove(party_id)

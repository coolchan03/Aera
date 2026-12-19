"""Sales tax screen: company-defined rates with source notes, customer exemption certificates and a
summary of tax collected from saved invoices.

Rates and exemptions live in the company file (records group "sales_tax"). No rate is built in; the
user types each rate and must give its source note. Tax is applied when an invoice is created and
posted through the common posting path; nothing here files a return.
"""
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import party_book, sales_tax_store
from aera.sales_tax_store import SalesTaxStoreError
from aera.state_sales_tax_rates import JURISDICTIONS, reference
from aera.storage import CompanyStore
from aera.ui import entry_service, services

ACTOR = "aera-desktop-salestax"
STATUS = ("Rates and exemption certificates are saved inside this company file. Each rate needs its "
          "source note. Tax is applied when an invoice is created; nothing is filed.")
RATE_COLUMNS = ("Name", "Percent", "Payable account", "Source note", "Active")
EXEMPTION_COLUMNS = ("Customer", "Certificate", "Reason", "Expires")


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setSelectionMode(QTableWidget.SingleSelection)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    return table


def _account_label(names, account_id):
    return names.get(account_id) or account_id


class RateDialog(QDialog):
    """New or edited sales tax rate: name, percent, payable account, source note, active."""

    def __init__(self, accounts, rate=None, parent=None, prefill=None):
        super().__init__(parent)
        self.setWindowTitle("Edit sales tax rate" if rate is not None else "New sales tax rate")
        self.name = QLineEdit()
        self.percent = QLineEdit()
        self.percent.setPlaceholderText("For example 8.25")
        self.payable = QComboBox()
        for acct_id, name, _type in accounts:
            self.payable.addItem(f"{name} ({acct_id})", acct_id)
        self.source = QLineEdit()
        self.source.setPlaceholderText("Where the rate comes from (required)")
        self.active = QCheckBox("Active")
        self.active.setChecked(True)
        form = QFormLayout(self)
        form.addRow("Name", self.name)
        form.addRow("Rate percent", self.percent)
        form.addRow("Payable account", self.payable)
        form.addRow("Source note", self.source)
        form.addRow("", self.active)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        if rate is not None:
            self.name.setText(rate["name"])
            self.percent.setText(str(rate["rate_percent"]))
            index = self.payable.findData(rate["payable_account_id"])
            if index >= 0:
                self.payable.setCurrentIndex(index)
            self.source.setText(rate["source_note"])
            self.active.setChecked(bool(rate["active"]))
        elif prefill is not None:
            self.name.setText(str(prefill.get("name") or ""))
            self.percent.setText("" if prefill.get("rate_percent") is None else str(prefill["rate_percent"]))
            self.source.setText(str(prefill.get("source_note") or ""))
            self.active.setChecked(bool(prefill.get("active", True)))
            index = self.payable.findData(prefill.get("payable_account_id") or "")
            if index >= 0:
                self.payable.setCurrentIndex(index)

    def values(self):
        return {"name": self.name.text(), "rate_percent": self.percent.text(),
                "payable_account_id": self.payable.currentData(), "source_note": self.source.text(),
                "active": self.active.isChecked()}


class ExemptionDialog(QDialog):
    """New customer exemption certificate: customer, certificate, reason, optional expiry date."""

    def __init__(self, customers, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New exemption certificate")
        self.customer = QComboBox()
        for party in customers:
            self.customer.addItem(party["name"], party["id"])
        self.certificate = QLineEdit()
        self.reason = QLineEdit()
        self.expires = QLineEdit()
        self.expires.setPlaceholderText("optional YYYY-MM-DD; blank never expires")
        form = QFormLayout(self)
        form.addRow("Customer", self.customer)
        form.addRow("Certificate", self.certificate)
        form.addRow("Reason", self.reason)
        form.addRow("Expires on", self.expires)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"customer_id": self.customer.currentData(), "certificate": self.certificate.text(),
                "reason": self.reason.text(), "expires_on": self.expires.text()}


class SalesTaxPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Sales tax rates and exemptions</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.rates = _table(RATE_COLUMNS)
        self.exemptions = _table(EXEMPTION_COLUMNS)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self._rate_ids = []
        self._exemption_ids = []
        self.buttons = {}
        row = QHBoxLayout()
        for label, handler in (("New rate...", self._on_new_rate), ("Edit rate...", self._on_edit_rate),
                               ("Activate/Deactivate", self._on_toggle_rate), ("Remove rate", self._on_remove_rate),
                               ("New exemption...", self._on_new_exemption),
                               ("Remove exemption", self._on_remove_exemption)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        state_row = QHBoxLayout()
        state_row.addWidget(QLabel("State rate reference"))
        self.state_rate = QComboBox()
        for item in JURISDICTIONS:
            if item.rate_percent is None:
                label = f"{item.name} ({item.code}) no general statewide sales tax"
            else:
                label = f"{item.name} ({item.code}) {item.rate_percent}%"
            self.state_rate.addItem(label, item.code)
        state_row.addWidget(self.state_rate)
        self.state_rate_button = QPushButton("New rate from state...")
        self.state_rate_button.clicked.connect(self._on_new_rate_from_state)
        state_row.addWidget(self.state_rate_button)
        state_row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(state_row)
        layout.addWidget(QLabel("Sales tax rates"))
        layout.addWidget(self.rates)
        layout.addLayout(row)
        layout.addWidget(QLabel("Customer exemption certificates"))
        layout.addWidget(self.exemptions)
        layout.addWidget(self.summary)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    # --- state ------------------------------------------------------------
    def _workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self._workspace().path)

    def _names(self):
        if self._workspace() is None:
            return {}
        return {acct_id: name for acct_id, name, _type in entry_service.accounts(self._workspace())}

    @staticmethod
    def _party_names(workspace):
        return {p["id"]: p["name"] for p in services.list_parties(workspace)}

    def tax_collected(self):
        """Tax collected from saved invoices: list of {rate_id, name, percent, tax (Decimal), count}."""
        ws = self._workspace()
        if ws is None:
            return []
        totals = {}
        for row in party_book.list_documents(self._store(), "AR"):
            try:
                tax = Decimal(str(row.get("tax_amount", "0.00") or "0.00"))
            except (InvalidOperation, ValueError):
                continue
            if tax <= 0:
                continue
            key = row.get("tax_rate_id") or ""
            entry = totals.setdefault(key, {"rate_id": key, "name": row.get("tax_rate_name") or "Sales tax",
                                           "percent": row.get("tax_rate_percent") or "",
                                           "tax": Decimal("0.00"), "count": 0})
            entry["tax"] += tax
            entry["count"] += 1
        return sorted(totals.values(), key=lambda e: (e["name"], e["rate_id"]))

    def refresh(self):
        ws = self._workspace()
        self.rates.setRowCount(0)
        self.exemptions.setRowCount(0)
        self._rate_ids = []
        self._exemption_ids = []
        if ws is None:
            self.status.setText(STATUS)
            self.summary.setText("")
            self.notice.setText("No company is open. Open a company or load the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        names = self._names()
        parties = self._party_names(ws)
        try:
            store = self._store()
            rates = sales_tax_store.list_rates(store)
            exemptions = sales_tax_store.list_exemptions(store)
        except SalesTaxStoreError as error:
            self.notice.setText(str(error))
            return
        for rate in rates:
            row = self.rates.rowCount()
            self.rates.insertRow(row)
            values = (rate["name"], str(rate["rate_percent"]), _account_label(names, rate["payable_account_id"]),
                      rate["source_note"], "yes" if rate["active"] else "no")
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, rate["rate_id"])
                self.rates.setItem(row, column, item)
            self._rate_ids.append(rate["rate_id"])
        for exemption in exemptions:
            row = self.exemptions.rowCount()
            self.exemptions.insertRow(row)
            values = (parties.get(exemption["customer_id"], exemption["customer_id"]), exemption["certificate"],
                      exemption["reason"], exemption["expires_on"] or "never")
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, exemption["exemption_id"])
                self.exemptions.setItem(row, column, item)
            self._exemption_ids.append(exemption["exemption_id"])
        self.rates.resizeColumnsToContents()
        self.exemptions.resizeColumnsToContents()
        collected = self.tax_collected()
        if collected:
            parts = [f"{e['name']} ({e['percent']}%): {e['tax']:.2f} from {e['count']} invoice(s)"
                     for e in collected]
            self.summary.setText("Tax collected on saved invoices: " + "; ".join(parts) + ".")
        else:
            self.summary.setText("Tax collected on saved invoices: none yet.")

    def _selected_rate_id(self):
        row = self.rates.currentRow()
        if row < 0 or row >= len(self._rate_ids):
            return None
        return self._rate_ids[row]

    def _selected_exemption_id(self):
        row = self.exemptions.currentRow()
        if row < 0 or row >= len(self._exemption_ids):
            return None
        return self._exemption_ids[row]

    # --- state rate reference ---------------------------------------------
    def state_rate_fields(self, code):
        """Prefill fields for a company rate from a researched state reference, or None for an unknown code.
        The user still chooses the payable account and saves the rate; nothing is saved here."""
        ref = reference(code)
        if ref is None:
            return None
        source = f"{ref['agency']} — {ref['url']} (checked {ref['checked']})"
        if len(source) > 300:
            source = f"{ref['agency']} — {ref['url']}"
        if len(source) > 300:
            source = source[:300]
        return {"name": f"{ref['name']} state sales tax",
                "rate_percent": None if ref["rate_percent"] is None else str(ref["rate_percent"]),
                "payable_account_id": "", "source_note": source, "active": True}

    # --- actions (dialogs only choose values; do_* methods do the work) ---
    def do_save_rate(self, fields, rate_id=None):
        try:
            if self._workspace() is None:
                raise SalesTaxStoreError("No company is open. Nothing was saved.")
            rate = sales_tax_store.save_rate(self._store(), fields, rate_id=rate_id)
        except SalesTaxStoreError as error:
            self.notice.setText(str(error))
            return None
        self.refresh()
        self.notice.setText(f"Sales tax rate {rate['name']!r} saved. Nothing was filed.")
        return rate

    def do_set_active(self, rate_id, active):
        try:
            if self._workspace() is None:
                raise SalesTaxStoreError("No company is open. Nothing was saved.")
            rate = sales_tax_store.set_rate_active(self._store(), rate_id, active)
        except SalesTaxStoreError as error:
            self.notice.setText(str(error))
            return None
        self.refresh()
        self.notice.setText(f"Rate {rate['name']!r} is now {'active' if active else 'inactive'}.")
        return rate

    def do_toggle_rate(self, rate_id):
        try:
            current = sales_tax_store.get_rate(self._store(), rate_id)
        except SalesTaxStoreError as error:
            self.notice.setText(str(error))
            return None
        return self.do_set_active(rate_id, not current["active"])

    def do_remove_rate(self, rate_id):
        try:
            if self._workspace() is None:
                raise SalesTaxStoreError("No company is open. Nothing was removed.")
            sales_tax_store.remove_rate(self._store(), rate_id)
        except SalesTaxStoreError as error:
            self.notice.setText(str(error))
            return False
        self.refresh()
        self.notice.setText("Sales tax rate removed.")
        return True

    def do_add_exemption(self, fields):
        try:
            if self._workspace() is None:
                raise SalesTaxStoreError("No company is open. Nothing was saved.")
            exemption = sales_tax_store.save_exemption(self._store(), fields)
        except SalesTaxStoreError as error:
            self.notice.setText(str(error))
            return None
        self.refresh()
        self.notice.setText(f"Exemption certificate {exemption['certificate']!r} saved.")
        return exemption

    def do_remove_exemption(self, exemption_id):
        try:
            if self._workspace() is None:
                raise SalesTaxStoreError("No company is open. Nothing was removed.")
            sales_tax_store.remove_exemption(self._store(), exemption_id)
        except SalesTaxStoreError as error:
            self.notice.setText(str(error))
            return False
        self.refresh()
        self.notice.setText("Exemption certificate removed.")
        return True

    # --- dialogs ----------------------------------------------------------
    def _accounts(self):
        if self._workspace() is None:
            return []
        return entry_service.accounts(self._workspace())

    def _customers(self):
        if self._workspace() is None:
            return []
        return [p for p in services.list_parties(self._workspace()) if p["kind"] == "customer"]

    def _on_new_rate(self):
        accounts = self._accounts()
        if not accounts:
            self.notice.setText("No accounts to choose from: this company has no account list yet. "
                                "Nothing was saved.")
            return
        dialog = RateDialog(accounts, None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_save_rate(dialog.values())

    def _on_new_rate_from_state(self):
        code = self.state_rate.currentData()
        fields = self.state_rate_fields(code)
        if fields is None:
            self.notice.setText("Unknown state code. Nothing was saved.")
            return
        if fields["rate_percent"] is None:
            ref = reference(code)
            self.notice.setText(f"{ref['name']} has no general statewide sales tax. "
                                "Add a local rate yourself with its source. Nothing was saved.")
            return
        accounts = self._accounts()
        if not accounts:
            self.notice.setText("No accounts to choose from: this company has no account list yet. "
                                "Nothing was saved.")
            return
        dialog = RateDialog(accounts, None, self, prefill=fields)
        if dialog.exec() == QDialog.Accepted:
            self.do_save_rate(dialog.values())

    def _on_edit_rate(self):
        rate_id = self._selected_rate_id()
        if rate_id is None:
            self.notice.setText("Select a rate first. Nothing was changed.")
            return
        accounts = self._accounts()
        if not accounts:
            self.notice.setText("No accounts to choose from: this company has no account list yet. "
                                "Nothing was saved.")
            return
        try:
            rate = sales_tax_store.get_rate(self._store(), rate_id)
        except SalesTaxStoreError as error:
            self.notice.setText(str(error))
            return
        dialog = RateDialog(accounts, rate, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_save_rate(dialog.values(), rate_id=rate_id)

    def _on_toggle_rate(self):
        rate_id = self._selected_rate_id()
        if rate_id is None:
            self.notice.setText("Select a rate first. Nothing was changed.")
            return
        self.do_toggle_rate(rate_id)

    def _on_remove_rate(self):
        rate_id = self._selected_rate_id()
        if rate_id is None:
            self.notice.setText("Select a rate first. Nothing was removed.")
            return
        self.do_remove_rate(rate_id)

    def _on_new_exemption(self):
        customers = self._customers()
        if not customers:
            self.notice.setText("No customers to choose from. Add a customer first. Nothing was saved.")
            return
        dialog = ExemptionDialog(customers, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_exemption(dialog.values())

    def _on_remove_exemption(self):
        exemption_id = self._selected_exemption_id()
        if exemption_id is None:
            self.notice.setText("Select an exemption first. Nothing was removed.")
            return
        self.do_remove_exemption(exemption_id)

"""Pay bills screen: open vendor bills with payment recording and posting.

Balances and rows come from aera.pay_bills (saved records only). Recording a payment and posting
it use the same aera.ui.services calls as the documents screen; refusals show verbatim in the
notice label and nothing is saved on refusal.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from aera.party_book import RecordError
from aera.pay_bills import PayBillsError, bill_detail, bill_payments, open_bills
from aera.storage import CompanyStore
from aera.ui import services

COLUMNS = ("Number", "Vendor", "Date", "Due", "Total", "Open balance", "Posted")
PAYMENT_COLUMNS = ("Payment", "Date", "Amount", "Ledger")
STATUS = ("Open vendor bills with their saved balances. Recording a payment and posting it use the "
          "same paths as the documents screen. Amounts come from the saved records; no balance is "
          "calculated here.")


def _today():
    return date.today().isoformat()


def _display_amount(text):
    try:
        value = Decimal(str(text))
    except InvalidOperation:
        return str(text)
    return f"{value:.2f}"


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return table


class PayBillDialog(QDialog):
    """Record a payment on one open bill: amount and date."""

    def __init__(self, bill, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Pay {bill['number']}")
        form = QFormLayout(self)
        form.addRow("Vendor", QLabel(bill["vendor_name"]))
        form.addRow("Open balance", QLabel(bill["balance"]))
        self.amount = QLineEdit(bill["balance"])
        self.date = QLineEdit(_today())
        form.addRow("Amount", self.amount)
        form.addRow("Date (YYYY-MM-DD)", self.date)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"amount": self.amount.text(), "posted_on": self.date.text().strip()}


class PayBillsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.bills = []
        self.payments = []
        self.heading = QLabel("<h2>Pay bills</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.table = _table(COLUMNS)
        self.table.itemSelectionChanged.connect(self._on_row_changed)
        self.payments_label = QLabel("Select a bill to see its payments.")
        self.payments_table = _table(PAYMENT_COLUMNS)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}
        row = QHBoxLayout()
        for label, handler in (("Record payment...", self._on_record), ("Post payment", self._on_post)):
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
        layout.addWidget(self.payments_label)
        layout.addWidget(self.payments_table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        ws = self.workspace
        if ws is None:
            raise PayBillsError("No company is open. Nothing was changed.")
        return CompanyStore(ws.path)

    def refresh(self):
        self.table.setRowCount(0)
        self.payments_table.setRowCount(0)
        self.bills = []
        self.payments = []
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.payments_label.setText("Select a bill to see its payments.")
            self.notice.setText("No company is open. Open or create a company to pay its bills.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            self.bills = open_bills(self._store())
        except PayBillsError as error:
            self.notice.setText(f"Open bills not available: {error}")
            return
        for bill in self.bills:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (bill["number"], bill["vendor_name"], bill["posted_on"], bill["due_on"] or "-",
                      _display_amount(bill["total"]), _display_amount(bill["balance"]),
                      "yes" if bill["posted"] else "no")
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, bill["id"])
                self.table.setItem(row, column, cell)
        self.table.resizeColumnsToContents()
        if self.bills:
            self.table.selectRow(0)
            self._on_row_changed()
            self.notice.setText("")
        else:
            self.payments_label.setText("Select a bill to see its payments.")
            self.notice.setText("No open vendor bills.")

    def selected_bill_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def selected_payment_id(self):
        row = self.payments_table.currentRow()
        if row < 0 or row >= len(self.payments):
            return None
        return self.payments[row]["payment_id"]

    def _find_bill(self, doc_id):
        wanted = str(doc_id or "").strip()
        return next((b for b in self.bills if b["id"] == wanted or b["number"] == wanted), None)

    def do_select_bill(self, doc_id):
        """Show saved payments for one bill. Returns the payment rows or None."""
        if self.workspace is None:
            self.notice.setText("No company is open.")
            return None
        try:
            self.payments = bill_payments(self._store(), doc_id)
        except PayBillsError as error:
            self.payments = []
            self.payments_table.setRowCount(0)
            self.notice.setText(str(error))
            return None
        self.payments_table.setRowCount(0)
        for payment in self.payments:
            row = self.payments_table.rowCount()
            self.payments_table.insertRow(row)
            for column, value in enumerate((payment["payment_id"], payment["posted_on"],
                                            _display_amount(payment["amount"]), payment["ledger"])):
                self.payments_table.setItem(row, column, QTableWidgetItem(str(value)))
        self.payments_table.resizeColumnsToContents()
        if self.payments:
            self.payments_table.selectRow(len(self.payments) - 1)
            bill = self._find_bill(doc_id)
            label = f" on {bill['number']}" if bill else ""
            self.payments_label.setText(f"Saved payments{label}. Select one and post it.")
        else:
            self.payments_label.setText("No payments saved on this bill yet.")
        return self.payments

    def _on_row_changed(self):
        doc_id = self.selected_bill_id()
        if doc_id is not None:
            self.do_select_bill(doc_id)

    def _require_selection(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.bills):
            self.notice.setText("Select a bill in the table first. Nothing was changed.")
            return None
        return self.bills[row]

    def _show(self, text):
        self.notice.setText(text)

    def do_record_payment(self, doc_id, amount, posted_on):
        """Save a payment on one open bill. Returns the new payment id, or None on refusal."""
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was paid.")
            return None
        try:
            payment_id = services.record_payment(ws, doc_id, amount, posted_on)
        except RecordError as error:
            self.refresh()
            self._show(f"Not recorded: {error}")
            return None
        self.refresh()
        bill = self._find_bill(doc_id)
        if bill is not None:
            for index in range(self.table.rowCount()):
                if self.table.item(index, 0).data(Qt.UserRole) == bill["id"]:
                    self.table.selectRow(index)
                    break
        self._show(f"Payment {payment_id} recorded on {doc_id}. It is pending native until posted.")
        return payment_id

    def do_post_payment(self, doc_id, payment_id):
        """Post one saved payment through the shared posting path. Returns the link or None."""
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was posted.")
            return None
        try:
            link = services.post_payment(ws, doc_id, payment_id)
        except RecordError as error:
            self._show(f"Not posted: {error}")
            return None
        self.refresh()
        self._show(f"Payment {payment_id} posted to the ledger as transaction {link.native_transaction_id}.")
        return link

    def do_pay(self, doc_id, amount, posted_on, post=False):
        """Record a payment and optionally post it. Returns {payment_id, posted, link} or None."""
        payment_id = self.do_record_payment(doc_id, amount, posted_on)
        if payment_id is None:
            return None
        if not post:
            return {"payment_id": payment_id, "posted": False, "link": None}
        link = self.do_post_payment(doc_id, payment_id)
        return {"payment_id": payment_id, "posted": link is not None, "link": link}

    def _on_record(self):
        bill = self._require_selection()
        if bill is None:
            return
        dialog = PayBillDialog(bill, self)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_record_payment(bill["id"], values["amount"], values["posted_on"])

    def _on_post(self):
        bill = self._require_selection()
        if bill is None:
            return
        payment_id = self.selected_payment_id()
        if payment_id is None:
            self._show("Select a payment in the payments table first. Nothing was posted.")
            return
        self.do_post_payment(bill["id"], payment_id)

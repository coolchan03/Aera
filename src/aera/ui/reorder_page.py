"""Low-stock reorder report screen.

Reads saved inventory items and saved vendors; can save one purchase order through
aera.reorder.create_po_for_item. Nothing here posts to the ledger and no order quantity rule
is invented: the shortfall shown is only reorder point minus quantity on hand.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import party_book, reorder
from aera.party_book import RecordError
from aera.reorder import ReorderError
from aera.storage import CompanyStore

COLUMNS = ("SKU", "Name", "On hand", "Reorder at", "Shortfall", "Avg cost", "Stock value")
STATUS = ("Reads saved inventory and purchase records. Shortfall is only the difference between the "
          "reorder point and the quantity on hand; no order quantity rule is applied. "
          "A purchase order is saved as a record and never posts to the ledger.")


def _qty_text(value):
    """Show a quantity without trailing zeros."""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    if number == 0:
        return "0"
    return format(number.normalize(), "f")


class ReorderDialog(QDialog):
    """Inputs for a purchase order for one low-stock item."""

    def __init__(self, row, vendors, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create purchase order")
        form = QFormLayout(self)
        name = row["name"] + (f" ({row['sku']})" if row.get("sku") else "")
        form.addRow("Item", QLabel(name))
        form.addRow("On hand", QLabel(_qty_text(row["on_hand"])))
        form.addRow("Reorder at", QLabel(_qty_text(row["reorder_point"])))
        form.addRow("Shortfall", QLabel(_qty_text(row["shortfall"])))
        self.vendor = QComboBox()
        for vendor in vendors:
            self.vendor.addItem(vendor["name"], vendor["id"])
        if not vendors:
            self.vendor.addItem("(no vendors saved yet)", "")
        self.quantity = QLineEdit(_qty_text(row["shortfall"]))
        self.unit_cost = QLineEdit()
        self.unit_cost.setPlaceholderText("0.00 (typed by you)")
        self.day = QLineEdit(date.today().isoformat())
        self.day.setPlaceholderText("YYYY-MM-DD")
        self.terms = QLineEdit()
        self.terms.setPlaceholderText("optional, e.g. Net 30")
        for label, widget in (("Vendor", self.vendor), ("Quantity", self.quantity),
                              ("Unit cost", self.unit_cost), ("Date", self.day), ("Terms", self.terms)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"vendor_id": self.vendor.currentData() or "", "quantity": self.quantity.text(),
                "unit_cost": self.unit_cost.text(), "date_text": self.day.text().strip(),
                "terms": self.terms.text()}


class ReorderPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.rows = []
        self.heading = QLabel("<h2>Reorder report</h2>")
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
        self.create_button = QPushButton("Create purchase order...")
        self.create_button.clicked.connect(self._on_create_po)
        row = QHBoxLayout()
        row.addWidget(self.create_button)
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

    def _vendors(self):
        try:
            parties = party_book.list_parties(self._store())
        except RecordError:
            return []
        return [p for p in parties if p["kind"] == "vendor"]

    def refresh(self):
        self.table.setRowCount(0)
        self.rows = []
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            rows = reorder.low_stock(self._store())
        except ReorderError as error:
            self.notice.setText(f"Reorder report not available: {error}")
            return
        self.rows = rows
        for item in rows:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (item["sku"], item["name"], _qty_text(item["on_hand"]),
                      _qty_text(item["reorder_point"]), _qty_text(item["shortfall"]),
                      _qty_text(item["average_cost"]), format(item["stock_value"], ".2f"))
            for column, text in enumerate(values):
                cell = QTableWidgetItem(str(text))
                if column == 0:
                    cell.setData(Qt.UserRole, item["item_id"])
                self.table.setItem(index, column, cell)
        self.table.resizeColumnsToContents()
        self.notice.setText("" if rows else "No items are below their reorder point.")

    def _find(self, item_id):
        return next((row for row in self.rows if row["item_id"] == item_id), None)

    def selected_item_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 0)
        return cell.data(Qt.UserRole) if cell is not None else None

    def do_create_po(self, item_id, vendor_id, quantity, unit_cost, date_text, terms=""):
        """Save one purchase order for an item. Returns its number or None on refusal."""
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            po_id = reorder.create_po_for_item(self._store(), item_id, vendor_id, quantity, unit_cost,
                                               date_text, terms)
        except ReorderError as error:
            self.notice.setText(str(error))
            return None
        self.refresh()
        self.notice.setText(f"Purchase order {po_id} saved. Nothing was posted.")
        return po_id

    def _on_create_po(self):
        item_id = self.selected_item_id()
        row = self._find(item_id) if item_id else None
        if row is None:
            self.notice.setText("Select an item in the table first.")
            return
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        dialog = ReorderDialog(row, self._vendors(), self)
        if dialog.exec() == QDialog.Accepted:
            self.do_create_po(item_id, **dialog.values())

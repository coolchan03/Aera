"""Inventory items screen: saved items and stock movements in the company file.

Items and their movements are saved in the company file's "inventory" record group with
weighted average cost (aera.inventory). The demo company stores items in its own demo file
and stays labelled [DEMO]. When an item has its inventory and COGS (or adjustment) accounts
set, stock movements post one journal each through the common posting boundary; without
those accounts the movement is recorded only.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import inventory, party_book
from aera.inventory import InventoryError
from aera.storage import CompanyStore
from aera.ui import entry_service

COLUMNS = ("SKU", "Name", "Type", "On hand", "Avg cost", "Value", "Reorder at", "Status")
STATUS = ("Inventory items are saved inside this company file. Stock value uses weighted average cost. "
          "A stock movement posts one journal when the item has its inventory and COGS (or adjustment) "
          "accounts set; a receive credits the payable account when that is set; otherwise it is recorded "
          "only. No GnuCash engine means no posting.")


def _display_qty(text):
    """Show a quantity or unit cost without trailing zeros."""
    try:
        value = Decimal(str(text))
    except InvalidOperation:
        return str(text)
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def _fill_accounts(combo, accounts, selected="", allow_none=False, none_label="(none)"):
    if allow_none:
        combo.addItem(none_label, "")
    for acct_id, name, _type in accounts:
        combo.addItem(f"{name} ({acct_id})", acct_id)
    if not accounts and not allow_none:
        combo.addItem("(no accounts in this company)", "")
    if selected:
        index = combo.findData(selected)
        if index < 0:
            combo.addItem(f"{selected} (current)", selected)
            index = combo.findData(selected)
        combo.setCurrentIndex(index)


def _today():
    return date.today().isoformat()


class ItemDialog(QDialog):
    """New or edited inventory item: SKU, name, kind, accounts, stock tracking and reorder point."""

    def __init__(self, accounts, item=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit item" if item is not None else "New item")
        form = QFormLayout(self)
        self.sku = QLineEdit()
        self.sku.setPlaceholderText("optional, e.g. WIDGET-01")
        self.name = QLineEdit()
        self.name.setPlaceholderText("required")
        self.kind = QComboBox()
        self.kind.addItem("Product", "product")
        self.kind.addItem("Service", "service")
        self.kind.currentIndexChanged.connect(lambda _index: self._sync_kind())
        self.sale_account = QComboBox()
        self.purchase_account = QComboBox()
        self.track_stock = QCheckBox("Track stock (weighted average cost)")
        self.track_stock.setChecked(True)
        self.reorder_point = QLineEdit("0")
        self.inventory_account = QComboBox()
        self.cogs_account = QComboBox()
        self.adjustment_account = QComboBox()
        self.payable_account = QComboBox()
        if item is None:
            _fill_accounts(self.sale_account, accounts)
            _fill_accounts(self.purchase_account, accounts, allow_none=True)
            for combo in (self.inventory_account, self.cogs_account, self.adjustment_account,
                          self.payable_account):
                _fill_accounts(combo, accounts, allow_none=True, none_label="(not set)")
        else:
            _fill_accounts(self.sale_account, accounts, selected=item.get("sale_account_id", ""))
            _fill_accounts(self.purchase_account, accounts, selected=item.get("purchase_account_id", ""),
                           allow_none=True)
            for combo, key in ((self.inventory_account, "inventory_account_id"),
                               (self.cogs_account, "cogs_account_id"),
                               (self.adjustment_account, "adjustment_account_id"),
                               (self.payable_account, "payable_account_id")):
                _fill_accounts(combo, accounts, selected=item.get(key, ""), allow_none=True,
                               none_label="(not set)")
            self.sku.setText(item.get("sku", ""))
            self.name.setText(item.get("name", ""))
            self.kind.setCurrentIndex(max(self.kind.findData(item.get("kind", "product")), 0))
            self.track_stock.setChecked(bool(item.get("track_stock", False)))
            self.reorder_point.setText(_display_qty(item.get("reorder_point", "0")))
        for label, widget in (("SKU", self.sku), ("Name", self.name), ("Type", self.kind),
                              ("Sale account", self.sale_account), ("Purchase account", self.purchase_account),
                              ("", self.track_stock), ("Reorder point", self.reorder_point),
                              ("Inventory account (posting)", self.inventory_account),
                              ("COGS account (posting)", self.cogs_account),
                              ("Adjustment account (posting)", self.adjustment_account),
                              ("Payable account (posting, receives; not an AP control account)",
                               self.payable_account)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self._sync_kind()

    def _sync_kind(self):
        product = self.kind.currentData() == "product"
        if not product:
            self.track_stock.setChecked(False)
        self.track_stock.setEnabled(product)

    def values(self):
        product = self.kind.currentData() == "product"
        return {"sku": self.sku.text(), "name": self.name.text(), "kind": self.kind.currentData(),
                "sale_account_id": self.sale_account.currentData() or "",
                "purchase_account_id": self.purchase_account.currentData() or "",
                "track_stock": self.track_stock.isChecked() and product,
                "reorder_point": self.reorder_point.text(),
                "inventory_account_id": self.inventory_account.currentData() or "",
                "cogs_account_id": self.cogs_account.currentData() or "",
                "adjustment_account_id": self.adjustment_account.currentData() or "",
                "payable_account_id": self.payable_account.currentData() or ""}


class ReceiveDialog(QDialog):
    """Receive stock: quantity, unit cost, date and an optional reference."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Receive stock")
        form = QFormLayout(self)
        self.quantity = QLineEdit()
        self.unit_cost = QLineEdit()
        self.date = QLineEdit(_today())
        self.reference = QLineEdit()
        for label, widget in (("Quantity", self.quantity), ("Unit cost", self.unit_cost),
                              ("Date (YYYY-MM-DD)", self.date), ("Reference (optional)", self.reference)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"quantity": self.quantity.text(), "unit_cost": self.unit_cost.text(),
                "date": self.date.text().strip(), "reference": self.reference.text()}


class IssueDialog(QDialog):
    """Issue stock out: quantity, date and an optional reference."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Issue stock")
        form = QFormLayout(self)
        self.quantity = QLineEdit()
        self.date = QLineEdit(_today())
        self.reference = QLineEdit()
        for label, widget in (("Quantity", self.quantity), ("Date (YYYY-MM-DD)", self.date),
                              ("Reference (optional)", self.reference)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"quantity": self.quantity.text(), "date": self.date.text().strip(),
                "reference": self.reference.text()}


class AdjustDialog(QDialog):
    """Adjust the quantity on hand to a physical count. A reason is required."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Adjust count")
        form = QFormLayout(self)
        self.counted = QLineEdit()
        self.date = QLineEdit(_today())
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("required, e.g. physical count")
        for label, widget in (("Counted quantity", self.counted), ("Date (YYYY-MM-DD)", self.date),
                              ("Reason", self.reason)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"counted": self.counted.text(), "date": self.date.text().strip(), "reason": self.reason.text()}


class ReceiveBillDialog(QDialog):
    """Create a saved vendor bill for one received stock movement: movement, vendor and terms."""

    def __init__(self, movements, vendors, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create bill from receive")
        form = QFormLayout(self)
        self.movement = QComboBox()
        for row in movements:
            self.movement.addItem(f"#{row['index'] + 1} {row['date']} - {row['quantity']} at "
                                  f"{row['unit_cost']} = {row['value_change']}", row["index"])
        self.vendor = QComboBox()
        for party in vendors:
            self.vendor.addItem(party["name"], party["id"])
        self.terms = QLineEdit()
        self.terms.setPlaceholderText("optional, e.g. Net 30")
        for label, widget in (("Received movement", self.movement), ("Vendor", self.vendor),
                              ("Terms (optional)", self.terms)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"movement_index": self.movement.currentData(), "vendor_id": self.vendor.currentData() or "",
                "terms": self.terms.text()}


class InventoryPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.items = []
        self.heading = QLabel("<h2>Inventory</h2>")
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
        for label, handler in (("New item...", self._on_new), ("Edit item...", self._on_edit),
                               ("Receive stock...", self._on_receive), ("Issue stock...", self._on_issue),
                               ("Adjust count...", self._on_adjust), ("Create bill from receive...", self._on_bill),
                               ("Delete item", self._on_delete)):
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
        self.items = []
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Open or create a company to see its items.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            self.items = inventory.list_items(CompanyStore(ws.path))
        except InventoryError as error:
            self.notice.setText(f"Inventory not available: {error}")
            return
        for item in self.items:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (item["sku"], item["name"], item["kind"], _display_qty(item["on_hand"]),
                      _display_qty(item["average_cost"]), item["stock_value"],
                      _display_qty(item["reorder_point"]), "Reorder" if item["below_reorder"] else "OK")
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, item["item_id"])
                self.table.setItem(index, column, cell)
        self.table.resizeColumnsToContents()
        self.notice.setText("" if self.items else "No inventory items saved yet.")

    def _store(self):
        ws = self.window.workspace
        if ws is None:
            raise InventoryError("No company is open. Nothing was changed.")
        return CompanyStore(ws.path)

    def _selected_item(self):
        row = self.table.currentRow()
        if row < 0:
            raise InventoryError("Select an item first. Nothing was changed.")
        item_id = self.table.item(row, 0).data(Qt.UserRole)
        match = next((i for i in self.items if i["item_id"] == item_id), None)
        if match is None:
            raise InventoryError("Select an item first. Nothing was changed.")
        return match

    def _accounts(self):
        ws = self.window.workspace
        if ws is None:
            raise InventoryError("No company is open. Nothing was saved.")
        return entry_service.accounts(ws)

    # --- actions (dialogs only choose values; the do_* methods do the work) ----
    def do_create(self, fields):
        try:
            item = inventory.create_item(self._store(), fields)
        except (InventoryError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Item not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Item saved in the company file: {item['name']}.")
        return item

    def do_update(self, item_id, fields):
        try:
            item = inventory.update_item(self._store(), item_id, fields)
        except (InventoryError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Item not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Item updated: {item['name']}.")
        return item

    def do_delete(self, item_id):
        try:
            item = inventory.delete_item(self._store(), item_id)
        except (InventoryError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Item not removed: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Item removed: {item['name']}.")
        return item

    def _posting_service(self, item_id):
        """The engine service to post with, or None when the item has no posting accounts set.
        Returns (configured, service, engine_missing)."""
        ws = self.window.workspace
        current = next((i for i in self.items if i["item_id"] == item_id), None)
        if current is None:
            current = next((i for i in inventory.list_items(self._store()) if i["item_id"] == item_id), None)
        configured = bool(current and current.get("inventory_account_id"))
        if not configured:
            return False, None, False
        service = ws.service if ws is not None else None
        return True, service, service is None

    @staticmethod
    def _posting_note(item, configured, engine_missing):
        movement = item["movements"][-1] if item.get("movements") else None
        if movement is not None and movement.get("posted"):
            return f" Posted ({movement['command_id']})."
        if configured and engine_missing:
            return " Not posted: no GnuCash engine is configured (AERA_GNUCASH_PYTHON)."
        return ""

    def do_receive(self, item_id, quantity, unit_cost, date, reference="", memo=""):
        try:
            configured, service, engine_missing = self._posting_service(item_id)
            item = inventory.receive_stock(self._store(), item_id, quantity, unit_cost, date,
                                           reference=reference, memo=memo, service=service)
        except (InventoryError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Stock not received: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Stock received: {_display_qty(item['on_hand'])} on hand, "
                            f"value {item['stock_value']}." +
                            self._posting_note(item, configured, engine_missing))
        return item

    def do_issue(self, item_id, quantity, date, reference="", memo=""):
        try:
            configured, service, engine_missing = self._posting_service(item_id)
            item = inventory.issue_stock(self._store(), item_id, quantity, date, reference=reference, memo=memo,
                                         service=service)
        except (InventoryError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Stock not issued: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Stock issued: {_display_qty(item['on_hand'])} on hand, "
                            f"value {item['stock_value']}." +
                            self._posting_note(item, configured, engine_missing))
        return item

    def do_adjust(self, item_id, counted, date, reason, memo=""):
        try:
            configured, service, engine_missing = self._posting_service(item_id)
            item = inventory.adjust_stock(self._store(), item_id, counted, date, reason, memo=memo,
                                          service=service)
        except (InventoryError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Count not adjusted: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Count adjusted: {_display_qty(item['on_hand'])} on hand, "
                            f"value {item['stock_value']}." +
                            self._posting_note(item, configured, engine_missing))
        return item

    def do_create_bill(self, item_id, movement_index, vendor_id, terms=""):
        """Save one vendor bill for one received movement (record only, nothing posted)."""
        try:
            bill_id = inventory.create_bill_for_receive(self._store(), item_id, movement_index, vendor_id,
                                                        terms=terms)
        except (InventoryError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Bill not created: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Bill {bill_id} saved for the receive. Nothing was posted.")
        return bill_id

    # --- dialogs ----------------------------------------------------------
    def _on_bill(self):
        try:
            item = self._selected_item()
        except InventoryError as error:
            self.notice.setText(str(error))
            return
        try:
            rows = inventory.billable_receives(item)
        except (InventoryError, ValueError) as error:
            self.notice.setText(str(error))
            return
        if not rows:
            self.notice.setText("This item has no unlinked receive movements to bill.")
            return
        vendors = [p for p in party_book.list_parties(self._store()) if p["kind"] == "vendor"]
        if not vendors:
            self.notice.setText("Save a vendor in Customers and vendors first.")
            return
        dialog = ReceiveBillDialog(rows, vendors, self)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_create_bill(item["item_id"], values["movement_index"], values["vendor_id"], values["terms"])

    def _on_new(self):
        try:
            dialog = ItemDialog(self._accounts(), None, self)
        except InventoryError as error:
            self.notice.setText(str(error))
            return
        if dialog.exec() == QDialog.Accepted:
            self.do_create(dialog.values())

    def _on_edit(self):
        try:
            item = self._selected_item()
            dialog = ItemDialog(self._accounts(), item, self)
        except InventoryError as error:
            self.notice.setText(str(error))
            return
        if dialog.exec() == QDialog.Accepted:
            self.do_update(item["item_id"], dialog.values())

    def _on_receive(self):
        try:
            item = self._selected_item()
        except InventoryError as error:
            self.notice.setText(str(error))
            return
        dialog = ReceiveDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self.do_receive(item["item_id"], **dialog.values())

    def _on_issue(self):
        try:
            item = self._selected_item()
        except InventoryError as error:
            self.notice.setText(str(error))
            return
        dialog = IssueDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self.do_issue(item["item_id"], **dialog.values())

    def _on_adjust(self):
        try:
            item = self._selected_item()
        except InventoryError as error:
            self.notice.setText(str(error))
            return
        dialog = AdjustDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self.do_adjust(item["item_id"], **dialog.values())

    def _on_delete(self):
        try:
            item = self._selected_item()
        except InventoryError as error:
            self.notice.setText(str(error))
            return
        self.do_delete(item["item_id"])

"""Inventory screen: items and stock movements saved in the company file, costed three ways.

The calculation is aera.inventory. Nothing is posted to the ledger."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import inventory
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import services

ITEM_FIELDS = ("item_id", "name", "unit")
MOVE_FIELDS = ("movement_id", "item_id", "on", "kind", "quantity", "unit_cost", "note")
RESULT_HEADERS = ("Method", "Cost of goods sold", "Ending inventory")


def editable_table(headers, name):
    table = QTableWidget(0, len(headers))
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(list(headers))
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    return table


def add_row(table, values):
    row = table.rowCount()
    table.insertRow(row)
    for column, value in enumerate(values):
        table.setItem(row, column, QTableWidgetItem("" if value is None else str(value)))


def table_rows(table, fields):
    out = []
    for row in range(table.rowCount()):
        values = [table.item(row, c).text().strip() if table.item(row, c) else "" for c in range(len(fields))]
        if any(values):
            out.append(dict(zip(fields, values)))
    return out


class InventoryPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.items = editable_table(("Item ID", "Name", "Unit"), "Inventory items")
        self.movements = editable_table(
            ("Movement ID", "Item ID", "Date", "Kind", "Quantity", "Unit cost", "Note"), "Stock movements")
        self.results = editable_table(RESULT_HEADERS, "Costing results")
        self.results.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        hint = QLabel("Kind is purchase, sale, adjustment_in or adjustment_out. Purchases need a unit cost. "
                      "Figures are for review; nothing is posted to the ledger.")
        hint.setWordWrap(True)
        buttons = QHBoxLayout()
        for text, action in (("Add item", lambda: add_row(self.items, ("", "", "each"))),
                             ("Add movement", lambda: self.add_movement([""] * len(MOVE_FIELDS))),
                             ("Save", self.save), ("Calculate", self.calculate)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, a=action: a())
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        for part in (QLabel("<h2>Inventory</h2>"), hint, self.items, self.movements):
            layout.addWidget(part)
        layout.addLayout(buttons)
        layout.addWidget(self.results)
        layout.addWidget(self.notice)
        self.refresh()

    def refresh(self):
        for table in (self.items, self.movements, self.results):
            table.setRowCount(0)
        self.notice.setText("")
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open.")
            return
        saved = load_state(CompanyStore(workspace.path)).get("inventory") or {}
        for record in saved.get("items", []):
            add_row(self.items, [record.get(f) for f in ITEM_FIELDS])
        for record in saved.get("movements", []):
            add_row(self.movements, [record.get(f) for f in MOVE_FIELDS])

    def add_movement(self, values):
        add_row(self.movements, values)

    def _records(self):
        """Checked item and movement objects from the tables. Raises ValueError naming the bad row."""
        items = [inventory.item_from_dict(r) for r in table_rows(self.items, ITEM_FIELDS)]
        movements = [inventory.movement_from_dict(dict(r, unit_cost=r["unit_cost"] or None))
                     for r in table_rows(self.movements, MOVE_FIELDS)]
        return items, movements

    def save(self):
        workspace = self.window.workspace
        if workspace is None:
            return
        try:
            services.require(workspace, "records")
            items, movements = self._records()
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not saved: {error}")
            return
        data = {"items": [i.as_dict() for i in items], "movements": [m.as_dict() for m in movements]}
        update_group(CompanyStore(workspace.path), "inventory", dict, lambda _current: (data, data))
        self.notice.setText("Saved in the company file.")

    def calculate(self):
        self.results.setRowCount(0)
        try:
            items, movements = self._records()
            flows = [inventory.cost_flow(items, movements, method) for method in inventory.METHODS]
        except inventory.InventoryIncomplete as error:
            self.notice.setText(f"{error} " + " ".join(i["message"] for i in error.issues[:3]))
            return
        except ValueError as error:
            self.notice.setText(str(error))
            return
        for flow in flows:
            totals = flow.as_dict()["totals"]
            add_row(self.results, (flow.method, totals["cost_of_goods_sold"]["value"], totals["ending"]["value"]))
            for column in (1, 2):
                self.results.item(self.results.rowCount() - 1, column).setTextAlignment(
                    Qt.AlignRight | Qt.AlignVCenter)
        self.notice.setText("")

"""Inventory screen: items, stock movements, costing estimates and real ledger posting.

Costing results in the first table are a nonposting estimate (aera.inventory). Each saved movement
can be posted once to the general ledger through aera.inventory_posting; posted figures and the
ledger reconciliation are shown separately so estimate and books are never mixed.
"""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QGridLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import inventory, inventory_posting
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import inventory_service, services
from aera.ui.inventory_service import ITEM_FIELDS, MOVE_FIELDS, POSTING_HEADERS, RESULT_HEADERS
from aera.inventory_posting import ROLE_LABELS, ROLE_ORDER, ROLE_TYPES

MOVE_HEADERS = MOVE_FIELDS + ("Ledger",)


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
    for column in range(table.columnCount()):
        value = values[column] if column < len(values) else ""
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
        self.movements = editable_table(MOVE_HEADERS, "Stock movements")
        self.movements.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.movements.setSelectionMode(QAbstractItemView.SingleSelection)
        self.results = editable_table(RESULT_HEADERS, "Costing results")
        self.results.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.posted = editable_table(POSTING_HEADERS, "Posted inventory ledger")
        self.posted.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.warning = QLabel("Nonposting estimate: the Costing results table is for review only and is not "
                              "reflected in financial statements or the general ledger. Only movements posted "
                              "below reach the ledger.")
        self.warning.setObjectName("warning")
        self.warning.setWordWrap(True)
        self.warning.setAccessibleName("Nonposting estimate warning")
        hint = QLabel("Kind is purchase, sale, adjustment_in or adjustment_out. Purchases need a unit cost; "
                      "sales take their cost from the method. To post, select a saved movement, choose the "
                      "posting accounts and (for a sale) enter a unit price. Posted movements are locked. "
                      "A posted movement can be voided with a reversing entry while no later movement of "
                      "the same item is posted. Item-linked invoice and bill lines also move stock; post "
                      "them from the document.")
        hint.setWordWrap(True)
        buttons = QHBoxLayout()
        for text, action in (("Add item", lambda: add_row(self.items, ("", "", "each"))),
                             ("Add movement", lambda: self.add_movement([""] * len(MOVE_FIELDS))),
                             ("Save", self.save), ("Calculate", self.calculate),
                             ("Post selected movement", self.post_selected),
                             ("Void selected movement", self.void_selected)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, a=action: a())
            buttons.addWidget(button)
        buttons.addStretch(1)

        accounts_box = QGroupBox("Posting accounts")
        accounts_grid = QGridLayout(accounts_box)
        self.account_combos = {}
        for index, role in enumerate(ROLE_ORDER):
            label = QLabel(ROLE_LABELS[role])
            combo = QComboBox()
            combo.setAccessibleName(ROLE_LABELS[role] + " account")
            combo.addItem("Choose account", "")
            self.account_combos[role] = combo
            accounts_grid.addWidget(label, index // 2, (index % 2) * 2)
            accounts_grid.addWidget(combo, index // 2, (index % 2) * 2 + 1)
        save_accounts = QPushButton("Save accounts")
        save_accounts.clicked.connect(lambda _c=False: self.save_accounts())
        accounts_grid.addWidget(save_accounts, (len(ROLE_ORDER) + 1) // 2, 0, 1, 2)

        method_row = QHBoxLayout()
        method_row.addWidget(QLabel("Costing method:"))
        self.method = QComboBox()
        self.method.setAccessibleName("Inventory costing method")
        for value, label in (("fifo", "FIFO"), ("lifo", "LIFO"), ("weighted_average", "Weighted average")):
            self.method.addItem(label, value)
        method_row.addWidget(self.method)
        save_method = QPushButton("Save method")
        save_method.clicked.connect(lambda _c=False: self.save_method())
        method_row.addWidget(save_method)
        method_row.addStretch(1)

        post_row = QHBoxLayout()
        self.unit_price = QLineEdit()
        self.unit_price.setPlaceholderText("Sale price per unit")
        self.unit_price.setAccessibleName("Sale price per unit")
        self.unit_price.setMaximumWidth(180)
        post_row.addWidget(QLabel("Sale price:"))
        post_row.addWidget(self.unit_price)
        post_row.addWidget(QLabel("Settlement:"))
        self.settlement = QComboBox()
        self.settlement.setAccessibleName("Settlement account for the selected movement")
        for value, label in (("", "Default for movement"), ("credit", "On credit (AP/AR)"),
                             ("bank", "Bank account"), ("adjustment", "Inventory adjustment"),
                             ("payable", "Accounts payable (vendor return)")):
            self.settlement.addItem(label, value)
        post_row.addWidget(self.settlement)
        post_row.addStretch(1)

        void_row = QHBoxLayout()
        self.void_date = QLineEdit(date.today().isoformat())
        self.void_date.setPlaceholderText("YYYY-MM-DD")
        self.void_date.setAccessibleName("Void date")
        self.void_date.setMaximumWidth(120)
        self.void_reason = QLineEdit()
        self.void_reason.setPlaceholderText("Reason for voiding the selected movement")
        self.void_reason.setAccessibleName("Void reason")
        void_row.addWidget(QLabel("Void date:"))
        void_row.addWidget(self.void_date)
        void_row.addWidget(QLabel("Reason:"))
        void_row.addWidget(self.void_reason, 1)

        self.posting_hint = QLabel()
        self.posting_hint.setWordWrap(True)
        self.reconciliation = QLabel("No inventory postings yet. Costing results are estimates only.")
        self.reconciliation.setWordWrap(True)
        self.reconciliation.setAccessibleName("Inventory reconciliation")

        for table, height in ((self.items, 90), (self.movements, 150), (self.results, 120), (self.posted, 120)):
            table.setMinimumHeight(height)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        layout.addWidget(QLabel("<h2>Inventory</h2>"))
        layout.addWidget(self.warning)
        layout.addWidget(hint)
        layout.addWidget(QLabel("Items and stock movements"))
        layout.addWidget(self.items)
        layout.addWidget(self.movements)
        layout.addLayout(buttons)
        layout.addWidget(QLabel("Nonposting costing estimate"))
        layout.addWidget(self.results)
        layout.addWidget(accounts_box)
        layout.addLayout(method_row)
        layout.addLayout(post_row)
        layout.addLayout(void_row)
        layout.addWidget(self.posting_hint)
        layout.addWidget(self.reconciliation)
        layout.addWidget(QLabel("Posted inventory ledger"))
        layout.addWidget(self.posted)
        layout.addWidget(self.notice)
        self.refresh()

    # ----- loading -----------------------------------------------------------
    def refresh(self):
        for table in (self.items, self.movements, self.results, self.posted):
            table.setRowCount(0)
        self.notice.setText("")
        self.posting_hint.setText("")
        self.reconciliation.setText("No inventory postings yet. Costing results are estimates only.")
        workspace = self.window.workspace
        if workspace is None:
            for combo in self.account_combos.values():
                combo.clear()
                combo.addItem("Choose account", "")
            self.notice.setText("No company is open.")
            return
        store = CompanyStore(workspace.path)
        saved = load_state(store).get("inventory") or {}
        saved = saved if isinstance(saved, dict) else {}
        for record in saved.get("items", []):
            add_row(self.items, [record.get(f) for f in ITEM_FIELDS])
        links = inventory_posting.read_links(store)
        for record in saved.get("movements", []):
            add_row(self.movements, [record.get(f) for f in MOVE_FIELDS] +
                    [inventory_posting.ledger_label(links.get(record.get("movement_id")))])
        method = saved.get("method") if saved.get("method") in inventory.METHODS else inventory_posting.DEFAULT_METHOD
        index = self.method.findData(method)
        if index >= 0:
            self.method.setCurrentIndex(index)
        self._populate_accounts(workspace, saved.get("accounts") if isinstance(saved.get("accounts"), dict) else {})
        self._refresh_posted_view()

    def _populate_accounts(self, workspace, saved):
        choices = []
        suggested = dict(saved)
        try:
            choices = inventory_service.account_choices(workspace)
            suggested = inventory_service.account_suggestions(workspace)
        except (ValueError, PermissionError) as error:
            self.posting_hint.setText(f"Posting accounts are not available: {error}")
        if workspace.service is None:
            self.posting_hint.setText("Posting needs the GnuCash engine, which is not configured. "
                                      "Costing estimates still work.")
        for role, combo in self.account_combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("Choose account", "")
            for account in choices:
                if account["type"] in ROLE_TYPES[role]:
                    text = f"{account['code']} {account['name']}".strip() or account["name"]
                    combo.addItem(text, account["account_id"])
            target = saved.get(role) or suggested.get(role, "")
            index = combo.findData(target) if target else -1
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)

    def _refresh_posted_view(self):
        self.posted.setRowCount(0)
        workspace = self.window.workspace
        if workspace is None:
            self.reconciliation.setText("No inventory postings yet. Costing results are estimates only.")
            return
        store = CompanyStore(workspace.path)
        links = inventory_posting.read_links(store)
        for row in range(self.movements.rowCount()):
            cell = self.movements.item(row, 0)
            movement_id = cell.text().strip() if cell else ""
            status = inventory_posting.ledger_label(links.get(movement_id))
            ledger_cell = self.movements.item(row, len(MOVE_FIELDS))
            if ledger_cell is None:
                ledger_cell = QTableWidgetItem()
                self.movements.setItem(row, len(MOVE_FIELDS), ledger_cell)
            ledger_cell.setText(status)
        for row in inventory_service.posting_rows(workspace):
            add_row(self.posted, [row["movement_id"], row["item_id"], row["kind"], row["status"],
                                  row["native_transaction_id"], row["inventory_change"], row["cogs"],
                                  row["revenue"], row.get("voided_on", ""),
                                  row.get("void_native_transaction_id", "")])
            for column in (5, 6, 7):
                self.posted.item(self.posted.rowCount() - 1, column).setTextAlignment(
                    Qt.AlignRight | Qt.AlignVCenter)
        try:
            result = inventory_service.reconcile(workspace)
        except ValueError as error:
            self.reconciliation.setText(f"Reconciliation: {error}")
            return
        if not result["posted_movements"]:
            self.reconciliation.setText("No inventory postings yet. Costing results are estimates only.")
            return
        verdict = "Ties out" if result["reconciled"] else "Does not tie out"
        self.reconciliation.setText(
            f"{verdict}: inventory asset ledger {result['inventory_ledger']} vs costed posted movements "
            f"{result['inventory_expected']} (difference {result['inventory_difference']}); COGS ledger "
            f"{result['cogs_ledger']} vs costed posted sales {result['cogs_expected']} "
            f"(difference {result['cogs_difference']}).")

    # ----- editing and estimating -------------------------------------------
    def add_movement(self, values):
        add_row(self.movements, values)

    def _records(self):
        """Checked item and movement objects from the tables. Raises ValueError naming the bad row."""
        return inventory_service.records(table_rows(self.items, ITEM_FIELDS),
                                         table_rows(self.movements, MOVE_FIELDS))

    def save(self):
        workspace = self.window.workspace
        if workspace is None:
            return False
        try:
            services.require(workspace, "records")
            inventory_service.save_records(workspace, *self._records())
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not saved: {error}")
            return False
        self._refresh_posted_view()
        self.notice.setText("Saved in the company file.")
        return True

    def calculate(self):
        self.results.setRowCount(0)
        try:
            rows = inventory_service.cost(*self._records())
        except ValueError as error:
            self.notice.setText(str(error))
            return
        for row in rows:
            add_row(self.results, row)
            for column in (1, 2):
                self.results.item(self.results.rowCount() - 1, column).setTextAlignment(
                    Qt.AlignRight | Qt.AlignVCenter)
        self.notice.setText("Nonposting estimate: these figures are not in the general ledger." if rows
                            else "Nothing to calculate yet.")

    # ----- accounts, method and posting --------------------------------------
    def save_accounts(self, show_notice=True):
        workspace = self.window.workspace
        if workspace is None:
            if show_notice:
                self.notice.setText("No company is open.")
            return False
        mapping = {role: combo.currentData() or "" for role, combo in self.account_combos.items()}
        try:
            services.require(workspace, "records")
            inventory_service.save_accounts(workspace, mapping)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not saved: {error}")
            return False
        if show_notice:
            self.notice.setText("Posting accounts saved.")
        return True

    def save_method(self, show_notice=True):
        workspace = self.window.workspace
        if workspace is None:
            if show_notice:
                self.notice.setText("No company is open.")
            return False
        try:
            services.require(workspace, "records")
            inventory_service.save_method(workspace, self.method.currentData())
        except (ValueError, PermissionError) as error:
            try:
                index = self.method.findData(inventory_service.saved_method(workspace))
                if index >= 0:
                    self.method.setCurrentIndex(index)
            except ValueError:
                pass
            self.notice.setText(f"Not saved: {error}")
            return False
        if show_notice:
            self.notice.setText("Costing method saved.")
        return True

    def post_selected(self):
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open.")
            return
        row = self.movements.currentRow()
        if row < 0:
            self.notice.setText("Select a saved movement to post. Nothing was posted.")
            return
        cell = self.movements.item(row, 0)
        movement_id = cell.text().strip() if cell else ""
        if not movement_id:
            self.notice.setText("Select a saved movement to post. Nothing was posted.")
            return
        if not self.save():
            return
        if not self.save_accounts(show_notice=False):
            return
        if not self.save_method(show_notice=False):
            return
        kind_cell = self.movements.item(row, 3)
        kind = kind_cell.text().strip() if kind_cell else ""
        price_text = self.unit_price.text().strip()
        unit_price = price_text if kind == "sale" and price_text else None
        settlement = self.settlement.currentData() or None
        try:
            services.require(workspace, "post")
            link = inventory_service.post_movement(workspace, movement_id, unit_price=unit_price,
                                                   settlement=settlement)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not posted: {error}")
            return
        self._refresh_posted_view()
        self.notice.setText(f"Posted {movement_id} to the ledger: {link['native_transaction_id']}.")

    def void_selected(self):
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open.")
            return
        row = self.movements.currentRow()
        movement_id = ""
        if row >= 0:
            cell = self.movements.item(row, 0)
            movement_id = cell.text().strip() if cell else ""
        if not movement_id:
            self.notice.setText("Select a saved movement to void. Nothing was posted.")
            return
        try:
            services.require(workspace, "post")
            link = inventory_service.void_movement(
                workspace, movement_id, void_on=self.void_date.text().strip() or date.today().isoformat(),
                reason=self.void_reason.text().strip())
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not voided: {error}")
            return
        self._refresh_posted_view()
        self.notice.setText(f"Voided {movement_id} with reversing entry "
                            f"{link['void_native_transaction_id']}.")

"""Functional expenses screen: allocation worksheet saved inside the company file.

Pools are saved in the records group "functional_expenses". Percentages are typed by the user
for each pool (no defaults), and the three functions must add up to 100. Amounts come from
aera.functional_expenses with exact cents and largest-remainder rounding. Nothing posts to the
ledger and no tax form is produced.
"""
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import functional_expenses
from aera.functional_expenses import FunctionalError
from aera.storage import CompanyStore
from aera import report_footnotes

COLUMNS = ("Name", "Period", "Amount", "Program %", "Management %", "Fundraising %", "Program",
           "Management", "Fundraising")
STATUS = ("Functional expense pools are saved inside this company file. Percentages are typed by the "
          "user for each pool; amounts use exact cents. Nothing posts to the ledger and no tax form "
          "is produced.")


def _fmt_percent(value):
    text = format(Decimal(str(value)), "f")
    return text


class PoolDialog(QDialog):
    """Inputs for one saved functional expense pool. No percentage is filled in for the user."""

    def __init__(self, record=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit pool" if record is not None else "Add pool")
        form = QFormLayout(self)
        self.name = QLineEdit()
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("0.00")
        self.period = QLineEdit()
        self.period.setPlaceholderText("optional, e.g. 2026 or 2026-Q1")
        self.program = QLineEdit()
        self.management = QLineEdit()
        self.fundraising = QLineEdit()
        for widget in (self.program, self.management, self.fundraising):
            widget.setPlaceholderText("type a percent; all three must add up to 100")
        self.note = QLineEdit()
        self.check = QLabel()
        self.check.setWordWrap(True)
        for label, widget in (("Name", self.name), ("Amount", self.amount), ("Period", self.period),
                              ("Program %", self.program), ("Management %", self.management),
                              ("Fundraising %", self.fundraising), ("Note", self.note), ("", self.check)):
            form.addRow(label, widget)
        for widget in (self.program, self.management, self.fundraising):
            widget.textChanged.connect(self._check_total)
        if record is not None:
            self.name.setText(record["name"])
            self.amount.setText(format(record["amount"], "f"))
            self.period.setText(record["period"])
            self.program.setText(format(record["allocations"]["program"], "f").rstrip("0").rstrip("."))
            self.management.setText(format(record["allocations"]["management"], "f").rstrip("0").rstrip("."))
            self.fundraising.setText(format(record["allocations"]["fundraising"], "f").rstrip("0").rstrip("."))
            self.note.setText(record["note"])
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self._check_total()

    def _check_total(self):
        values = []
        for widget in (self.program, self.management, self.fundraising):
            text = widget.text().strip()
            if not text:
                self.check.setText("Type all three percentages.")
                return
            try:
                values.append(Decimal(text))
            except InvalidOperation:
                self.check.setText("Percentages must be numbers.")
                return
        total = sum(values, Decimal("0"))
        if total == Decimal("100"):
            self.check.setText("Percentages add up to 100.")
        else:
            self.check.setText(f"Percentages add up to {format(total.normalize(), 'f')}, not 100.")

    def values(self):
        return {"name": self.name.text(), "amount": self.amount.text(), "period": self.period.text(),
                "note": self.note.text(),
                "allocations": {"program": self.program.text(), "management": self.management.text(),
                                "fundraising": self.fundraising.text()}}


class FunctionalPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Functional expenses</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.totals = QLabel()
        self.totals.setWordWrap(True)
        self.period_filter = QLineEdit()
        self.period_filter.setPlaceholderText("period filter (blank shows all)")
        self.summary_button = QPushButton("Show summary")
        self.summary_button.clicked.connect(self._on_summary)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        row = QHBoxLayout()
        for label, handler in (("Add pool...", self._on_add), ("Edit pool...", self._on_edit),
                               ("Remove pool", self._on_remove), ("Export CSV...", self._on_export)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            row.addWidget(button)
        row.addSpacing(12)
        row.addWidget(QLabel("Period"))
        row.addWidget(self.period_filter)
        row.addWidget(self.summary_button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addWidget(self.totals)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self._pools = []
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _find(self, pool_id):
        return next((pool for pool in self._pools if pool["pool_id"] == pool_id), None)

    def selected_pool_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def refresh(self):
        self.table.setRowCount(0)
        self._pools = []
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.totals.setText("")
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        period = self.period_filter.text().strip()
        try:
            data = functional_expenses.summary(self._store(), period)
            pools = functional_expenses.list_pools(self._store())
        except FunctionalError as error:
            self.totals.setText("")
            self.notice.setText(str(error))
            return
        self._pools = [pool for pool in pools if not period or pool["period"] == period]
        for row_data in data["rows"]:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (row_data["name"], row_data["period"], format(row_data["amount"], ".2f"),
                      _fmt_percent(row_data["allocations"]["program"]),
                      _fmt_percent(row_data["allocations"]["management"]),
                      _fmt_percent(row_data["allocations"]["fundraising"]),
                      format(row_data["amounts"]["program"], ".2f"),
                      format(row_data["amounts"]["management"], ".2f"),
                      format(row_data["amounts"]["fundraising"], ".2f"))
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.UserRole, row_data["pool_id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        totals = data["totals"]
        shares = data["percent_of_total"]
        scope = f"period {data['period']}" if data["period"] else "all periods"
        self.totals.setText(
            f"Totals ({scope}): amount {totals['amount']:.2f}; program {totals['program']:.2f} "
            f"({shares['program']:.2f}%); management {totals['management']:.2f} "
            f"({shares['management']:.2f}%); fundraising {totals['fundraising']:.2f} "
            f"({shares['fundraising']:.2f}%).")
        if not data["rows"]:
            self.notice.setText("No pools saved yet." if not period else "No pools match this period.")

    def do_add(self, fields):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            pool = functional_expenses.add_pool(self._store(), fields)
        except FunctionalError as error:
            self.notice.setText(str(error))
            return None
        self.refresh()
        self.notice.setText(f"Pool {pool['name']!r} saved. Nothing was posted.")
        return pool

    def do_update(self, pool_id, fields):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            pool = functional_expenses.update_pool(self._store(), pool_id, fields)
        except FunctionalError as error:
            self.notice.setText(str(error))
            return None
        self.refresh()
        self.notice.setText(f"Pool {pool['name']!r} updated. Nothing was posted.")
        return pool

    def do_remove(self, pool_id):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was removed.")
            return False
        try:
            functional_expenses.remove_pool(self._store(), pool_id)
        except FunctionalError as error:
            self.notice.setText(str(error))
            return False
        self.refresh()
        self.notice.setText("Pool removed. Nothing was posted.")
        return True

    def do_summary(self, period=""):
        if self.workspace is None:
            self.notice.setText("No company is open.")
            return None
        self.period_filter.setText(period or "")
        self.refresh()
        period = self.period_filter.text().strip()
        try:
            data = functional_expenses.summary(self._store(), period)
        except FunctionalError as error:
            self.notice.setText(str(error))
            return None
        self.notice.setText(f"{len(data['rows'])} pool(s) summarized, total amount "
                            f"{data['totals']['amount']:.2f}.")
        return data

    def do_export(self, path):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was exported.")
            return False
        path = str(path or "").strip()
        if not path:
            self.notice.setText("Choose a file to export to. Nothing was exported.")
            return False
        try:
            data = functional_expenses.summary(self._store(), self.period_filter.text().strip())
            text = report_footnotes.append_csv_footnotes(
                functional_expenses.summary_csv(data), report_footnotes.notes_for_store(self._store()))
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
        except (FunctionalError, OSError) as error:
            self.notice.setText(f"Not exported: {error}")
            return False
        self.notice.setText(f"Exported {len(data['rows'])} pool(s) to {path}.")
        return True

    # --- dialog handlers -------------------------------------------------
    def _on_add(self):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        dialog = PoolDialog(None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add(dialog.values())

    def _on_edit(self):
        pool_id = self.selected_pool_id()
        pool = self._find(pool_id) if pool_id else None
        if pool is None:
            self.notice.setText("Select a pool in the table first.")
            return
        dialog = PoolDialog(pool, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_update(pool_id, dialog.values())

    def _on_remove(self):
        pool_id = self.selected_pool_id()
        if pool_id is None:
            self.notice.setText("Select a pool in the table first.")
            return
        self.do_remove(pool_id)

    def _on_summary(self):
        self.do_summary(self.period_filter.text())

    def _on_export(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Export functional expenses", "",
                                                    "CSV files (*.csv)")
        if path:
            self.do_export(path)

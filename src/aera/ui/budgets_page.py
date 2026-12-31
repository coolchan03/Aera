"""Budgets screen: saved budget versions, budget lines to edit, and budget-versus-actual variance.

Saving, versioning and variance come from aera.ui.services (aera.budgets over the company file's
records). Actuals are the sums of saved postings per account and month, in ledger sign. This widget
only lays out the controls, the tables and the notice.
"""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.budgets import BudgetError
from aera.ui import services

VARIANCE_COLUMNS = ("Account", "Period", "Budget", "Actual", "Variance (actual - budget)", "Percent",
                    "Budget version")
LINE_COLUMNS = ("Account", "Period (YYYY-MM)", "Amount")
SIGN_NOTE = ("Type income and expense budgets as positive amounts. Variance is actual minus budget: above zero "
             "means more income, or more spending, than budgeted. Other accounts are debit positive.")
NO_BUDGETS = "No budgets saved yet. Enter lines below, name the budget and save to create version 1."
NO_POSTINGS = "No saved postings yet, so actuals are zero for every line. Budget lines are still shown."


def _table(headers, editable=False):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    if not editable:
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return table


def _text(table, row, column):
    item = table.item(row, column)
    return item.text() if item is not None else ""


class BudgetsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Budgets</h2>")
        self.status = QLabel()
        self.status.setWordWrap(True)

        self.budget_choice = QComboBox()
        self.budget_choice.currentIndexChanged.connect(self._budget_changed)
        self.version_choice = QComboBox()
        self.version_choice.currentIndexChanged.connect(lambda _i: self.refresh_variance())
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Budget name")
        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("Reason for a revision (required when revising)")

        picker = QHBoxLayout()
        for label, widget in (("Budget", self.budget_choice), ("Version", self.version_choice)):
            picker.addWidget(QLabel(label))
            picker.addWidget(widget)
        picker.addStretch(1)

        self.variance = _table(VARIANCE_COLUMNS)
        self.lines = _table(LINE_COLUMNS, editable=True)
        self.add_line = QPushButton("Add line")
        self.add_line.clicked.connect(lambda: self._add_line_row("", "", ""))
        self.remove_line = QPushButton("Remove selected line")
        self.remove_line.clicked.connect(self._remove_selected_line)
        self.save_button = QPushButton("Save as new version")
        self.save_button.clicked.connect(self.save)
        self.load_button = QPushButton("Load version into editor")
        self.load_button.clicked.connect(lambda _checked=False: self.load_selected_version())

        self.fill_button = QPushButton("Fill from a year's actuals...")
        self.fill_button.clicked.connect(self._on_fill)

        editor_actions = QHBoxLayout()
        for button in (self.add_line, self.remove_line, self.load_button, self.fill_button):
            editor_actions.addWidget(button)
        editor_actions.addStretch(1)

        save_row = QHBoxLayout()
        save_row.addWidget(QLabel("Name"))
        save_row.addWidget(self.name_edit)
        save_row.addWidget(self.reason_edit)
        save_row.addWidget(self.save_button)

        self.notice = QLabel()
        self.notice.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(picker)
        layout.addWidget(QLabel("Budget versus actual"))
        layout.addWidget(self.variance)
        layout.addWidget(QLabel("Editor: lines of the budget to save"))
        layout.addLayout(editor_actions)
        layout.addWidget(self.lines)
        layout.addLayout(save_row)
        layout.addWidget(self.notice)
        self.refresh()

    # --- reading ---------------------------------------------------------
    def _demo_prefix(self):
        ws = self.window.workspace
        return "[DEMO] " if ws is not None and ws.demo else ""

    def refresh(self):
        ws = self.window.workspace
        self.notice.setText("")
        if ws is None:
            self.status.setText("No company is open. Use File > New company, Open company or Load demo company.")
            self._clear()
            return
        book = services.budget_book(ws)
        names = sorted({v.name for v in book.versions})
        current = self.budget_choice.currentText()
        self.budget_choice.blockSignals(True)
        self.budget_choice.clear()
        self.budget_choice.addItems(names)
        if current in names:
            self.budget_choice.setCurrentText(current)
        self.budget_choice.blockSignals(False)
        if not names:
            self.status.setText(self._demo_prefix() + NO_BUDGETS)
            self.version_choice.clear()
            self.variance.setRowCount(0)
            return
        self._budget_changed()

    def _clear(self):
        self.budget_choice.clear()
        self.version_choice.clear()
        self.variance.setRowCount(0)
        self.lines.setRowCount(0)

    def _budget_changed(self):
        name = self.budget_choice.currentText()
        ws = self.window.workspace
        if not name or ws is None:
            return
        history = services.budget_book(ws).history(name)
        self.version_choice.blockSignals(True)
        self.version_choice.clear()
        for v in history:
            self.version_choice.addItem(f"v{v.version} by {v.created_by}", v.version)
        self.version_choice.setCurrentIndex(len(history) - 1)
        self.version_choice.blockSignals(False)
        self.refresh_variance()

    def refresh_variance(self):
        ws = self.window.workspace
        name = self.budget_choice.currentText()
        if ws is None or not name or self.version_choice.count() == 0:
            self.variance.setRowCount(0)
            return
        version = self.version_choice.currentData()
        try:
            budget, rows = services.budget_variance(ws, name, version)
        except BudgetError as error:
            self.variance.setRowCount(0)
            self.notice.setText(str(error))
            return
        has_postings = bool(services.period_actuals(ws))
        self.status.setText(self._demo_prefix() + f"Budget {name}, version {budget.version}. "
                            + ("" if has_postings else NO_POSTINGS) + " " + SIGN_NOTE)
        self.variance.setRowCount(0)
        for row in rows:
            index = self.variance.rowCount()
            self.variance.insertRow(index)
            pct = "" if row.percent is None else f"{row.percent}%"
            values = (row.account, row.period, row.budget, row.actual, row.variance, pct, row.budget_version)
            for column, value in enumerate(values):
                self.variance.setItem(index, column, QTableWidgetItem(str(value)))
        self.variance.resizeColumnsToContents()
        self.load_selected_version(show_notice=False)

    # --- editing ---------------------------------------------------------
    def _add_line_row(self, account, period, amount):
        index = self.lines.rowCount()
        self.lines.insertRow(index)
        for column, value in enumerate((account, period, amount)):
            self.lines.setItem(index, column, QTableWidgetItem(value))

    def _remove_selected_line(self):
        rows = {i.row() for i in self.lines.selectedIndexes()}
        for row in sorted(rows, reverse=True):
            self.lines.removeRow(row)

    def load_selected_version(self, show_notice=True):
        """Copy the selected version's lines into the editor. Saving still creates a new version."""
        ws = self.window.workspace
        name = self.budget_choice.currentText()
        if ws is None or not name or self.version_choice.count() == 0:
            return
        version = self.version_choice.currentData()
        budget = services.budget_book(ws).get(name, version)
        self.name_edit.setText(name)
        self.lines.setRowCount(0)
        labels = services.budget_account_labels(ws)
        for account, period, amount in sorted((labels.get(a, a), p, v) for (a, p), v in budget.lines.items()):
            self._add_line_row(account, period, str(amount))
        if show_notice:
            self.notice.setText(f"Loaded version {version} into the editor. Saving creates a new version.")

    def _on_fill(self):
        year, ok = QInputDialog.getText(self, "Fill from actuals", "Year to copy (the budget is for the next one):",
                                        text=str(date.today().year - 1))
        if not ok:
            return
        percent, ok = QInputDialog.getText(self, "Fill from actuals", "Change in percent (0 to copy as is):",
                                           text="0")
        if ok:
            self.fill_from_actuals(year, percent)

    def fill_from_actuals(self, year, percent="0"):
        """Replace the editor lines with a draft from that year's actuals. Nothing is saved."""
        try:
            rows = services.budget_rows_from_actuals(self.window.workspace, year, percent)
        except BudgetError as error:
            self.notice.setText(str(error))
            return
        self.lines.setRowCount(0)
        for row in rows:
            self._add_line_row(*row)
        self.notice.setText(f"Filled {len(rows)} lines. Check them, name the budget and save.")

    def _rows(self):
        rows = []
        for row in range(self.lines.rowCount()):
            rows.append((_text(self.lines, row, 0), _text(self.lines, row, 1), _text(self.lines, row, 2)))
        return rows

    def save(self):
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        try:
            saved = services.save_budget_rows(ws, self.name_edit.text(), self._rows(),
                                                     reason=self.reason_edit.text())
        except BudgetError as error:
            self.notice.setText(f"Not saved: {error}")
            return
        self.reason_edit.clear()
        self.refresh()
        index = self.budget_choice.findText(saved.name)
        if index >= 0:
            self.budget_choice.setCurrentIndex(index)
        self.notice.setText(f"Saved {saved.name} as version {saved.version}.")

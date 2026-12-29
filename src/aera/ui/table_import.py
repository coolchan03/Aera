"""Choose the header row and columns of any CSV or Excel sheet, seeing what will be imported as you go."""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from aera import import_table

FIELDS = (("date", "Date"), ("description", "Description"), ("amount", "Amount (one column)"),
          ("spent", "Money out (if separate)"), ("received", "Money in (if separate)"))


class TableImportDialog(QDialog):
    def __init__(self, data, filename, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Choose what to import from {filename}")
        self.resize(720, 560)
        self.rows = import_table.read_grid(data, filename)
        self.lines = []
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.header_row = QComboBox()
        for number, row in enumerate(self.rows[:30]):
            self.header_row.addItem(f"Row {number + 1}: " + " | ".join(c for c in row if c)[:70])
        self.header_row.setCurrentIndex(import_table.guess_header_row(self.rows))
        form.addRow("Header row", self.header_row)
        self.combos = {}
        for key, label in FIELDS:
            self.combos[key] = QComboBox()
            self.combos[key].setAccessibleName(label)
            form.addRow(label, self.combos[key])
        self.day_first = QCheckBox("Dates are day/month/year")
        form.addRow("", self.day_first)
        layout.addLayout(form)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Date", "Amount", "Description"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table)
        buttons = QDialogButtonBox()
        self.go = buttons.addButton("Looks right", QDialogButtonBox.AcceptRole)
        self.go.clicked.connect(self.accept)
        buttons.addButton(QDialogButtonBox.Cancel).clicked.connect(self.reject)
        layout.addWidget(buttons)
        self.header_row.currentIndexChanged.connect(self._fill_columns)
        for combo in self.combos.values():
            combo.currentIndexChanged.connect(self._preview)
        self.day_first.toggled.connect(self._preview)
        self._fill_columns()

    def _fill_columns(self, _index=0):
        header = self.rows[self.header_row.currentIndex()]
        guess = import_table.guess_columns(header)
        for key, combo in self.combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("(none)", None)
            for number, name in enumerate(header):
                combo.addItem(name or f"Column {number + 1}", number)
            combo.setCurrentIndex(0 if guess.get(key) is None else guess[key] + 1)
            combo.blockSignals(False)
        self._preview()

    def _preview(self, _value=0):
        columns = {key: combo.currentData() for key, combo in self.combos.items()}
        try:
            self.lines, skipped = import_table.convert(self.rows, self.header_row.currentIndex(), columns,
                                                       self.day_first.isChecked())
        except import_table.TableError as error:
            self.lines, skipped = [], []
            self.summary.setText(str(error))
        else:
            text = f"{len(self.lines)} transaction(s) ready."
            if skipped:
                text += f" {len(skipped)} row(s) will be skipped: " + "; ".join(
                    f"row {n} {reason}" for n, reason in skipped[:4])
            self.summary.setText(text)
        self.table.setRowCount(min(len(self.lines), 50))
        for row, (_n, day, amount, description) in enumerate(self.lines[:50]):
            for column, value in enumerate((day, f"{amount:,.2f}", description)):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.go.setEnabled(bool(self.lines))

    def csv_bytes(self):
        return import_table.to_csv(self.lines)

"""Taxes screen: employer payroll tax ESTIMATE from the draft tax table. Not for filing.

Every line comes from aera.tax_estimate; values the table marks missing are listed as missing, never as
zero. Wages are typed in by the user for this estimate and are not read from the company file.
"""
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.tax_estimate import ESTIMATE_LABEL, TaxEstimateError
from aera.ui import services

BANNER = "ESTIMATE, NOT FOR FILING. Draft tax table; not verified for filing."
SIGN_NOTE = ("Sign: each estimated amount is a positive employer tax cost (an expense). In a tax-basis "
             "presentation the same amounts reduce income as negative adjustments.")
COLUMNS = ("Line", "Estimated amount", "Taxable wages", "Table sources")


class TaxesPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Taxes: employer payroll tax estimate</h2>")
        self.banner = QLabel(f"<b>{BANNER}</b>")
        self.banner.setWordWrap(True)
        self.year = QLineEdit("2026")
        self.year.setMaximumWidth(90)
        self.wages = QLineEdit()
        self.wages.setPlaceholderText("Wages per employee, comma-separated, e.g. 50000, 12000.50")
        self.estimate_button = QPushButton("Estimate")
        self.estimate_button.clicked.connect(self.estimate)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.missing = QLabel()
        self.missing.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        inputs = QHBoxLayout()
        for label, widget in (("Tax year", self.year), ("Wages", self.wages)):
            inputs.addWidget(QLabel(label))
            inputs.addWidget(widget)
        inputs.addWidget(self.estimate_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.banner)
        layout.addLayout(inputs)
        layout.addWidget(self.table)
        layout.addWidget(QLabel(SIGN_NOTE))
        layout.addWidget(self.missing)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.notice.setText("Enter a tax year and wages, then press Estimate. Nothing is estimated until then.")

    def estimate(self):
        self.table.setRowCount(0)
        self.missing.setText("")
        try:
            year = int(self.year.text().strip())
        except ValueError:
            self.notice.setText("Tax year must be a whole number such as 2026.")
            return
        try:
            result = services.tax_estimate(year, self.wages.text())
        except TaxEstimateError as error:
            self.notice.setText(f"No estimate: {error}")
            return
        self.notice.setText(f"Table status: {result['table_status']}. Estimate shown for tax year {year}.")
        for line in result["lines"]:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (f"{ESTIMATE_LABEL}: {line['label'].split(': ', 1)[-1]}", line["amount"],
                      line["taxable_wages"], ", ".join(line["sources"]))
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()
        if result["not_estimated"]:
            parts = [f"{item['key']}: {item['reason']}" for item in result["not_estimated"]]
            self.missing.setText("Missing, not estimated (not zero): " + "; ".join(parts))
        else:
            self.missing.setText("")

"""Forecast screen: mean of past saved invoice or bill months, read-only."""
from datetime import date

from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.forecast_report import ForecastReportError, forecast, forecast_csv
from aera.storage import CompanyStore
from aera import report_footnotes

STATUS = ("Reads saved invoices or bills only and shows the mean of past months. No growth or "
          "seasonality is assumed. Nothing is written and nothing posts to the ledger.")
COLUMNS = ("Section", "Month", "Amount")


class ForecastPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._last = None
        self.heading = QLabel("<h2>Forecast</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.kind = QComboBox()
        self.kind.addItem("Customer invoices (AR)", "AR")
        self.kind.addItem("Vendor bills (AP)", "AP")
        self.history_months = QLineEdit("6")
        self.horizon = QLineEdit("3")
        self.as_of = QLineEdit(date.today().isoformat())
        self.as_of.setPlaceholderText("YYYY-MM-DD")
        self.run_button = QPushButton("Run forecast")
        self.run_button.clicked.connect(lambda: self.do_run(self.kind.currentData(),
                                                            self.history_months.text(),
                                                            self.horizon.text(), self.as_of.text()))
        self.export_button = QPushButton("Export CSV...")
        self.export_button.clicked.connect(self._on_export)
        row = QHBoxLayout()
        for label, widget in (("Show", self.kind), ("History months", self.history_months),
                              ("Horizon months", self.horizon), ("As of", self.as_of)):
            row.addWidget(QLabel(label))
            row.addWidget(widget)
        row.addWidget(self.run_button)
        row.addWidget(self.export_button)
        row.addStretch(1)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.table)
        layout.addWidget(self.summary)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def refresh(self):
        self.table.setRowCount(0)
        self.summary.setText("")
        self._last = None
        if self.workspace is None:
            self.notice.setText("No company is open. Load a company or the demo company.")
        else:
            self.notice.setText("Run the forecast to see rows.")

    def do_run(self, kind, history_months, horizon, as_of=None):
        """Run the forecast for the chosen kind and periods. Returns the result dict or None."""
        ws = self.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was run.")
            return None
        day = (self.as_of.text() if as_of is None else as_of)
        try:
            result = forecast(CompanyStore(ws.path), kind, history_months, horizon, day)
        except ForecastReportError as error:
            self.table.setRowCount(0)
            self.summary.setText("")
            self._last = None
            self.notice.setText(str(error))
            return None
        self._last = result
        self.table.setRowCount(0)
        for section, month, amount in (
                [("History", row["month"], row["total"]) for row in result["history"]] +
                [("Forecast", row["month"], row["amount"]) for row in result["forecast_rows"]]):
            index = self.table.rowCount()
            self.table.insertRow(index)
            for column, text in enumerate((section, month, format(amount, "f"))):
                self.table.setItem(index, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self.summary.setText(f"Mean monthly forecast {result['monthly_forecast']:.2f}; "
                             f"{result['horizon']}-month total {result['forecast_total']:.2f}.")
        self.notice.setText(f"Forecast from saved records (basis: {result['basis']}). " +
                            " ".join(result["limits"]))
        return result

    def do_export(self, path):
        """Write the last forecast as CSV. Returns True when saved."""
        if self._last is None:
            self.notice.setText("Run the forecast first. Nothing was exported.")
            return False
        try:
            notes = (report_footnotes.notes_for_store(CompanyStore(self.workspace.path))
                     if self.workspace is not None else ())
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(report_footnotes.append_csv_footnotes(forecast_csv(self._last), notes))
        except OSError as error:
            self.notice.setText(f"Export failed: {error}")
            return False
        self.notice.setText(f"Forecast exported to {path}.")
        return True

    def _on_export(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Export forecast", "forecast.csv", "CSV files (*.csv)")
        if path:
            self.do_export(path)

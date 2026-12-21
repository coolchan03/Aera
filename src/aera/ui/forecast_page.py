"""Forecast screen: mean of past saved invoice or bill months, read-only."""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera.forecast_report import ForecastReportError, forecast, forecast_csv
from aera.forecast_versions import (ForecastVersionError, forecast_version_csv, load_forecast_book,
                                    save_forecast_version)
from aera.storage import CompanyStore
from aera import report_footnotes

STATUS = ("Reads saved invoices or bills only and shows the mean of past months. No growth or "
          "seasonality is assumed. Nothing is written and nothing posts to the ledger.")
COLUMNS = ("Section", "Month", "Amount")
VERSION_COLUMNS = ("Forecast", "Version", "Created by", "Reason")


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
        self.version_name = QLineEdit()
        self.version_name.setPlaceholderText("Forecast name, e.g. 2027 plan")
        self.version_creator = QLineEdit("Preparer")
        self.version_reason = QLineEdit()
        self.version_reason.setPlaceholderText("Reason for a revised version (optional for first)")
        self.save_version_button = QPushButton("Save forecast as version")
        self.save_version_button.clicked.connect(lambda: self.do_save_version())
        self.versions_table = QTableWidget(0, len(VERSION_COLUMNS))
        self.versions_table.setHorizontalHeaderLabels(list(VERSION_COLUMNS))
        self.versions_table.horizontalHeader().setStretchLastSection(True)
        self.versions_table.verticalHeader().setVisible(False)
        self.versions_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.versions_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.versions_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.versions_table.cellDoubleClicked.connect(lambda _row, _col: self.do_show_version())
        self.versions_table.itemSelectionChanged.connect(self._on_version_selected)
        self.show_version_button = QPushButton("Show selected version")
        self.show_version_button.clicked.connect(lambda: self.do_show_version())
        self.export_version_button = QPushButton("Export selected version CSV...")
        self.export_version_button.clicked.connect(self._on_export_version)
        self.version_selected = None
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.table)
        layout.addWidget(self.summary)
        layout.addWidget(QLabel("Saved forecast versions"))
        version_form = QFormLayout()
        version_form.addRow("Forecast name", self.version_name)
        version_form.addRow("Created by", self.version_creator)
        version_form.addRow("Reason for revision", self.version_reason)
        layout.addLayout(version_form)
        version_buttons = QHBoxLayout()
        version_buttons.addWidget(self.save_version_button)
        version_buttons.addWidget(self.show_version_button)
        version_buttons.addWidget(self.export_version_button)
        version_buttons.addStretch(1)
        layout.addLayout(version_buttons)
        layout.addWidget(self.versions_table)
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
        self.version_selected = None
        self._load_versions()
        if self.workspace is None:
            self.versions_table.setRowCount(0)
            self.notice.setText("No company is open. Load a company or the demo company.")
        else:
            self.notice.setText("Run the forecast to see rows.")

    def _load_versions(self):
        self.versions_table.setRowCount(0)
        self.version_selected = None
        if self.workspace is None:
            return
        try:
            book = load_forecast_book(CompanyStore(self.workspace.path))
        except (ForecastVersionError, ValueError) as error:
            self.notice.setText(f"Saved forecast versions could not be read: {error}")
            return
        for version in book.versions:
            row = self.versions_table.rowCount()
            self.versions_table.insertRow(row)
            values = (version.name, version.version, version.created_by, version.reason)
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.UserRole, (version.name, version.version))
                self.versions_table.setItem(row, column, item)
        self.versions_table.resizeColumnsToContents()

    def _on_version_selected(self):
        row = self.versions_table.currentRow()
        if row < 0 or self.versions_table.item(row, 0) is None:
            self.version_selected = None
            return
        self.version_selected = self.versions_table.item(row, 0).data(Qt.UserRole)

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

    def do_save_version(self, name=None, created_by=None, reason=None):
        """Save the last run's history months as an immutable forecast version."""
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        if self._last is None:
            self.notice.setText("Run the forecast first. Nothing was saved.")
            return None
        chosen_name = self.version_name.text() if name is None else name
        chosen_creator = self.version_creator.text() if created_by is None else created_by
        chosen_reason = self.version_reason.text() if reason is None else reason
        party = str(self._last.get("kind") or "All")
        lines = {(party, row["month"]): row["total"] for row in self._last["history"]}
        try:
            saved = save_forecast_version(CompanyStore(self.workspace.path), chosen_name, lines,
                                          chosen_creator, chosen_reason)
        except (ForecastVersionError, ValueError) as error:
            self.notice.setText(f"Forecast version not saved: {error}")
            return None
        self._load_versions()
        self.notice.setText(f"Saved forecast {saved.name} version {saved.version}.")
        return saved

    def _choose_version(self):
        row = self.versions_table.currentRow()
        if row < 0:
            raise ForecastVersionError("Select a saved forecast version first.")
        data = self.versions_table.item(row, 0).data(Qt.UserRole)
        if not data:
            raise ForecastVersionError("Select a saved forecast version first.")
        return tuple(data)

    def do_show_version(self):
        """Show one saved forecast version in the table. Returns the version or None."""
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was shown.")
            return None
        try:
            name, number = self._choose_version()
            book = load_forecast_book(CompanyStore(self.workspace.path))
            chosen = book.get(name, number)
        except (ForecastVersionError, ValueError) as error:
            self.notice.setText(f"Saved version not shown: {error}")
            return None
        self.table.setRowCount(0)
        for (party, period), amount in sorted(chosen.lines.items()):
            row = self.table.rowCount()
            self.table.insertRow(row)
            for column, text in enumerate((f"Saved v{chosen.version} - {party}", period,
                                           format(amount, "f"))):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        total = sum(chosen.lines.values())
        self.summary.setText(f"Saved forecast {chosen.name} version {chosen.version}; "
                             f"{len(chosen.lines)} month(s), total {total:.2f}.")
        self.notice.setText(f"Showing saved forecast {chosen.name} version {chosen.version} "
                            f"by {chosen.created_by}. This does not change the last run.")
        return chosen

    def do_export_version(self, path):
        """Write the selected saved forecast version as CSV. Returns True when saved."""
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was exported.")
            return False
        try:
            name, number = self._choose_version()
            book = load_forecast_book(CompanyStore(self.workspace.path))
            text = forecast_version_csv(book, name, number)
            notes = report_footnotes.notes_for_store(CompanyStore(self.workspace.path))
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(report_footnotes.append_csv_footnotes(text, notes))
        except (ForecastVersionError, ValueError, OSError) as error:
            self.notice.setText(f"Version export failed: {error}")
            return False
        self.notice.setText(f"Saved forecast version exported to {path}.")
        return True

    def _on_export_version(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Export saved forecast version",
                                                    "forecast-version.csv", "CSV files (*.csv)")
        if path:
            self.do_export_version(path)

    def _on_export(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Export forecast", "forecast.csv", "CSV files (*.csv)")
        if path:
            self.do_export(path)

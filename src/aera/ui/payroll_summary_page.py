"""Payroll summary screen: quarterly totals from saved pay runs (read-only).

Only adds amounts stored in saved pay-run results. No tax rules are applied and no tax form is
produced. Figures come from aera.payroll_summary; this widget lays out the table and actions.
"""
from datetime import date

from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.payroll_summary import PayrollSummaryError, summary_csv, yearly_summary
from aera.storage import CompanyStore
from aera import report_footnotes

COLUMNS = ("Quarter", "Runs", "Employees", "Gross", "Federal income tax", "Social Security", "Medicare",
           "FUTA", "State income tax", "Net pay")
STATUS = ("Reads saved pay runs only. It adds the amounts already saved in each run, applies no tax rules "
          "and produces no tax form. Quarters are calendar quarters for grouping pay dates.")


class PayrollSummaryPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Payroll summary</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.year = QLineEdit(str(date.today().year))
        self.year.setPlaceholderText("YYYY")
        self.run_button = QPushButton("Run summary")
        self.run_button.clicked.connect(self._on_run)
        self.export_button = QPushButton("Export CSV...")
        self.export_button.clicked.connect(self._on_export)
        row = QHBoxLayout()
        row.addWidget(QLabel("Year"))
        row.addWidget(self.year)
        row.addWidget(self.run_button)
        row.addWidget(self.export_button)
        row.addStretch(1)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.totals = QLabel()
        self.totals.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.table)
        layout.addWidget(self.totals)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.summary = None
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def refresh(self):
        self.table.setRowCount(0)
        self.totals.setText("")
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        self.notice.setText("")

    def do_run(self, year=None):
        """Build the summary for a year (default: the year field). Returns the summary or None."""
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was read.")
            return None
        wanted = (self.year.text() if year is None else str(year)).strip()
        try:
            summary = yearly_summary(CompanyStore(self.workspace.path), wanted)
        except PayrollSummaryError as error:
            self.summary = None
            self.table.setRowCount(0)
            self.totals.setText("")
            self.notice.setText(str(error))
            return None
        self.summary = summary
        self.table.setRowCount(0)
        for row_data in summary["rows"]:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (row_data["quarter"], str(row_data["run_count"]), str(row_data["employee_count"]),
                      format(row_data["gross"], "f"), format(row_data["income_tax"], "f"),
                      format(row_data["ss_employee"] + row_data["ss_employer"], "f"),
                      format(row_data["medicare_employee"] + row_data["medicare_employer"]
                             + row_data["additional_medicare"], "f"),
                      format(row_data["futa_employer"], "f"), format(row_data["state_income_tax"], "f"),
                      format(row_data["net_pay"], "f"))
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        totals = summary["totals"]
        if totals["run_count"] == 0:
            self.totals.setText(f"No pay runs are saved for {summary['year']}.")
            self.notice.setText(f"No pay runs are saved for {summary['year']}.")
        else:
            self.totals.setText(f"Year total: {totals['run_count']} run(s), {totals['employee_count']} employee(s), "
                                f"gross {totals['gross']:.2f}, net pay {totals['net_pay']:.2f}.")
            self.notice.setText(f"Summary built from saved pay runs for {summary['year']}. "
                                "No tax rules were applied and no tax form was produced.")
        return summary

    def do_export(self, path):
        if self.summary is None:
            self.notice.setText("Run the summary first. Nothing was exported.")
            return False
        try:
            notes = report_footnotes.notes_for_store(CompanyStore(self.workspace.path))
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(report_footnotes.append_csv_footnotes(summary_csv(self.summary), notes))
        except OSError as error:
            self.notice.setText(f"Not exported: {error}")
            return False
        self.notice.setText(f"Exported the payroll summary to {path}.")
        return True

    def _on_run(self):
        self.do_run(self.year.text())

    def _on_export(self):
        if self.summary is None:
            self.notice.setText("Run the summary first. Nothing was exported.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export payroll summary", "", "CSV files (*.csv)")
        if path:
            self.do_export(path)

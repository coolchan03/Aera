"""Sales tax report screen: read-only period worksheet of tax charged on saved invoices compared
with credits posted to each rate's payable account.

No tax return or form is produced, and credits and refunds are not netted. Nothing here writes to
the company file except a CSV export the user chooses.
"""
from datetime import date
from decimal import Decimal

from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera.sales_tax_report import SalesTaxReportError, period_summary, rows_csv
from aera.storage import CompanyStore
from aera import report_footnotes

COLUMNS = ("Rate", "Percent", "Invoices", "Taxable sales", "Tax collected", "Posted to account", "Difference")
STATUS = ("Read-only worksheet. No tax return or form is produced. Credits and refunds are not netted. "
          "Tax collected comes from saved invoices dated in the period; posted to account comes from "
          "saved ledger postings to the rate's payable account dated in the period.")


def _money(value):
    return f"{Decimal(str(value)):.2f}"


class SalesTaxReportPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._summary = None
        self.heading = QLabel("<h2>Sales tax report</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        today = date.today()
        self.start = QLineEdit(f"{today.year:04d}-01-01")
        self.start.setPlaceholderText("YYYY-MM-DD")
        self.end = QLineEdit(today.isoformat())
        self.end.setPlaceholderText("YYYY-MM-DD")
        self.run_button = QPushButton("Run report")
        self.run_button.clicked.connect(lambda: self.do_run(self.start.text(), self.end.text()))
        self.export_button = QPushButton("Export CSV...")
        self.export_button.clicked.connect(self._on_export)
        row = QHBoxLayout()
        for widget in (QLabel("Start"), self.start, QLabel("End"), self.end, self.run_button,
                       self.export_button):
            row.addWidget(widget)
        row.addStretch(1)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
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
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def refresh(self):
        """Clear the report for the current workspace and say what is open."""
        self._summary = None
        self.table.setRowCount(0)
        self.totals.setText("")
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Open a company or load the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        self.notice.setText("Choose a start and end date, then run the report.")

    def do_run(self, start, end):
        """Run the report for the period. Returns the summary dict or None on refusal."""
        if self.workspace is None:
            self._summary = None
            self.table.setRowCount(0)
            self.totals.setText("")
            self.notice.setText("No company is open. Open a company or load the demo company.")
            return None
        try:
            summary = period_summary(self._store(), start, end)
        except SalesTaxReportError as error:
            self._summary = None
            self.table.setRowCount(0)
            self.totals.setText("")
            self.notice.setText(f"Report not available: {error}")
            return None
        self._summary = summary
        self.start.setText(summary["period"]["start"])
        self.end.setText(summary["period"]["end"])
        self.table.setRowCount(0)
        for row in summary["rows"]:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (row["rate_name"], str(row["rate_percent"]), str(row["invoice_count"]),
                      _money(row["taxable_sales"]), _money(row["tax_collected"]),
                      _money(row["posted_to_account"]), _money(row["difference"]))
            for column, text in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        totals = summary["totals"]
        self.totals.setText(
            f"Period {summary['period']['start']} to {summary['period']['end']}: "
            f"taxable sales {_money(totals['taxable_sales'])}, tax collected {_money(totals['tax_collected'])}, "
            f"posted to account {_money(totals['posted_to_account'])}, difference {_money(totals['difference'])}. "
            f"Untaxed invoices in period: {summary['exempt_invoice_count']}.")
        if summary["rows"]:
            self.notice.setText(f"Report ready: {len(summary['rows'])} rate row(s). Nothing was filed.")
        else:
            self.notice.setText("No taxed invoices or payable account postings in this period. Nothing was filed.")
        return summary

    def do_export(self, path):
        """Write the rows of the last report to a UTF-8 CSV file. Returns the path or False."""
        if self._summary is None:
            self.notice.setText("Run the report first. Nothing was exported.")
            return False
        try:
            notes = report_footnotes.notes_for_store(CompanyStore(self.workspace.path))
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(report_footnotes.append_csv_footnotes(rows_csv(self._summary["rows"]), notes))
        except OSError as error:
            self.notice.setText(f"CSV not exported: {error}")
            return False
        self.notice.setText(f"CSV exported: {path}")
        return path

    def _on_export(self):
        if self._summary is None:
            self.notice.setText("Run the report first. Nothing was exported.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export sales tax report", "sales-tax-report.csv",
                                                    "CSV files (*.csv)")
        if path:
            self.do_export(path)

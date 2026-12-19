"""Fund summary screen: read-only totals from saved donation gifts by fund and restriction.

The report reads the company file's "nonprofit" record group through aera.fund_report and writes
nothing. Posted totals show gifts that are marked posted to the ledger.
"""
from pathlib import Path

from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.fund_report import COLUMNS, FundReportError, fund_summary, summary_csv
from aera.storage import CompanyStore
from aera import report_footnotes

STATUS = ("Reads saved donation gifts only. Shows gift totals by fund and restriction class, plus "
          "posted totals for gifts marked posted to the ledger. Writes nothing and makes no tax claim.")


def _money(value):
    return format(value, "f")


class FundSummaryPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.last_summary = None
        self.heading = QLabel("<h2>Fund summary</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.year = QLineEdit()
        self.year.setPlaceholderText("YYYY (blank = all years)")
        self.run_button = QPushButton("Run")
        self.run_button.clicked.connect(lambda: self.do_run(self.year.text()))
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
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def refresh(self):
        self.table.setRowCount(0)
        self.totals.setText("")
        self.last_summary = None
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        self.notice.setText("Run the summary to see fund totals.")

    def _show_totals(self, totals):
        self.totals.setText(
            f"All funds: total {_money(totals['total'])}. Gifts {totals['gift_count']}, "
            f"posted gifts {totals['posted_count']} totaling {_money(totals['posted_total'])}; "
            f"unposted {_money(totals['unposted_total'])}.")

    def do_run(self, year=""):
        """Read saved gifts and fill the table. Returns the summary dict or None on refusal."""
        ws = self.workspace
        if ws is None:
            self.table.setRowCount(0)
            self.totals.setText("")
            self.last_summary = None
            self.notice.setText("No company is open. Nothing was read.")
            return None
        try:
            summary = fund_summary(self._store(), year)
        except FundReportError as error:
            self.table.setRowCount(0)
            self.totals.setText("")
            self.last_summary = None
            self.notice.setText(f"Summary not run: {error}")
            return None
        self.last_summary = summary
        self.table.setRowCount(0)
        for entry in summary["rows"]:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (entry["fund"], _money(entry["unrestricted"]), _money(entry["temporarily restricted"]),
                      _money(entry["permanently restricted"]), _money(entry["total"]),
                      str(entry["gift_count"]), str(entry["posted_count"]), _money(entry["posted_total"]))
            for column, text in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self._show_totals(summary["totals"])
        if summary["rows"]:
            self.notice.setText(f"Read {summary['totals']['gift_count']} saved gifts. "
                                "Nothing was written.")
        else:
            self.notice.setText("No saved gifts for this filter. Nothing was written.")
        return summary

    def do_export(self, path):
        """Write the last summary as CSV. Returns True when the file was saved."""
        if self.last_summary is None:
            self.notice.setText("Run the summary first. Nothing was exported.")
            return False
        try:
            notes = report_footnotes.notes_for_store(CompanyStore(self.workspace.path))
            Path(path).write_text(report_footnotes.append_csv_footnotes(summary_csv(self.last_summary), notes),
                                  encoding="utf-8")
        except OSError as error:
            self.notice.setText(f"CSV not saved: {error}")
            return False
        self.notice.setText(f"CSV saved: {path}.")
        return True

    def _on_export(self):
        if self.last_summary is None:
            self.notice.setText("Run the summary first. Nothing was exported.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export fund summary", "fund-summary.csv",
                                                     "CSV files (*.csv)")
        if path:
            self.do_export(path)

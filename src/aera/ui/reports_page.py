"""Reports screen: report, date range, account filter, table and CSV, HTML, XLSX and PDF export.

Figures come from services.run_report (aera.reports). This widget only lays out the controls, the
table and the notice; an unavailable report shows its reason and no figures.
"""
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QComboBox, QDateEdit, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import export
from aera.ui import services
from aera.ui.report_view import COLUMN_CHOICES, EXPORT_FORMATS, REPORTS, export_report

_FILTERS = {"csv": "CSV (*.csv)", "html": "HTML (*.html)", "xlsx": "Excel workbook (*.xlsx)",
            "pdf": "PDF (*.pdf)"}


class ReportsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._result = None
        today = QDate.currentDate()

        self.kind = QComboBox()
        for key, label in REPORTS:
            self.kind.addItem(label, key)
        self.start = self._date(QDate(today.year(), 1, 1))
        self.end = self._date(today)
        self.columns = QComboBox()
        for key, label in COLUMN_CHOICES:
            self.columns.addItem(label, key)
        self.columns.setToolTip("Compare by fiscal year, fiscal quarter or month between the two dates")
        self.account = QComboBox()
        self.class_filter = QComboBox()
        self.class_filter.setEnabled(False)
        self.class_filter.setToolTip("Classes are not saved on postings yet, so this filter is not available.")
        self.run_button = QPushButton("Run report")
        self.run_button.setProperty("primary", True)
        self.run_button.clicked.connect(self.run)
        self.kind.currentIndexChanged.connect(lambda _index: self._sync_controls())

        controls = QHBoxLayout()
        for label, widget in (("Report", self.kind), ("From", self.start), ("To", self.end),
                              ("Columns", self.columns), ("Account", self.account), ("Class", self.class_filter)):
            caption = QLabel(label)
            caption.setBuddy(widget)
            controls.addWidget(caption)
            controls.addWidget(widget)
        controls.addWidget(self.run_button)

        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.table = QTableWidget(0, 0)
        self.table.verticalHeader().setVisible(False)
        self.exports = {}
        exports = QHBoxLayout()
        exports.addWidget(QLabel("Export"))
        for fmt in EXPORT_FORMATS:
            button = QPushButton(fmt.upper())
            button.clicked.connect(lambda _checked=False, f=fmt: self.export(f))
            self.exports[fmt] = button
            exports.addWidget(button)
        exports.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.notice)
        layout.addWidget(self.table)
        layout.addLayout(exports)
        self._sync_controls()
        self.run()

    @staticmethod
    def _date(value):
        edit = QDateEdit(value)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("yyyy-MM-dd")
        return edit

    def _sync_controls(self):
        ledger = self.kind.currentData() == "general_ledger"
        self.account.setEnabled(ledger)
        self.columns.setEnabled(not ledger)

    def _fill_accounts(self):
        current = self.account.currentData()
        self.account.clear()
        self.account.addItem("Choose account", None)
        for account_id, name in services.report_accounts(self.window.workspace):
            self.account.addItem(name, account_id)
        index = self.account.findData(current)
        self.account.setCurrentIndex(max(index, 0))

    def run(self):
        self._fill_accounts()
        result = services.run_report(
            self.window.workspace, self.kind.currentData(),
            self.start.date().toString("yyyy-MM-dd"), self.end.date().toString("yyyy-MM-dd"),
            account=self.account.currentData(),
            columns=self.columns.currentData() if self.columns.isEnabled() else "total")
        self._result = result
        self._show(result)

    def _show(self, result):
        self.table.clear()
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        if result.rows:
            header, body = result.rows[0], result.rows[1:]
            first_amount = len(header) - result.amount_columns
            right = Qt.AlignRight | Qt.AlignVCenter
            self.table.setColumnCount(len(header))
            self.table.setHorizontalHeaderLabels(list(header))
            self.table.setRowCount(len(body))
            for row, values in enumerate(body):
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    if column >= first_amount:
                        item.setTextAlignment(right)
                    self.table.setItem(row, column, item)
            for column in range(len(header)):
                align = right if column >= first_amount else Qt.AlignLeft | Qt.AlignVCenter
                self.table.horizontalHeaderItem(column).setTextAlignment(align)
            self.table.resizeColumnsToContents()
        if result.state == "ok":
            self.notice.setText(result.title)
        elif result.state == "no data":
            self.notice.setText(f"{result.title}: {result.reason}")
        else:
            self.notice.setText(f"{result.title} is not available. {result.reason}")
        for button in self.exports.values():
            button.setEnabled(result.exportable)

    def export(self, fmt):
        result = self._result
        if result is None or not result.exportable:
            self.notice.setText("Nothing to export: the report has no figures.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export report", f"{result.kind}.{fmt}", _FILTERS[fmt])
        if not path:
            return
        if not path.lower().endswith(f".{fmt}"):
            path += f".{fmt}"
        try:
            data = export_report(result, fmt)
        except (export.ExportDependencyError, ValueError) as error:
            self.notice.setText(f"Export failed: {error}")
            return
        if isinstance(data, str):
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(data)
        else:
            with open(path, "wb") as handle:
                handle.write(data)
        self.notice.setText(f"Exported {result.title} to {path}")

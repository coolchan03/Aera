"""Reports screen: report, date range, account filter, table and CSV, HTML, XLSX and PDF export.

Figures come from services.run_report (aera.reports). This widget only lays out the controls, the
table and the notice; an unavailable report shows its reason and no figures.
"""
from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import export, report_footnotes
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.report_view import EXPORT_FORMATS, REPORTS, drilldown, export_report

_FILTERS = {"csv": "CSV (*.csv)", "html": "HTML (*.html)", "xlsx": "Excel workbook (*.xlsx)",
            "pdf": "PDF (*.pdf)"}


class DrilldownDialog(QDialog):
    """Saved posting splits behind one report row's account for the report's period."""

    def __init__(self, title, rows, names, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Drill-down")
        layout = QVBoxLayout(self)
        label = QLabel(f"{title}. {len(rows)} split(s). Amounts are in ledger sign: debit positive, "
                       "credit negative.")
        label.setWordWrap(True)
        layout.addWidget(label)
        self.table = QTableWidget(len(rows), 5)
        self.table.setHorizontalHeaderLabels(["Date", "Description", "Transaction", "Amount",
                                              "Other accounts"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        for index, row in enumerate(rows):
            others = ", ".join(f"{names.get(a) or a} {v:.2f}" for a, v in row.other_accounts)
            values = (row.date, row.description, row.transaction_id, f"{row.amount:.2f}", others)
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        layout.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class FootnotesDialog(QDialog):
    """Edit the company report footnotes. One footnote per line; Save returns the text."""

    def __init__(self, notes, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Report footnotes")
        layout = QVBoxLayout(self)
        hint = QLabel("One footnote per line. Footnotes appear below every report and in its exports. "
                      "They do not change any figure. Clear all lines to have no footnotes.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.edit = QPlainTextEdit("\n".join(notes))
        layout.addWidget(self.edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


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
        self.account = QComboBox()
        self.class_filter = QComboBox()
        self.class_filter.setEnabled(False)
        self.class_filter.setToolTip("Classes are not saved on postings yet, so this filter is not available.")
        self.run_button = QPushButton("Run report")
        self.run_button.clicked.connect(self.run)
        self.kind.currentIndexChanged.connect(lambda _index: self._sync_controls())
        self.hide_zero = QCheckBox("Hide zero rows")
        self.hide_zero.setToolTip("Hide account rows whose amount is exactly zero; totals and headers stay.")
        self.hide_zero.toggled.connect(lambda _checked: self.run())

        controls = QHBoxLayout()
        for label, widget in (("Report", self.kind), ("From", self.start), ("To", self.end),
                              ("Account", self.account), ("Class", self.class_filter)):
            controls.addWidget(QLabel(label))
            controls.addWidget(widget)
        controls.addWidget(self.hide_zero)
        controls.addWidget(self.run_button)

        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.table = QTableWidget(0, 0)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        self.drilldown_dialog = None
        self.footnotes_label = QLabel()
        self.footnotes_label.setWordWrap(True)
        self.notes = list(report_footnotes.DEFAULT_NOTES)
        self.footnotes_dialog = None
        self.exports = {}
        exports = QHBoxLayout()
        exports.addWidget(QLabel("Export"))
        for fmt in EXPORT_FORMATS:
            button = QPushButton(fmt.upper())
            button.clicked.connect(lambda _checked=False, f=fmt: self.export(f))
            self.exports[fmt] = button
            exports.addWidget(button)
        exports.addStretch(1)
        self.edit_footnotes_button = QPushButton("Edit footnotes")
        self.edit_footnotes_button.clicked.connect(self._on_edit_footnotes)
        exports.addWidget(self.edit_footnotes_button)

        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.notice)
        layout.addWidget(self.table)
        layout.addWidget(self.footnotes_label)
        layout.addLayout(exports)
        self._sync_controls()
        self.run()

    def _store(self):
        """Company store for saved footnotes, or None when no company is open."""
        ws = self.window.workspace
        return None if ws is None else CompanyStore(ws.path)

    def _load_notes(self):
        """Reload the company's footnote lines and show them below the table."""
        store = self._store()
        if store is None:
            self.notes = list(report_footnotes.DEFAULT_NOTES)
            self.footnotes_label.setText("Footnotes: " + " ".join(self.notes))
            return self.notes
        try:
            self.notes = report_footnotes.load_notes(store)
        except report_footnotes.ReportFootnotesError as error:
            self.notes = []
            self.footnotes_label.setText(f"Footnotes could not be read: {error}")
            return self.notes
        self.footnotes_label.setText(
            "Footnotes: " + " ".join(self.notes) if self.notes else "Footnotes: none.")
        return self.notes

    def do_save_footnotes(self, text):
        """Save footnote lines typed in the dialog (one per line). Returns the saved list or None."""
        store = self._store()
        if store is None:
            self.notice.setText("No company is open. Footnotes were not saved.")
            return None
        lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
        try:
            saved = report_footnotes.save_notes(store, lines)
        except report_footnotes.ReportFootnotesError as error:
            self.notice.setText(f"Footnotes not saved: {error}")
            return None
        self._load_notes()
        self.notice.setText("Footnotes saved." if saved else "Footnotes cleared. Reports show no footnotes.")
        return saved

    def do_reset_footnotes(self):
        """Return to the default footnote. Returns the default list or None."""
        store = self._store()
        if store is None:
            self.notice.setText("No company is open. Footnotes were not changed.")
            return None
        try:
            notes = report_footnotes.reset_notes(store)
        except report_footnotes.ReportFootnotesError as error:
            self.notice.setText(f"Footnotes not reset: {error}")
            return None
        self._load_notes()
        self.notice.setText("Footnotes reset to the default.")
        return notes

    def _on_edit_footnotes(self):
        dialog = FootnotesDialog(self.notes, self)
        self.footnotes_dialog = dialog
        if dialog.exec() == QDialog.Accepted:
            self.do_save_footnotes(dialog.edit.toPlainText())

    @staticmethod
    def _date(value):
        edit = QDateEdit(value)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("yyyy-MM-dd")
        return edit

    def _sync_controls(self):
        self.account.setEnabled(self.kind.currentData() == "general_ledger")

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
        self._load_notes()
        result = services.run_report(
            self.window.workspace, self.kind.currentData(),
            self.start.date().toString("yyyy-MM-dd"), self.end.date().toString("yyyy-MM-dd"),
            account=self.account.currentData(), hide_zero=self.hide_zero.isChecked())
        self._result = result
        self._show(result)

    # --- drill-down -----------------------------------------------------
    def _names(self):
        return dict(services.report_accounts(self.window.workspace))

    def drill_account(self, account):
        """Saved posting splits for one account over the report's own period, or None when refused. The
        balance sheet and trial balance run as of the end date, so their drill-down starts at the first
        possible date; the profit and loss uses the chosen start and end."""
        if account is None:
            self.notice.setText("No drill-down for this row.")
            return None
        kind = self.kind.currentData()
        start = ("0001-01-01" if kind in ("balance_sheet", "trial_balance")
                 else self.start.date().toString("yyyy-MM-dd"))
        end = self.end.date().toString("yyyy-MM-dd")
        try:
            rows = drilldown(services.read_postings_for(self.window.workspace), account, start, end)
        except ValueError as error:
            self.notice.setText(f"No drill-down: {error}.")
            return None
        return rows

    def _on_double_click(self, row, _column):
        """Open the saved splits behind a detail row, or say that the row has no drill-down. The table holds
        the report's body rows (its header is the table's header), so table row r is result row r + 1."""
        result = self._result
        index = row + 1
        if (result is None or row < 0 or index >= len(result.drill_accounts)
                or result.drill_accounts[index] is None):
            self.notice.setText("No drill-down for this row.")
            return None
        account = result.drill_accounts[index]
        rows = self.drill_account(account)
        if rows is None:
            return None
        names = self._names()
        name = names.get(account) or account
        self.notice.setText(f"Drill-down: {len(rows)} split(s) for {name} from {result.title}.")
        dialog = DrilldownDialog(f"{name}: {result.title}", rows, names, self)
        self.drilldown_dialog = dialog
        dialog.exec()
        return rows

    def _show(self, result):
        self.table.clear()
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        if result.rows:
            header, body = result.rows[0], result.rows[1:]
            self.table.setColumnCount(len(header))
            self.table.setHorizontalHeaderLabels(list(header))
            self.table.setRowCount(len(body))
            for row, values in enumerate(body):
                for column, value in enumerate(values):
                    self.table.setItem(row, column, QTableWidgetItem(str(value)))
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
            data = export_report(result, fmt, footnotes=self.notes)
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

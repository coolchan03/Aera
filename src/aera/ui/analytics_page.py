"""Analytics screen: tables for revenue trend, expenses by category and AR/AP aging.

Figures come from aera.analytics over saved postings and the saved receivables book. Tables only,
no charts. When a company has no data the screen says so instead of showing zeros. The as-of date
is the latest saved posting date (today when there are no postings), so the view is stable.
"""
from datetime import date

from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera.analytics import AnalyticsError, analytics_snapshot, period_summary
from aera.company_records import load_state
from aera.dashboard import postings_to_splits
from aera.storage import CompanyStore
from aera.ui import services

PERIOD_CHOICES = (("Last 12 months", "last_12_months"), ("This year", "this_year"),
                  ("This quarter", "this_quarter"))


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    return table


def _fill(table, rows):
    table.setRowCount(0)
    for row in rows:
        index = table.rowCount()
        table.insertRow(index)
        for column, value in enumerate(row):
            table.setItem(index, column, QTableWidgetItem(str(value)))
    table.resizeColumnsToContents()


def _money(value):
    return f"{value:.2f}"


class AnalyticsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.snapshot = None
        self.period_data = None
        self.heading = QLabel("<h2>Analytics</h2>")
        self.period = QComboBox()
        for label, key in PERIOD_CHOICES:
            self.period.addItem(label, key)
        self.period.currentIndexChanged.connect(lambda _index: self.refresh())
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.trend_table = _table(["Month", "Income", "Expenses", "Net"])
        self.expense_table = _table(["Account", "Amount"])
        self.ar_table = _table(["Customer", "Current", "1-30", "31-60", "61-90", "Over 90", "Total"])
        self.ap_table = _table(["Vendor", "Current", "1-30", "31-60", "61-90", "Over 90", "Total"])
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Period"))
        controls.addWidget(self.period)
        controls.addWidget(self.refresh_button)
        controls.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.summary)
        layout.addLayout(controls)
        layout.addWidget(QLabel("Revenue trend"))
        layout.addWidget(self.trend_table)
        layout.addWidget(QLabel("Expenses by category (this year)"))
        layout.addWidget(self.expense_table)
        layout.addWidget(QLabel("A/R aging"))
        layout.addWidget(self.ar_table)
        layout.addWidget(QLabel("A/P aging"))
        layout.addWidget(self.ap_table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def _clear(self):
        for table in (self.trend_table, self.expense_table, self.ar_table, self.ap_table):
            table.setRowCount(0)

    def refresh(self):
        """Rebuild the snapshot and tables for the open company. Returns the snapshot or None."""
        self._clear()
        self.snapshot = None
        self.period_data = None
        self.summary.setText("")
        ws = self.window.workspace
        if ws is None:
            self.status.setText("No company is open. Open a company or load the demo company.")
            return None
        flag = "[DEMO] " if ws.demo else ""
        postings = services.read_postings_for(ws)
        types, names, _cash = services.company_types(ws)
        splits = postings_to_splits(postings)
        as_of = max((p["posted_on"] for p in postings), default=date.today().isoformat())
        book = load_state(CompanyStore(ws.path)).get("receivables")
        try:
            snapshot = analytics_snapshot(splits, types, as_of, receivables_book=book)
            summary = period_summary(splits, types, self.period.currentData(), as_of)
        except (AnalyticsError, ValueError) as error:
            self.status.setText(flag + f"Analytics not available: {error}")
            return None
        self.snapshot = snapshot
        self.period_data = summary
        self.status.setText(flag + f"As of {as_of}. Tables use the saved postings and the saved "
                           "receivables book.")
        if not snapshot["has_data"]:
            self.summary.setText("No data yet: nothing has been posted and no open invoice or bill exists.")
            return snapshot
        self.summary.setText(f"Income: {_money(summary['income'])}   Expenses: {_money(summary['expenses'])}   "
                             f"Net: {_money(summary['net'])}   ({summary['start']} to {summary['end']})")
        _fill(self.trend_table, [(row["month"], _money(row["income"]), _money(row["expenses"]),
                                  _money(row["net"])) for row in snapshot["revenue_trend"]])
        _fill(self.expense_table, [(names.get(row["account"]) or row["account"], _money(row["amount"]))
                                   for row in snapshot["expenses_by_category"]])
        parties = {p["id"]: p["name"] for p in services.list_parties(ws)}
        for table, rows in ((self.ar_table, snapshot["ar_aging"]), (self.ap_table, snapshot["ap_aging"])):
            _fill(table, [(parties.get(row["party"]) or row["party"], _money(row["current"]),
                           _money(row["days_1_30"]), _money(row["days_31_60"]), _money(row["days_61_90"]),
                           _money(row["over_90"]), _money(row["total"])) for row in rows])
        return snapshot

    def do_refresh(self, period=None):
        """Refresh, optionally switching the period first. Returns the snapshot or None."""
        if period is not None:
            index = self.period.findData(period)
            if index < 0:
                self.notice.setText("Unknown period. Nothing was changed.")
                return None
            self.notice.setText("")
            if self.period.currentIndex() == index:
                return self.refresh()
            self.period.blockSignals(True)
            self.period.setCurrentIndex(index)
            self.period.blockSignals(False)
        return self.refresh()

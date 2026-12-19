"""Search screen: read-only search across saved company data.

Search reads saved records only. It changes nothing, saves nothing and posts nothing.
"""
from PySide6.QtWidgets import (QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QAbstractItemView, QHBoxLayout, QVBoxLayout, QWidget)

from aera.search import SearchError, search_company
from aera.storage import CompanyStore
from aera.ui import entry_service

COLUMNS = ("Kind", "Title", "Detail", "Date", "Reference")
STATUS = "Search reads saved records only. It changes nothing, saves nothing and posts nothing."


class SearchPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Search</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Customer, vendor, invoice number, item, description...")
        self.search_button = QPushButton("Search")
        self.search_button.clicked.connect(self._on_search)
        self.query.returnPressed.connect(self._on_search)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.query, 1)
        row.addWidget(self.search_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _accounts(self):
        if self.workspace is None:
            return []
        try:
            return entry_service.accounts(self.workspace)
        except Exception:
            return []

    def refresh(self):
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.table.setRowCount(0)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        self.table.setRowCount(0)
        self.notice.setText("Type something to search for.")

    def do_search(self, query_text):
        """Search saved records and show the rows. Returns the result dicts."""
        self.table.setRowCount(0)
        ws = self.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing to search.")
            return []
        try:
            rows = search_company(CompanyStore(ws.path), query_text, accounts=self._accounts())
        except SearchError as error:
            self.notice.setText(str(error))
            return []
        except Exception as error:
            self.notice.setText(f"Search could not read the company file: {error}")
            return []
        for row_data in rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            for column, key in enumerate(("kind", "title", "detail", "date", "reference")):
                self.table.setItem(row, column, QTableWidgetItem(row_data[key]))
        self.table.resizeColumnsToContents()
        if rows:
            self.notice.setText(f"{len(rows)} result(s) found. Nothing was changed.")
        else:
            self.notice.setText("No matches found. Nothing was changed.")
        return rows

    def _on_search(self):
        self.do_search(self.query.text())

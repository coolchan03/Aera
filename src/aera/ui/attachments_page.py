"""Attachments screen: source documents per transaction. Storage is NOT available yet.

aera.attachments verifies attachment bytes by SHA-256, but it holds them in memory only, and the company
file has no attachment record group. So this page lists the saved transactions with "not stored" and
offers no add or open action. Nothing is written and no file is kept here.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from aera.ui import services

STATUS = ("Attachments cannot be saved yet. The attachment module keeps files in memory only, and the "
          "company file has no attachment group. Nothing is stored or uploaded from this screen.")
COLUMNS = ("Date", "Description", "Transaction id", "Attachments")
NOT_STORED = "not stored"


class AttachmentsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Documents: attachments per transaction</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        self.table.setRowCount(0)
        if ws is None:
            self.notice.setText("No company is open. Open or create a company to see its transactions.")
            return
        prefix = "[DEMO] " if ws.demo else ""
        postings = services.read_postings_for(ws)
        self.status.setText(prefix + STATUS)
        self.notice.setText("" if postings else "No saved transactions yet.")
        for posting in postings:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (posting["posted_on"], posting["description"], posting["command_id"], NOT_STORED)
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()

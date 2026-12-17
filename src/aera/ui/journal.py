"""Journal entry: a multi-line entry with live debit and credit totals, a balance check before posting,
and void by reversal of a saved entry (never a delete). Rules: aera.ui.entries; posting: aera.ui.entry_service."""
from datetime import date

from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.ui import entry_service
from aera.ui.entries import EntryError, journal_lines, journal_totals, money, split_command

LINE_COLUMNS = ("Account", "Debit", "Credit", "Memo")


class JournalPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._build()
        self.add_line()
        self.add_line()
        self.refresh()

    def _build(self):
        self.entry_date = QLineEdit(date.today().isoformat())
        self.description = QLineEdit()
        self.description.setPlaceholderText("Description of the entry")
        self.lines = QTableWidget(0, len(LINE_COLUMNS))
        self.lines.setHorizontalHeaderLabels(list(LINE_COLUMNS))
        self.lines.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.lines.itemChanged.connect(lambda _item: self.update_totals())
        add = QPushButton("Add line")
        add.clicked.connect(lambda: self.add_line())
        remove = QPushButton("Remove last line")
        remove.clicked.connect(self.remove_last_line)
        self.totals = QLabel()
        self.status = QLabel()
        self.post_button = QPushButton("Post entry")
        self.post_button.clicked.connect(self.post)
        self.message = QLabel()
        self.message.setWordWrap(True)

        self.saved = QTableWidget(0, 4)
        self.saved.setHorizontalHeaderLabels(["Date", "Description", "Lines", "Id"])
        self.saved.setSelectionBehavior(QTableWidget.SelectRows)
        self.saved.setEditTriggers(QTableWidget.NoEditTriggers)
        self.saved.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.reversal_date = QLineEdit(date.today().isoformat())
        self.reversal_date.setToolTip("Date of the reversing entry, YYYY-MM-DD")
        void = QPushButton("Void selected by reversal")
        void.clicked.connect(self.void_selected)

        top = QHBoxLayout()
        top.addWidget(QLabel("Date"))
        top.addWidget(self.entry_date)
        top.addWidget(self.description, 1)
        buttons = QHBoxLayout()
        for widget in (add, remove):
            buttons.addWidget(widget)
        buttons.addStretch(1)
        totals = QHBoxLayout()
        totals.addWidget(self.totals)
        totals.addWidget(self.status)
        totals.addStretch(1)
        totals.addWidget(self.post_button)
        void_row = QHBoxLayout()
        void_row.addWidget(QLabel("Reversal date"))
        void_row.addWidget(self.reversal_date)
        void_row.addWidget(void)
        void_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.lines, 1)
        layout.addLayout(buttons)
        layout.addLayout(totals)
        layout.addWidget(self.message)
        layout.addWidget(QLabel("Saved entries (void creates a reversing entry; nothing is deleted)"))
        layout.addWidget(self.saved, 1)
        layout.addLayout(void_row)

    # --- lines --------------------------------------------------------
    def add_line(self, account_id=None):
        row = self.lines.rowCount()
        self.lines.insertRow(row)
        combo = QComboBox()
        for acct_id, name, _type in entry_service.accounts(self.window.workspace):
            combo.addItem(name, acct_id)
        if account_id is not None:
            combo.setCurrentIndex(max(combo.findData(account_id), 0))
        combo.currentIndexChanged.connect(lambda _i: self.update_totals())
        self.lines.setCellWidget(row, 0, combo)
        self.lines.blockSignals(True)
        for col in (1, 2, 3):
            self.lines.setItem(row, col, QTableWidgetItem(""))
        self.lines.blockSignals(False)
        self.update_totals()

    def remove_last_line(self):
        if self.lines.rowCount() > 0:
            self.lines.removeRow(self.lines.rowCount() - 1)
        self.update_totals()

    def _text(self, row, col):
        item = self.lines.item(row, col)
        return item.text() if item is not None else ""

    def _rows(self):
        rows = []
        for row in range(self.lines.rowCount()):
            combo = self.lines.cellWidget(row, 0)
            rows.append((combo.currentData() if combo is not None else None,
                         self._text(row, 1), self._text(row, 2), self._text(row, 3)))
        return rows

    def update_totals(self):
        try:
            totals = journal_totals(journal_lines(self._rows()))
        except EntryError as error:
            self.totals.setText("Debits and credits: not available")
            self.status.setText(str(error))
            return
        self.totals.setText(f"Debits {money(totals.debits)}   Credits {money(totals.credits)}")
        self.status.setText(totals.status)

    # --- posting ------------------------------------------------------
    def post(self):
        self.message.setText("")
        try:
            lines = journal_lines(self._rows())
            if len(lines) < 2:
                raise EntryError("An entry needs at least two lines.")
            command = split_command(*entry_service.company_currency(self.window.workspace),
                                    self.entry_date.text(), self.description.text(),
                                    [(a, v, m) for a, v, m in lines])
            entry_service.post_command(self.window.workspace, command)
        except EntryError as error:
            self.message.setText(str(error))
            return
        self.message.setText("Saved.")
        self.description.clear()
        self.lines.blockSignals(True)
        self.lines.setRowCount(0)
        self.lines.blockSignals(False)
        self.add_line()
        self.add_line()
        self.refresh()

    # --- void ---------------------------------------------------------
    def refresh(self):
        ws = self.window.workspace
        self.saved.setRowCount(0)
        if ws is None:
            return
        postings = list(reversed(entry_service.saved_postings(ws)))
        self.saved.setRowCount(len(postings))
        for row, posting in enumerate(postings):
            cells = (posting["posted_on"], posting["description"], str(len(posting["splits"])),
                     posting["command_id"])
            for col, text in enumerate(cells):
                self.saved.setItem(row, col, QTableWidgetItem(text))
        self.post_button.setEnabled(ws.service is not None)

    def void_selected(self):
        ws = self.window.workspace
        row = self.saved.currentRow()
        if ws is None or row < 0:
            self.message.setText("Select a saved entry to void.")
            return
        command_id = self.saved.item(row, 3).text()
        reason, ok = QInputDialog.getText(self, "Void by reversal", "Reason (required):")
        if not ok:
            return
        try:
            reversal = entry_service.reversal_for(ws, command_id, self.reversal_date.text().strip(),
                                                  reason)
            entry_service.post_command(ws, reversal)
        except EntryError as error:
            self.message.setText(str(error))
            return
        self.message.setText("Voided by a reversing entry. The original is kept.")
        self.refresh()


def open_journal(window):
    for index in range(window.tabs.count()):
        if window.tabs.widget(index).objectName() == "journal":
            window.tabs.setCurrentIndex(index)
            return window.tabs.widget(index)
    page = JournalPage(window)
    page.setObjectName("journal")
    window.tabs.addTab(page, "Journal entry")
    window.tabs.setCurrentWidget(page)
    return page

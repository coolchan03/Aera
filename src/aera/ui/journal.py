"""Journal entry: a multi-line entry with live debit and credit totals, a balance check before posting,
and void by reversal of a saved entry (never a delete). Rules: aera.ui.entries; posting: aera.ui.entry_service."""
from datetime import date

from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.ui import entry_service, recovery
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
        self.lines.itemChanged.connect(lambda _item: self._changed())
        self.entry_date.textChanged.connect(lambda _t: self._autosave())
        self.description.textChanged.connect(lambda _t: self._autosave())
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
        combo.currentIndexChanged.connect(lambda _i: self._changed())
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

    def _changed(self):
        self.update_totals()
        self._autosave()

    def load_draft(self, draft):
        self.entry_date.blockSignals(True)
        self.entry_date.setText(draft.get("date") or self.entry_date.text())
        self.entry_date.blockSignals(False)
        self.description.blockSignals(True)
        self.description.setText(draft.get("description") or "")
        self.description.blockSignals(False)
        self.lines.blockSignals(True)
        self.lines.setRowCount(0)
        self.lines.blockSignals(False)
        for account, debit, credit, memo in draft.get("lines", []):
            self.add_line(account)
            row = self.lines.rowCount() - 1
            self.lines.blockSignals(True)
            self.lines.item(row, 1).setText(debit)
            self.lines.item(row, 2).setText(credit)
            self.lines.item(row, 3).setText(memo)
            self.lines.blockSignals(False)
        self.message.setText("Restored unsaved entry. Check it, then post.")
        self._autosave()

    def draft(self):
        rows = self._rows()
        if not self.description.text().strip() and all(not (d.strip() or c.strip() or m.strip())
                                                      for _a, d, c, m in rows):
            return None
        return {"date": self.entry_date.text(), "description": self.description.text(),
                "lines": [[a, d, c, m] for a, d, c, m in rows]}

    def _autosave(self):
        ws = self.window.workspace
        if ws is None:
            return
        try:
            draft = self.draft()
            if draft is None:
                recovery.clear_draft(ws.path, "journal")
            else:
                recovery.save_draft(ws.path, "journal", draft)
        except recovery.AutosaveConflict as error:
            self.message.setText(str(error))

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
        ws = self.window.workspace
        try:
            lines = journal_lines(self._rows())
            if len(lines) < 2:
                raise EntryError("An entry needs at least two lines.")
            command = split_command(*entry_service.company_currency(ws),
                                    self.entry_date.text(), self.description.text(),
                                    [(a, v, m) for a, v, m in lines])
            before = entry_service.generation(ws)
            entry_service.post_command(ws, command)
        except EntryError as error:
            self.message.setText(str(error))
            return
        notice = "Saved."
        try:
            recovery.after_post(ws.path, before, cleared_kind="journal")
        except recovery.AutosaveConflict as error:
            notice = f"Saved to the company file. The autosave was not updated: {error}"
        self.description.blockSignals(True)
        self.description.clear()
        self.description.blockSignals(False)
        self.lines.blockSignals(True)
        self.lines.setRowCount(0)
        self.lines.blockSignals(False)
        self.add_line()
        self.add_line()
        self.refresh()
        self.message.setText(notice)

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
            before = entry_service.generation(ws)
            entry_service.post_command(ws, reversal)
        except EntryError as error:
            self.message.setText(str(error))
            return
        notice = "Voided by a reversing entry. The original is kept."
        try:
            recovery.after_post(ws.path, before)
        except recovery.AutosaveConflict as error:
            notice += f" The autosave was not updated: {error}"
        self.refresh()
        self.message.setText(notice)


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

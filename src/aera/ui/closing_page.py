"""Year-end closing entries preview screen. Preview only: nothing is posted or saved.

Figures come from saved postings up to the chosen date and aera.closing; this widget only
lays out the controls, the table and the notice.
"""
from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QComboBox, QDateEdit, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import export, report_footnotes
from aera.closing import ClosingError, closing_proposal, proposal_rows
from aera.storage import CompanyStore
from aera.ui import services

NOTE = ("Preview only. These closing lines are not posted and nothing is saved. Choose an "
        "EQUITY account for retained earnings. If you post closing entries later, do it through "
        "the normal posting path for your locked periods.")


class ClosingPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._proposal = None
        self._rows = ()
        self.heading = QLabel("<h2>Closing entries preview</h2>")
        self.note = QLabel(NOTE)
        self.note.setWordWrap(True)
        today = QDate.currentDate()
        self.entry_date = QDateEdit(QDate(today.year(), 12, 31))
        self.entry_date.setCalendarPopup(True)
        self.entry_date.setDisplayFormat("yyyy-MM-dd")
        self.retained = QComboBox()
        self.retained.setMinimumWidth(220)
        self.preview_button = QPushButton("Preview closing entries")
        self.preview_button.clicked.connect(lambda _checked=False: self.do_preview())
        self.csv_button = QPushButton("Export CSV")
        self.csv_button.clicked.connect(lambda _checked=False: self.do_export())
        controls = QHBoxLayout()
        controls.addWidget(QLabel("As of"))
        controls.addWidget(self.entry_date)
        controls.addWidget(QLabel("Retained earnings account"))
        controls.addWidget(self.retained)
        controls.addWidget(self.preview_button)
        controls.addWidget(self.csv_button)
        controls.addStretch(1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Account", "Amount"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.note)
        layout.addLayout(controls)
        layout.addWidget(self.notice)
        layout.addWidget(self.table)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        self.retained.clear()
        ws = self.window.workspace
        if ws is None:
            self.preview_button.setEnabled(False)
            self.csv_button.setEnabled(False)
            self.notice.setText("No company is open. Open or create a company to preview closing entries.")
            return
        try:
            accounts = services.read_accounts(ws)
        except ValueError as error:
            self.notice.setText(f"Accounts could not be read: {error}")
            accounts = {"types": {}, "names": {}}
        equity = [(account, accounts["names"].get(account) or account)
                  for account, kind in sorted((accounts.get("types") or {}).items()) if kind == "EQUITY"]
        for account, name in equity:
            self.retained.addItem(name, account)
        self.preview_button.setEnabled(True)
        self.csv_button.setEnabled(self._proposal is not None)
        if not equity:
            self.notice.setText("No EQUITY account is available in this company to receive the "
                                "closing balance. Nothing can be previewed.")
        elif not self.notice.text():
            self.notice.setText("Choose the date and the retained earnings account, then preview.")

    def _show(self, proposal):
        rows = list(proposal_rows(proposal, self._names()))
        self._rows = rows
        header, body = rows[0], rows[1:]
        self.table.setColumnCount(len(header))
        self.table.setHorizontalHeaderLabels(header)
        self.table.setRowCount(len(body))
        for row, values in enumerate(body):
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()

    def _names(self):
        ws = self.window.workspace
        if ws is None:
            return {}
        try:
            return services.read_accounts(ws).get("names") or {}
        except ValueError:
            return {}

    def do_preview(self, retained_account=None, entry_date=None):
        """Build the closing preview. Returns the ClosingProposal or None."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing to preview.")
            return None
        account = retained_account if retained_account is not None else self.retained.currentData()
        day = entry_date or self.entry_date.date().toString("yyyy-MM-dd")
        postings = services.read_postings_for(ws)
        balances = {}
        for posting in postings:
            if posting.get("posted_on", "") > day:
                continue
            for account_id, value in posting["splits"]:
                balances[account_id] = balances.get(account_id, Decimal("0")) + Decimal(str(value))
        accounts = services.company_types(ws)
        types, names = accounts[0], accounts[1]
        try:
            proposal = closing_proposal(balances, types, account, day)
        except ClosingError as error:
            self._proposal = None
            self._rows = ()
            self.table.setRowCount(0)
            self.csv_button.setEnabled(False)
            self.notice.setText(f"Closing preview not built: {error}")
            return None
        self._proposal = proposal
        self._names_cache = names
        self._show(proposal)
        self.csv_button.setEnabled(True)
        self.entry_date.setDate(QDate.fromString(proposal.entry_date, "yyyy-MM-dd"))
        self.notice.setText(
            f"Closing preview as of {proposal.entry_date}: income {proposal.income_total:.2f}, "
            f"expenses {proposal.expense_total:.2f}, net income {proposal.net_income:.2f}. "
            f"Preview only; nothing was posted.")
        return proposal

    def do_export(self, path=None):
        """Write the preview rows to a CSV file. Returns True on success."""
        if self._proposal is None or not self._rows:
            self.notice.setText("Nothing to export: preview the closing entries first.")
            return False
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Export closing preview", "closing.csv",
                                                  "CSV (*.csv)")
            if not path:
                return False
        path = str(path)
        if not path.lower().endswith(".csv"):
            path += ".csv"
        ws = self.window.workspace
        notes = report_footnotes.notes_for_store(CompanyStore(ws.path)) if ws is not None else ()
        rows = [list(r) for r in self._rows]
        text = export.to_csv(rows, footnotes=notes)
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
        except OSError as error:
            self.notice.setText(f"Export failed: {error}")
            return False
        self.notice.setText(f"Exported closing preview to {path}.")
        return True

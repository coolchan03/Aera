"""Pay runs screen: saved runs with their run status and journal status, Approve for a draft run, and
Post to ledger for an approved run. Figures and decisions come from aera.ui.services; this widget only
lays out the table, the actions and the notice.
"""
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget, QAbstractItemView)

from aera.engine import NativeEngineError
from aera.payroll_posting import PENDING, POSTED
from aera.payroll_v1 import PayrollV1Error
from aera.ui import services

COLUMNS = ("Run", "Pay date", "Run status", "Journal status", "Native transaction")


def journal_text(run):
    """The journal status as stored: 'pending native', or 'posted native' with its transaction id."""
    if run.journal_status == POSTED and run.native_transaction_id:
        return f"{POSTED} ({run.native_transaction_id})"
    return run.journal_status or PENDING


class PayrollPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Payroll: pay runs</h2>")
        self.accounts_note = QLabel()
        self.accounts_note.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        self.approve_button = QPushButton("Approve")
        self.approve_button.clicked.connect(self.approve_selected)
        self.post_button = QPushButton("Post to ledger")
        self.post_button.clicked.connect(self.post_selected)
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        actions = QHBoxLayout()
        actions.addWidget(self.approve_button)
        actions.addWidget(self.post_button)
        actions.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.accounts_note)
        layout.addLayout(actions)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def _runs(self):
        return tuple(services.pay_runs(self.window.workspace))

    def _selected_run(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        return self._runs()[rows[0].row()]

    def refresh(self):
        runs = self._runs()
        self.table.setRowCount(len(runs))
        for row, run in enumerate(runs):
            values = (run.run_id, run.pay_date.isoformat(), run.status, journal_text(run),
                      run.native_transaction_id or "")
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        if not runs:
            self.notice.setText("No pay runs are saved in this company yet.")
        accounts = services.payroll_accounts(self.window.workspace)
        if self.window.workspace is None:
            self.accounts_note.setText("No company is open.")
        elif not accounts:
            self.accounts_note.setText("This company has no payroll journal accounts saved yet, so "
                                       "posting to the ledger is refused until they are set.")
        else:
            self.accounts_note.setText("")
        self._sync_buttons()

    def _sync_buttons(self):
        run = self._selected_run()
        self.approve_button.setEnabled(run is not None and run.status == "draft")
        self.post_button.setEnabled(run is not None and run.status == "approved"
                                    and run.journal_status != POSTED)

    def approve_selected(self):
        run = self._selected_run()
        if run is None:
            return
        approver, ok = QInputDialog.getText(self, "Approve pay run", "Approver name:")
        if not ok:
            return
        try:
            services.approve_pay_run(self.window.workspace, run.run_id, approver)
        except (PayrollV1Error, ValueError) as error:
            self.notice.setText(f"Not approved: {error}")
        else:
            self.notice.setText(f"Pay run {run.run_id} approved by {approver.strip()}.")
        self.refresh()

    def post_selected(self):
        run = self._selected_run()
        if run is None:
            return
        actor, ok = QInputDialog.getText(self, "Post pay run", "Name of the person posting:")
        if not ok:
            return
        try:
            result = services.post_pay_run_to_ledger(self.window.workspace, run.run_id, actor)
        except (PayrollV1Error, ValueError, PermissionError) as error:
            self.notice.setText(f"Not posted: {error}. The run is unchanged.")
        except NativeEngineError as error:
            self.notice.setText(f"Not posted: the native engine failed ({error}). The run is unchanged.")
        else:
            if result.journal_status == POSTED:
                self.notice.setText(f"Posted to the ledger. Native transaction: {result.native_transaction_id}")
            else:
                reason = ("no native engine is configured (set AERA_GNUCASH_PYTHON)"
                          if self.window.workspace.service is None else "the native runtime is unavailable")
                self.notice.setText(f"Not posted: {reason}. The run stays pending native.")
        self.refresh()

"""Pay runs screen: saved runs with their run status and journal status, Approve for a draft run, and
Post to ledger for an approved run. Figures and decisions come from aera.ui.services; this widget only
lays out the table, the actions and the notice.
"""
from datetime import date
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLineEdit, QMessageBox, QComboBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QAbstractItemView)

from aera import direct_deposit
from aera.engine import NativeEngineError
from aera.payroll_accounts import PayrollAccountError
from aera.payroll_posting import PENDING, POSTED
from aera.payroll_v1 import PayrollV1Error
from aera.ui import services

COLUMNS = ("Run", "Pay date", "Run status", "Journal status", "Native transaction")
ROLE_COLUMNS = ("Payroll role", "Needs account type", "Account", "Status")
SETUP_CHOICES = ("Create missing accounts", "Map existing accounts")
UNSET = "(unset)"


def journal_text(run):
    """The journal status as stored: 'pending native', or 'posted native' with its transaction id."""
    if run.journal_status == POSTED and run.native_transaction_id:
        return f"{POSTED} ({run.native_transaction_id})"
    return run.journal_status or PENDING


class DirectDepositDialog(QDialog):
    """The bank's details, then where to keep the file. A refusal keeps the dialog open with the reason."""

    def __init__(self, workspace, run, parent=None):
        super().__init__(parent)
        self.workspace, self.run, self.told = workspace, run, ""
        self.setWindowTitle(f"Direct deposit for {run.run_id}")
        saved = direct_deposit.read(workspace)
        form = QFormLayout()
        self.fields = {}
        for key, label in direct_deposit.SETTINGS:
            self.fields[key] = QLineEdit(saved["settings"].get(key) or (workspace.name if key == "company_name" else ""))
            form.addRow(label, self.fields[key])
        self.again = QCheckBox("Make this run's file again; the first one was never used")
        self.again.setVisible(run.run_id in saved["files"])
        self.notice = QLabel("Makes a bank file (NACHA) for employees with a routing and account number. Nothing is "
                             "sent from here and nothing is posted.")
        self.notice.setWordWrap(True)
        buttons = QDialogButtonBox()
        buttons.addButton("Make bank file...", QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._choose)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.again)
        layout.addWidget(self.notice)
        layout.addWidget(buttons)

    def _choose(self):
        path, _kind = QFileDialog.getSaveFileName(self, "Save bank file", f"direct-deposit-{self.run.pay_date}.ach",
                                                  "Bank file (*.ach)")
        if path:
            self.make(path)

    def make(self, path):
        settings = {key: field.text() for key, field in self.fields.items()}
        try:
            text, left_out = direct_deposit.make_file(self.workspace, self.run.run_id, settings,
                                                      again=self.again.isChecked())
            Path(path).write_bytes(text.encode("ascii"))
        except (ValueError, PermissionError, OSError) as error:
            self.notice.setText(f"No file made: {error}")
            self.again.setVisible(self.run.run_id in direct_deposit.read(self.workspace)["files"])
            return
        self.told = direct_deposit.told(left_out)
        self.accept()


class PayrollPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Payroll: pay runs</h2>")
        self.accounts_note = QLabel()
        self.accounts_note.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        self.new_button = QPushButton("New pay run...")
        self.new_button.clicked.connect(self.new_run)
        self.approve_button = QPushButton("Approve")
        self.approve_button.clicked.connect(self.approve_selected)
        self.post_button = QPushButton("Post to ledger")
        self.post_button.clicked.connect(self.post_selected)
        self.setup_button = QPushButton("Set up payroll accounts")
        self.setup_button.clicked.connect(self.set_up_accounts)
        self.role_table = QTableWidget(0, len(ROLE_COLUMNS))
        self.role_table.setHorizontalHeaderLabels(list(ROLE_COLUMNS))
        self.role_table.horizontalHeader().setStretchLastSection(True)
        self.role_table.verticalHeader().setVisible(False)
        self.save_mapping_button = QPushButton("Save mapping")
        self.save_mapping_button.clicked.connect(self.save_mapping)
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        actions = QHBoxLayout()
        actions.addWidget(self.new_button)
        actions.addWidget(self.approve_button)
        actions.addWidget(self.post_button)
        self.void_button = QPushButton("Void run")
        self.void_button.clicked.connect(self.void_selected)
        actions.addWidget(self.void_button)
        for text, action in (("Reverse selected...", self.reverse_selected), ("Direct deposit...", self.direct_deposit),
                             ("Pay what is owed...", self.pay_owed)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, a=action: a())
            actions.addWidget(button)
        actions.addStretch(1)
        setup = QHBoxLayout()
        setup.addWidget(self.setup_button)
        setup.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.accounts_note)
        layout.addLayout(setup)
        layout.addWidget(self.role_table)
        layout.addWidget(self.save_mapping_button)
        layout.addLayout(actions)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def direct_deposit(self):
        run = self._selected_run()
        if run is None:
            self.notice.setText("Select an approved pay run first.")
            return
        dialog = DirectDepositDialog(self.window.workspace, run, self)
        if dialog.exec() == QDialog.Accepted:
            self.notice.setText(dialog.told)

    def reverse_selected(self):
        from datetime import date
        from aera.ui import payroll_actions
        run = self._selected_run()
        if run is None:
            self.notice.setText("Select a pay run first.")
            return
        if QMessageBox.question(self, "Reverse pay run", f"Reverse {run.run_id} dated today?") != QMessageBox.Yes:
            return
        try:
            payroll_actions.reverse_run(self.window.workspace, run.run_id, date.today().isoformat(), "desktop")
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.refresh()
        self.notice.setText(f"Reversed {run.run_id}.")

    def pay_owed(self):
        from datetime import date
        from aera.ui import payroll_actions
        try:
            owed = [r for r in payroll_actions.liabilities(self.window.workspace) if r[2] > 0]
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        if not owed:
            self.notice.setText("Nothing is owed on the payroll accounts.")
            return
        labels = [f"{name}: {amount:.2f}" for _role, name, amount in owed]
        choice, ok = QInputDialog.getItem(self, "Pay what is owed", "Account:", labels, 0, False)
        if not ok:
            return
        role, _name, amount = owed[labels.index(choice)]
        text, ok = QInputDialog.getText(self, "Pay what is owed", "Amount:", text=f"{amount:.2f}")
        if not ok:
            return
        bank, ok = QInputDialog.getText(self, "Pay what is owed", "Paid from account:", text="Operating bank")
        if not ok:
            return
        try:
            payroll_actions.pay_liability(self.window.workspace, role, text, bank, date.today().isoformat())
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.notice.setText("Payment posted.")

    def new_run(self):
        from aera.ui.pay_run_dialog import PayRunDialog
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        from aera.ui.employees_page import saved_pay_rows
        dialog = PayRunDialog(self, lambda day: saved_pay_rows(self.window.workspace, day))
        while dialog.exec() == PayRunDialog.Accepted:  # reopen on a refusal so nothing typed is lost
            try:
                dialog.apply_states()
                run = services.create_pay_run(self.window.workspace, dialog.run_id.text(), dialog.pay_date.text(),
                                              dialog.preparer.text(), dialog.rows())
            except (ValueError, PermissionError) as error:
                QMessageBox.warning(self, "Pay run not saved", str(error))
                continue
            self.refresh()
            skipped = ", ".join(r.name for r in run.results if not r.suta_figured)
            self.notice.setText(f"Saved draft pay run {run.run_id}. A different person must approve it."
                                + (f" State unemployment was not figured for {skipped}: no rate entered."
                                   if skipped else ""))
            return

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
        self._refresh_roles()
        if self.window.workspace is None:
            self.accounts_note.setText("No company is open.")
        elif all(row["status"] == "unset" for row in self.role_table_rows):
            self.accounts_note.setText("This company has no payroll journal accounts saved yet, so "
                                       "posting to the ledger is refused until they are set.")
        elif any(row["status"] != "mapped" and row["status"] != "mapped [DEMO]" for row in self.role_table_rows):
            self.accounts_note.setText("Some payroll journal accounts are not set, so posting to the ledger "
                                       "is refused until every role has an account.")
        else:
            self.accounts_note.setText("")
        self._sync_buttons()

    def _refresh_roles(self):
        self.role_table_rows = services.payroll_role_rows(self.window.workspace)
        self.role_table.setRowCount(len(self.role_table_rows))
        for row, info in enumerate(self.role_table_rows):
            self.role_table.setItem(row, 0, QTableWidgetItem(info["label"]))
            self.role_table.setItem(row, 1, QTableWidgetItem(" or ".join(info["types"])))
            combo = QComboBox()
            combo.setAccessibleName(f"Account for {info['label']}")
            combo.addItem(UNSET, "")
            choices = services.payroll_account_choices(self.window.workspace, info["key"])
            for account_id, name in choices:
                combo.addItem(name, account_id)
            index = combo.findData(info["account_id"]) if info["account_id"] else 0
            combo.setCurrentIndex(max(index, 0))
            combo.setEnabled(self.window.workspace is not None and not self.window.workspace.demo)
            self.role_table.setCellWidget(row, 2, combo)
            self.role_table.setItem(row, 3, QTableWidgetItem(info["status"]))
        self.role_table.resizeColumnsToContents()
        self.role_table.setColumnWidth(2, max(self.role_table.columnWidth(2), 240))
        self.save_mapping_button.setEnabled(self.window.workspace is not None and not self.window.workspace.demo)

    def set_up_accounts(self):
        """Two choices: create the missing payroll accounts, or map existing accounts in the table."""
        choice, ok = QInputDialog.getItem(self, "Set up payroll accounts",
                                          "Choose how the payroll journal gets its accounts:",
                                          list(SETUP_CHOICES), 0, False)
        if not ok:
            return
        message = "Pick an account for each role in the table, then press Save mapping."
        if choice == SETUP_CHOICES[0]:
            try:
                created = services.create_payroll_accounts(self.window.workspace)
            except (PayrollAccountError, NativeEngineError, ValueError) as error:
                message = f"Accounts not created: {error}"
            else:
                prefix = "[DEMO] " if self.window.workspace.demo else ""
                message = (f"{prefix}Created {len(created)} payroll account(s); "
                           f"{len(self.role_table_rows) - len(created)} role(s) were already set.")
        self.refresh()
        self.notice.setText(message)

    def save_mapping(self):
        """Save each role whose picked account differs from the saved one. Changing or unsetting an
        existing mapping asks for a reason; the failure of one role does not hide the others."""
        problems = []
        saved = 0
        for row, info in enumerate(self.role_table_rows):
            combo = self.role_table.cellWidget(row, 2)
            picked = combo.currentData() or ""
            if picked == info["account_id"]:
                continue
            reason = ""
            if info["account_id"]:
                reason, ok = QInputDialog.getText(self, "Reason for change",
                                                  f"Why change the account for {info['label']}?")
                if not ok or not reason.strip():
                    problems.append(f"{info['label']}: no reason given, unchanged")
                    continue
            try:
                if picked:
                    services.set_payroll_account(self.window.workspace, info["key"], picked, reason)
                else:
                    services.clear_payroll_account(self.window.workspace, info["key"], reason)
            except (PayrollAccountError, ValueError) as error:
                problems.append(str(error))
            else:
                saved += 1
        message = f"Saved {saved} payroll role mapping(s)."
        if problems:
            message += " Not saved: " + "; ".join(problems)
        self.refresh()
        self.notice.setText(message)

    def _sync_buttons(self):
        run = self._selected_run()
        self.approve_button.setEnabled(run is not None and run.status == "draft")
        self.post_button.setEnabled(run is not None and run.status == "approved"
                                    and run.journal_status != POSTED)
        self.void_button.setEnabled(run is not None and run.status != "void")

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

    def void_selected(self):
        run = self._selected_run()
        if run is None:
            return
        reason, ok = QInputDialog.getText(self, "Void pay run", f"Why void {run.run_id}?")
        if not ok:
            return
        on, ok = QInputDialog.getText(self, "Void pay run", "Void date (YYYY-MM-DD):", text=date.today().isoformat())
        if not ok:
            return
        try:
            services.void_pay_run(self.window.workspace, run.run_id, reason, on, "desktop user")
        except (PayrollV1Error, ValueError, PermissionError) as error:
            self.notice.setText(f"Not voided: {error}. The run is unchanged.")
        except NativeEngineError as error:
            self.notice.setText(f"Not voided: the native engine failed ({error}). The run is unchanged.")
        else:
            self.notice.setText(f"Pay run {run.run_id} is void. If a tax return or deposit already included it, "
                                "correct that separately.")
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

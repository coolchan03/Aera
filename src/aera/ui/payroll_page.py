"""Pay runs screen: saved runs with their run status and journal status, Approve for a draft run, and
Post to ledger for an approved run. Figures and decisions come from aera.ui.services; this widget only
lays out the table, the actions and the notice.
"""
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QAbstractItemView)

from aera.engine import NativeEngineError
from aera.pay_stubs import PayStubError, StubLayout, render_stub_pdf
from aera.payroll_accounts import PayrollAccountError
from aera.payroll_posting import PENDING, POSTED
from aera.payroll_v1 import PayrollV1Error
from aera.ui import services

COLUMNS = ("Run", "Pay date", "Run status", "Journal status", "Native transaction")
ROLE_COLUMNS = ("Payroll role", "Needs account type", "Account", "Status")
SETUP_CHOICES = ("Create missing accounts", "Map existing accounts")
UNSET = "(unset)"
# Letter-size page geometry for the stub PDFs. Nothing here claims printer or check-stock alignment.
STUB_LAYOUT = StubLayout(page_width=Decimal("612"), page_height=Decimal("792"), left=Decimal("54"),
                         top=Decimal("720"), line_height=Decimal("16"), font_size=Decimal("11"))
DEFAULT_CHECK_TEXT = "not issued"


def _safe_name(text):
    """File-name-safe text: ASCII letters, digits, dash and underscore only."""
    cleaned = "".join(ch if (ch.isascii() and (ch.isalnum() or ch in "-_")) else "_" for ch in str(text))
    return cleaned.strip("_")[:80] or "x"


def _stub_date(value, label):
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise PayStubError(f"{label} must be YYYY-MM-DD. Nothing was saved.") from None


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
        self.stubs_button = QPushButton("Save pay stubs...")
        self.stubs_button.clicked.connect(self.save_stubs_selected)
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
        actions.addWidget(self.approve_button)
        actions.addWidget(self.post_button)
        actions.addWidget(self.stubs_button)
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
            combo.addItem(UNSET, "")
            choices = services.payroll_account_choices(self.window.workspace, info["key"])
            for account_id, name in choices:
                combo.addItem(name, account_id)
            index = combo.findData(info["account_id"]) if info["account_id"] else 0
            combo.setCurrentIndex(max(index, 0))
            combo.setEnabled(self.window.workspace is not None and not self.window.workspace.demo)
            self.role_table.setCellWidget(row, 2, combo)
            self.role_table.setItem(row, 3, QTableWidgetItem(info["status"]))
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
        self.stubs_button.setEnabled(run is not None and run.status == "approved")

    def do_save_stubs(self, run_id, folder, period_start=None, period_end=None, check_numbers=None):
        """Write one stub PDF per employee result of one approved pay run into an existing folder.
        Returns the written paths, or None on a refusal (nothing is written on refusal).
        The saved run has no pay period, so without period dates the stub shows the pay date as a
        single-day period. Without a check number the stub shows 'not issued'.
        """
        run = next((item for item in self._runs() if item.run_id == run_id), None)
        if run is None:
            self.notice.setText("No saved pay run with that id. Nothing was saved.")
            return None
        if not run.results:
            self.notice.setText("This pay run has no employee results. Nothing was saved.")
            return None
        text = str(folder or "").strip()
        folder_path = Path(text) if text else None
        if folder_path is None or not folder_path.is_dir():
            self.notice.setText("Choose an existing folder for the pay stubs. Nothing was saved.")
            return None
        try:
            start = _stub_date(period_start, "Pay period start") or run.pay_date
            end = _stub_date(period_end, "Pay period end") or start
        except PayStubError as error:
            self.notice.setText(str(error))
            return None
        notes = []
        if period_start in (None, "") and period_end in (None, ""):
            notes.append("The pay period is shown as the pay date because the saved run has no pay period.")
        mapping = check_numbers if isinstance(check_numbers, dict) else {}
        rendered = []
        used_names = set()
        for result in run.results:
            number = mapping.get(result.employee_id, DEFAULT_CHECK_TEXT)
            number = " ".join(str(number).split()) or DEFAULT_CHECK_TEXT
            try:
                pdf = render_stub_pdf(result, run, (start, end), number, STUB_LAYOUT)
            except (PayStubError, UnicodeEncodeError, ValueError) as error:
                self.notice.setText(f"Pay stubs not saved: {error}. Nothing was saved.")
                return None
            base = f"{_safe_name(run.run_id)}-{_safe_name(result.employee_id)}-stub"
            name = base
            suffix = 2
            while name.casefold() in used_names:
                name = f"{base}-{suffix}"
                suffix += 1
            used_names.add(name.casefold())
            target = folder_path / f"{name}.pdf"
            try:
                target.parent.resolve().relative_to(folder_path.resolve())
            except ValueError:
                self.notice.setText("A stub file name leaves the chosen folder. Nothing was saved.")
                return None
            rendered.append((target, pdf))
        written = []
        for target, pdf in rendered:
            try:
                target.write_bytes(pdf)
            except OSError as error:
                self.notice.setText(f"Saved {len(written)} of {len(rendered)} pay stubs, then failed: {error}.")
                return written
            written.append(str(target))
        message = f"Saved {len(written)} pay stub PDF(s) to {folder_path}."
        if notes:
            message += " " + " ".join(notes)
        if any(result.employee_id not in mapping for result in run.results):
            message += f" Check number shows '{DEFAULT_CHECK_TEXT}' where none was given."
        self.notice.setText(message)
        return written

    def save_stubs_selected(self):
        run = self._selected_run()
        if run is None:
            self.notice.setText("Select a pay run first. Nothing was saved.")
            return
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder for pay stub PDFs")
        if not folder:
            return
        self.do_save_stubs(run.run_id, folder)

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

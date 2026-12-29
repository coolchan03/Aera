"""Saved employees, reused when a pay run is entered. No taxpayer numbers are kept here."""
from PySide6.QtWidgets import QInputDialog, QMessageBox, QPushButton

from aera.ui import services
from aera.ui.worksheet_logic import FIELDS, SAMPLE_ROWS, EmployeesSheet, EmployerRatesSheet, OpeningPayrollSheet, DelawareDepositsSheet, PayoffSheet, PeriodLockSheet, ExchangeSheet, LoanApprovalSheet, saved_pay_rows  # noqa: F401 (re-exported)
from aera.ui.worksheets import WorksheetPage


class EmployeesPage(WorksheetPage):
    logic = EmployeesSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

    def add(self, name, values):
        super().add(name, list(values) + [""] * (len(FIELDS) - len(values)))

    def save(self):
        try:
            services.require(self.window.workspace, "payroll")
        except PermissionError as error:
            self.notice.setText(str(error))
            return False
        return super().save()

    def refresh(self):
        try:
            if self.window.workspace is not None:
                services.require(self.window.workspace, "payroll")
        except PermissionError as error:
            self.notice.setText(str(error))
            return
        super().refresh()



class EmployerRatesPage(EmployeesPage):
    """Dated employer rates, with the same payroll permission as the employee list."""
    logic = EmployerRatesSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

    def add(self, name, values):
        WorksheetPage.add(self, name, values)


class OpeningPayrollPage(EmployerRatesPage):
    logic = OpeningPayrollSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class PayoffPage(EmployerRatesPage):
    logic = PayoffSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class LoanApprovalPage(EmployerRatesPage):
    logic = LoanApprovalSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class ExchangePage(EmployerRatesPage):
    logic = ExchangeSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers


class PeriodLockPage(EmployerRatesPage):
    logic = PeriodLockSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lock_button = QPushButton("Lock this period...")
        self.lock_button.clicked.connect(self._on_lock)
        self.layout().addWidget(self.lock_button)
        self.reopen_button = QPushButton("Reopen (administrator)...")
        self.reopen_button.clicked.connect(self._on_reopen)
        self.layout().addWidget(self.reopen_button)

    def _on_reopen(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        reason, ok = QInputDialog.getText(self, "Reopen", "Why is the period being reopened?")
        if ok:
            table = self.grids["lock"]
            rows = [[table.item(r, 0).text() if table.item(r, 0) else ""] for r in range(table.rowCount())]
            self.do_reopen({"lock": rows}, reason)

    def do_reopen(self, data, reason):
        try:
            through = self.logic(self.window.workspace).reopen(data, reason)
        except (ValueError, PermissionError, RuntimeError) as error:
            self.notice.setText(str(error))
            return
        self.notice.setText(f"Now locked through {through.isoformat()}." if through else "The lock was removed.")

    def _on_lock(self):
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open. Nothing was locked.")
            return
        rows = [[table.item(r, c).text() if table.item(r, c) else "" for c in range(table.columnCount())]
                for table in (self.grids["lock"],) for r in range(table.rowCount())]
        answer = QMessageBox.question(self, "Lock period",
                                      "Entries on or before this date can no longer be added or changed. Lock it?")
        if answer == QMessageBox.Yes:
            self.do_lock({"lock": rows})

    def do_lock(self, data):
        try:
            through = self.logic(self.window.workspace).lock(data)
        except (ValueError, PermissionError, RuntimeError) as error:
            self.notice.setText(str(error))
            return
        self.notice.setText(f"Locked through {through.isoformat()}.")


class DelawareDepositsPage(EmployerRatesPage):
    logic = DelawareDepositsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

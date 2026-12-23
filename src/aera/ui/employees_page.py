"""Saved employees, reused when a pay run is entered. No taxpayer numbers are kept here."""
from aera.ui import services
from aera.ui.worksheet_logic import FIELDS, EmployeesSheet, saved_pay_rows  # noqa: F401 (re-exported)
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


SAMPLE_ROWS = [["E-1", "Test Employee", "TX", "single", "26", "2000.00"] + [""] * 7 + ["2.7"] + [""] * 20]

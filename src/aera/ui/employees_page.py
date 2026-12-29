"""Saved employees, reused when a pay run is entered. No taxpayer numbers are kept here."""
from aera.ui import services
from aera.ui.worksheet_logic import FIELDS, SAMPLE_ROWS, EmployeesSheet, EmployerRatesSheet, OpeningPayrollSheet, DelawareDepositsSheet, PayoffSheet, saved_pay_rows  # noqa: F401 (re-exported)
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


class DelawareDepositsPage(EmployerRatesPage):
    logic = DelawareDepositsSheet
    group, title, hint = logic.group, logic.title, logic.hint
    tables, result_headers = logic.tables, logic.result_headers

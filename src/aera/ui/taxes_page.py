"""Taxes screen: employer payroll tax ESTIMATE from the draft tax table, plus state unemployment return
worksheets for Texas and Mississippi built from approved pay runs.

Every estimate line comes from aera.tax_estimate; values the table marks missing are listed as missing, never
as zero. Wages for the estimate are typed in and are not read from the company file. The return worksheets
come from aera.state_returns and are worksheets only, not e-file formats.
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import state_returns
from aera.storage import CompanyStore
from aera.tax_estimate import ESTIMATE_LABEL, TaxEstimateError
from aera.ui import services

BANNER = "ESTIMATE, NOT FOR FILING. Draft tax table; not verified for filing."
SIGN_NOTE = ("Sign: each estimated amount is a positive employer tax cost (an expense). In a tax-basis "
             "presentation the same amounts reduce income as negative adjustments.")
COLUMNS = ("Line", "Estimated amount", "Taxable wages", "Table sources")
RETURNS_BANNER = ("STATE UNEMPLOYMENT RETURN WORKSHEETS - NOT AN E-FILE. Built from approved pay runs for "
                  "Texas and Mississippi. Verify every figure with the agency before filing. Employee Social "
                  "Security numbers are not stored in Aera.")
RETURN_COLUMNS = ("Line", "Value")


def _result_table(headers, name):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.setAccessibleName(name)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


class TaxesPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Taxes: employer payroll tax estimate</h2>")
        self.banner = QLabel(f"<b>{BANNER}</b>")
        self.banner.setWordWrap(True)
        self.year = QLineEdit(str(services.default_tax_year()))
        self.year.setMaximumWidth(90)
        self.wages = QLineEdit()
        self.wages.setPlaceholderText("Wages per employee, comma-separated, e.g. 50000, 12000.50")
        self.estimate_button = QPushButton("Estimate")
        self.estimate_button.clicked.connect(self.estimate)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.missing = QLabel()
        self.missing.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        inputs = QHBoxLayout()
        for label, widget in (("Tax year", self.year), ("Wages", self.wages)):
            inputs.addWidget(QLabel(label))
            inputs.addWidget(widget)
        inputs.addWidget(self.estimate_button)

        # State unemployment return worksheets (Texas, Mississippi and Delaware).
        self.returns_heading = QLabel("<h2>State unemployment return worksheets</h2>")
        self.returns_banner = QLabel(f"<b>{RETURNS_BANNER}</b>")
        self.returns_banner.setWordWrap(True)
        self.returns_state = QComboBox()
        self.returns_state.addItem("Texas - TWC Form C-3", "TX")
        self.returns_state.addItem("Mississippi - MDES Form UI-2/UI-3", "MS")
        self.returns_state.addItem("Delaware - Form UC-8/UC-8A", "DE")
        from aera import state_unemployment
        for code in sorted(state_unemployment.TABLE):
            if code not in ("TX", "MS", "DE"):
                self.returns_state.addItem(f"{code} - worksheet to copy onto the state's return", code)
        self.returns_state.setAccessibleName("Unemployment return state")
        self.returns_state.currentIndexChanged.connect(lambda _i: self._return_state_changed())
        self.returns_quarter = QComboBox()
        for number in range(1, 5):
            self.returns_quarter.addItem(f"Quarter {number}", number)
        self.returns_quarter.setCurrentIndex(services.last_completed_quarter()[1] - 1)
        self.returns_quarter.setAccessibleName("Unemployment return quarter")
        self.returns_year = QLineEdit(str(services.last_completed_quarter()[0]))
        self.returns_year.setMaximumWidth(90)
        self.returns_year.setAccessibleName("Unemployment return tax year")
        self.returns_rate = QLineEdit()
        self.returns_rate.setPlaceholderText("Employer UI rate %, e.g. 2.70")
        self.returns_rate.setAccessibleName("Employer UI contribution rate percent")
        self.returns_training = QLineEdit()
        self.returns_training.setPlaceholderText("MS training rate % (enter 0 if none)")
        self.returns_training.setAccessibleName("Mississippi training contribution rate percent")
        self.returns_credit, self.returns_interest, self.returns_penalty = QLineEdit(), QLineEdit(), QLineEdit()
        for box, name in ((self.returns_credit, "Delaware approved credit"), (self.returns_interest, "Delaware interest"),
                          (self.returns_penalty, "Delaware penalty")):
            box.setAccessibleName(name)
            box.setMaximumWidth(100)
        self.returns_zero = QCheckBox("Report with no covered wages")
        self.build_return_button = QPushButton("Build return")
        self.build_return_button.clicked.connect(lambda _c=False: self.build_return())
        self.save_return_button = QPushButton("Save return PDF...")
        self.save_return_button.clicked.connect(lambda _c=False: self.save_return_pdf())
        self.returns_table = _result_table(RETURN_COLUMNS, "State unemployment return lines")
        self.returns_employees = _result_table(
            ("Employee ID", "Employee name", "UI wages this quarter", "Wages in earlier quarters",
             "Taxable wages", "Wages over the base"), "State unemployment employee wages")
        self.returns_notice = QLabel()
        self.returns_notice.setWordWrap(True)
        self._return_result = None

        return_top = QHBoxLayout()
        for caption, widget in (("State", self.returns_state), ("Quarter", self.returns_quarter),
                                ("Tax year", self.returns_year)):
            label = QLabel(caption)
            label.setBuddy(widget)
            return_top.addWidget(label)
            return_top.addWidget(widget)
        return_top.addStretch(1)
        return_rates = QHBoxLayout()
        for caption, widget in (("Employer UI rate %", self.returns_rate),
                                ("Training rate % (MS)", self.returns_training)):
            label = QLabel(caption)
            label.setBuddy(widget)
            return_rates.addWidget(label)
            return_rates.addWidget(widget)
        return_rates.addWidget(self.build_return_button)
        return_rates.addWidget(self.save_return_button)
        return_rates.addStretch(1)
        return_delaware = QHBoxLayout()
        for caption, widget in (("DE credit", self.returns_credit), ("DE interest", self.returns_interest),
                                ("DE penalty", self.returns_penalty)):
            label = QLabel(caption)
            label.setBuddy(widget)
            return_delaware.addWidget(label)
            return_delaware.addWidget(widget)
        return_delaware.addWidget(self.returns_zero)
        return_delaware.addStretch(1)

        estimate_panel = QWidget()
        estimate_layout = QVBoxLayout(estimate_panel)
        estimate_layout.addWidget(self.heading)
        estimate_layout.addWidget(self.banner)
        estimate_layout.addLayout(inputs)
        estimate_layout.addWidget(self.table, 1)
        estimate_layout.addWidget(QLabel(SIGN_NOTE))
        estimate_layout.addWidget(self.missing)
        estimate_layout.addWidget(self.notice)

        returns_panel = QWidget()
        returns_layout = QVBoxLayout(returns_panel)
        returns_layout.addWidget(self.returns_heading)
        returns_layout.addWidget(self.returns_banner)
        returns_layout.addLayout(return_top)
        returns_layout.addLayout(return_rates)
        returns_layout.addLayout(return_delaware)
        returns_layout.addWidget(self.returns_table, 3)
        returns_layout.addWidget(self.returns_employees, 2)
        returns_layout.addWidget(self.returns_notice)

        self.sections = QTabWidget()
        self.sections.setAccessibleName("Taxes sections")
        self.sections.addTab(estimate_panel, "Payroll tax estimate")
        self.sections.addTab(returns_panel, "State unemployment returns")
        layout = QVBoxLayout(self)
        layout.addWidget(self.sections)
        self.notice.setText("Enter a tax year and wages, then press Estimate. Nothing is estimated until then.")
        self.returns_notice.setText("Choose a state, quarter and year, enter the employer rate, then press "
                                    "Build return. Nothing is built until then.")
        self._return_state_changed()

    def _return_state_changed(self):
        is_ms = self.returns_state.currentData() == "MS"
        self.returns_training.setEnabled(is_ms)
        self.returns_training.setToolTip("" if is_ms else "Only Mississippi has a separate training rate.")
        is_de = self.returns_state.currentData() == "DE"
        for box in (self.returns_credit, self.returns_interest, self.returns_penalty):
            box.setEnabled(is_de)

    def estimate(self):
        self.table.setRowCount(0)
        self.missing.setText("")
        try:
            year = int(self.year.text().strip())
        except ValueError:
            self.notice.setText("Tax year must be a whole number such as 2026.")
            return
        try:
            result = services.tax_estimate(year, self.wages.text())
        except TaxEstimateError as error:
            self.notice.setText(f"No estimate: {error}")
            return
        self.notice.setText(f"Table status: {result['table_status']}. Estimate shown for tax year {year}.")
        for line in result["lines"]:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (f"{ESTIMATE_LABEL}: {line['label'].split(': ', 1)[-1]}", line["amount"],
                      line["taxable_wages"], ", ".join(line["sources"]))
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()
        if result["not_estimated"]:
            parts = [f"{item['key']}: {item['reason']}" for item in result["not_estimated"]]
            self.missing.setText("Missing, not estimated (not zero): " + "; ".join(parts))
        else:
            self.missing.setText("")

    def build_return(self):
        """Build and show the TX, MS or DE unemployment return worksheet. Returns the result, or None with the
        reason in returns_notice."""
        self.returns_table.setRowCount(0)
        self.returns_employees.setRowCount(0)
        self._return_result = None
        workspace = self.window.workspace
        if workspace is None:
            self.returns_notice.setText("No return: No company is open.")
            return None
        try:
            services.require(workspace, "payroll")
        except (PermissionError, ValueError) as error:
            self.returns_notice.setText(f"No return: {error}")
            return None
        try:
            year = int(self.returns_year.text().strip())
        except ValueError:
            self.returns_notice.setText("No return: Tax year must be a whole number such as 2026.")
            return None
        state = self.returns_state.currentData()
        try:
            from aera.ui.worksheet_logic import runs_with_openings
            runs = runs_with_openings(workspace)
            result = state_returns.build_return(
                runs, state, year, self.returns_quarter.currentData(), self.returns_rate.text(),
                self.returns_training.text() if state == "MS" else None, zero_wages=self.returns_zero.isChecked(),
                **({"credit": self.returns_credit.text(), "interest": self.returns_interest.text(),
                    "penalty": self.returns_penalty.text()} if state == "DE" else {}))
        except (state_returns.StateReturnError, ValueError) as error:
            self.returns_notice.setText(f"No return: {error}")
            return None
        for row, (label, value) in enumerate(state_returns.worksheet_lines(result)):
            self.returns_table.insertRow(row)
            self.returns_table.setItem(row, 0, QTableWidgetItem(label))
            cell = QTableWidgetItem(value)
            cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.returns_table.setItem(row, 1, cell)
        self.returns_employees.setHorizontalHeaderLabels(list(state_returns.employee_headers(result)))
        for row, employee in enumerate(result.employees):
            self.returns_employees.insertRow(row)
            values = state_returns.employee_row(employee)
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column >= 2:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.returns_employees.setItem(row, column, cell)
        self.returns_table.resizeColumnsToContents()
        self.returns_employees.resizeColumnsToContents()
        self._return_result = result
        check = ("Reconciles with payroll SUTA." if result.reconciled else
                 f"Does not reconcile with payroll SUTA; difference {state_returns.signed_money(result.payroll_difference)}.")
        notice = (f"{result.form_short} {result.period_label} worksheet. Total due "
                  f"{state_returns.money(result.total_due)}. {check} Not an e-file.")
        if result.warnings:
            notice += " Read the Check before filing rows."
        self.returns_notice.setText(notice)
        return result

    def _write_return(self, result, path):
        workspace = self.window.workspace
        try:
            data = state_returns.pdf_bytes(result, company_name=workspace.name if workspace is not None else "")
        except (state_returns.StateReturnError, ValueError, OSError) as error:
            self.returns_notice.setText(f"No file was written: {error}")
            return False
        try:
            Path(path).write_bytes(data)
        except OSError as error:
            self.returns_notice.setText(f"No file was written: {error}")
            return False
        self.returns_notice.setText(f"Saved {path}. The file contains wage figures; check every figure before filing.")
        return True

    def save_return_to(self, path):
        result = self.build_return()
        if result is None:
            return False
        return self._write_return(result, path)

    def save_return_pdf(self):
        result = self.build_return()
        if result is None:
            return
        name = f"{result.form_short}-{result.year}-Q{result.quarter}-worksheet.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Save unemployment return worksheet", name, "PDF (*.pdf)")
        if path:
            self._write_return(result, path)

"""State tax payments screen: payroll totals, typed payment details, sales tax reference and local lines.

Only adds amounts stored in saved pay-run results. No tax rules are applied and no tax form is
produced. Payment details (agency, website, phone, account reference, notes and source) come from
the user and are saved in the company file's state_tax_pay record group.

The state sales tax reference shows researched state-level rates from official state tax agency
pages checked 2026-12-19. The rates are a reference only and are not applied to invoices. Local
sales tax lines (city, county or other locality) are typed by the user with a rate and a source
and are saved in the state_sales_tax record group. They are not applied to invoices either.
"""
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import report_footnotes, state_payroll_taxes
from aera.state_sales_tax_rates import LOCAL_LABELS
from aera.state_tax_report import (StateTaxReportError, all_sales_tax_references, local_sales_taxes,
                                   payment_info, payment_report, remove_local_sales_tax, remove_state_info,
                                   report_csv, save_local_sales_tax, save_state_info, sales_tax_reference)
from aera.storage import CompanyStore

COLUMNS = ("State", "Quarter", "Employees", "Gross wages", "State income tax withheld")
INFO_COLUMNS = ("State", "Agency", "Payment website", "Phone", "Account reference", "Notes", "Source")
LOCAL_COLUMNS = ("State", "Locality", "Rate percent", "Source", "Notes")
STATUS = ("Reads saved pay runs and adds the amounts already saved in each run. Saved pay runs "
          "withhold state income tax only for sourced 2026 states (IL, KY, MS, NC, PA); the nine "
          "confirmed no-wage-tax states withhold zero; other states are refused when a run is made. "
          "Saved pay runs do not calculate state unemployment tax, PFML/SDI or workers comp. "
          "The 2026 state payroll tax section below estimates those costs from researched rates and "
          "rates you type. No tax form is produced.")
PAYROLL_NOTE = ("Researched 2026 state rates from official state agency pages checked 2026-12-20. "
                "SUTA default rates are published new-employer rates; industry-rated states and "
                "Washington need the rate from your notice. PFML/SDI and workers comp depend on "
                "your employer size, wage caps and insurance policy. Estimates only: not saved, "
                "not posted and not a tax filing.")
PAYROLL_COLUMNS = ("Employee", "Annual wages", "SUTA tax", "Leave/PFML employee",
                   "Leave/PFML employer", "Workers comp", "Employer total")
INFO_FIELDS = (("agency", "Agency name", "required"),
               ("pay_url", "Payment website", "optional, starts with https://"),
               ("phone", "Phone", "optional"),
               ("account_ref", "Account reference", "optional"),
               ("notes", "Notes", "optional"),
               ("source", "Source of the details", "required, for example the agency page you read"))
SALES_NOTE = ("Researched from official state tax agency pages checked 2026-12-19. Reference only: "
              "these rates are not applied to invoices and may change.")
LOCAL_NOTE = ("Local sales tax lines are typed by you and need a source. They are saved in this "
              "company and are not applied to invoices.")


class StateTaxPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.report = None
        self.infos = {}
        self.locals = []
        self.sales_reference = None
        self.heading = QLabel("<h2>State tax payments</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.year = QLineEdit(str(date.today().year))
        self.year.setPlaceholderText("YYYY")
        self.run_button = QPushButton("Run worksheet")
        self.run_button.clicked.connect(self._on_run)
        self.export_button = QPushButton("Export CSV...")
        self.export_button.clicked.connect(self._on_export)
        row = QHBoxLayout()
        row.addWidget(QLabel("Year"))
        row.addWidget(self.year)
        row.addWidget(self.run_button)
        row.addWidget(self.export_button)
        row.addStretch(1)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.totals = QLabel()
        self.totals.setWordWrap(True)
        self.info_table = QTableWidget(0, len(INFO_COLUMNS))
        self.info_table.setHorizontalHeaderLabels(list(INFO_COLUMNS))
        self.info_table.horizontalHeader().setStretchLastSection(True)
        self.info_table.verticalHeader().setVisible(False)
        self.info_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.info_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.info_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.info_table.cellClicked.connect(self._on_pick_info)
        form = QFormLayout()
        self.state = QComboBox()
        self.state.setEditable(True)
        self.fields = {}
        for key, label, hint in INFO_FIELDS:
            edit = QLineEdit()
            edit.setPlaceholderText(hint)
            self.fields[key] = edit
            if key == "agency":
                form.addRow("State", self.state)
            form.addRow(label, edit)
        info_row = QHBoxLayout()
        self.save_button = QPushButton("Save payment details")
        self.save_button.clicked.connect(self._on_save_info)
        self.remove_button = QPushButton("Remove payment details")
        self.remove_button.clicked.connect(self._on_remove_info)
        info_row.addWidget(self.save_button)
        info_row.addWidget(self.remove_button)
        info_row.addStretch(1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        # State sales tax reference (researched, not applied).
        self.sales_heading = QLabel("<h3>State sales tax reference (researched, not applied)</h3>")
        self.sales_note = QLabel(SALES_NOTE)
        self.sales_note.setWordWrap(True)
        self.sales_state = QComboBox()
        for ref in all_sales_tax_references():
            self.sales_state.addItem(f"{ref['code']} - {ref['name']}", ref["code"])
        self.sales_state.currentIndexChanged.connect(lambda _index: self._show_sales_current())
        self.sales_label = QLabel()
        self.sales_label.setWordWrap(True)
        self.sales_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        sales_row = QHBoxLayout()
        sales_row.addWidget(QLabel("State"))
        sales_row.addWidget(self.sales_state)
        sales_row.addStretch(1)

        # Local sales tax lines (typed by the user).
        self.local_heading = QLabel("<h3>Local sales tax rates (typed by you)</h3>")
        self.local_note = QLabel(LOCAL_NOTE)
        self.local_note.setWordWrap(True)
        self.local_table = QTableWidget(0, len(LOCAL_COLUMNS))
        self.local_table.setHorizontalHeaderLabels(list(LOCAL_COLUMNS))
        self.local_table.horizontalHeader().setStretchLastSection(True)
        self.local_table.verticalHeader().setVisible(False)
        self.local_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.local_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.local_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.local_table.cellClicked.connect(self._on_pick_local)
        local_form = QFormLayout()
        self.local_state = QComboBox()
        self.local_state.setEditable(True)
        for ref in all_sales_tax_references():
            self.local_state.addItem(ref["code"])
        self.local_state.setCurrentText("")
        self.local_fields = {}
        local_hints = (("locality", "Locality (city, county or other)", "required"),
                       ("rate_percent", "Rate percent", "required, for example 8.25"),
                       ("source", "Source", "required, for example the agency page you read"),
                       ("notes", "Notes", "optional"))
        for key, label, hint in local_hints:
            edit = QLineEdit()
            edit.setPlaceholderText(hint)
            self.local_fields[key] = edit
            if key == "locality":
                local_form.addRow("State", self.local_state)
            local_form.addRow(label, edit)
        local_row = QHBoxLayout()
        self.save_local_button = QPushButton("Save local sales tax")
        self.save_local_button.clicked.connect(self._on_save_local)
        self.remove_local_button = QPushButton("Remove local sales tax")
        self.remove_local_button.clicked.connect(self._on_remove_local)
        local_row.addWidget(self.save_local_button)
        local_row.addWidget(self.remove_local_button)
        local_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.table)
        layout.addWidget(self.totals)
        layout.addWidget(QLabel("Payment details saved in this company (typed by you)"))
        layout.addWidget(self.info_table)
        layout.addLayout(form)
        layout.addLayout(info_row)
        layout.addWidget(self.sales_heading)
        layout.addWidget(self.sales_note)
        layout.addLayout(sales_row)
        layout.addWidget(self.sales_label)
        layout.addWidget(self.local_heading)
        layout.addWidget(self.local_note)
        layout.addWidget(self.local_table)
        layout.addLayout(local_form)
        layout.addLayout(local_row)

        # State payroll tax reference (2026) and employer-cost estimate.
        self.payroll_heading = QLabel("<h3>State payroll taxes: SUTA, PFML/SDI, workers comp and state W-4 forms (2026)</h3>")
        self.payroll_heading.setWordWrap(True)
        self.payroll_note = QLabel(PAYROLL_NOTE)
        self.payroll_note.setWordWrap(True)
        self.payroll_state = QComboBox()
        for ref in state_payroll_taxes.references():
            self.payroll_state.addItem(f"{ref['code']} - {ref['name']}", ref["code"])
        self.payroll_state.currentIndexChanged.connect(lambda _index: self._show_payroll_current())
        self.payroll_label = QLabel()
        self.payroll_label.setWordWrap(True)
        self.payroll_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        payroll_pick = QHBoxLayout()
        payroll_pick.addWidget(QLabel("State"))
        payroll_pick.addWidget(self.payroll_state)
        payroll_pick.addStretch(1)
        payroll_form = QFormLayout()
        self.payroll_employee = QLineEdit("E-1")
        self.payroll_employee.setPlaceholderText("Employee id")
        self.payroll_wages = QLineEdit()
        self.payroll_wages.setPlaceholderText("Annual wages for 2026, for example 60000")
        self.payroll_suta_rate = QLineEdit()
        self.payroll_suta_rate.setPlaceholderText("Optional: SUTA percent from your rate notice")
        self.payroll_construction = QCheckBox("Construction employer (use the construction new-employer rate)")
        self.payroll_size = QComboBox()
        self.payroll_size.addItem("Standard employer", "standard")
        self.payroll_size.addItem("Small employer (state small-employer rule)", "small")
        self.payroll_size.addItem("Exempt from employer share", "exempt")
        self.payroll_wc_rate = QLineEdit()
        self.payroll_wc_rate.setPlaceholderText("Optional: workers comp rate in dollars per $100 of payroll")
        payroll_form.addRow("Employee id", self.payroll_employee)
        payroll_form.addRow("Annual wages", self.payroll_wages)
        payroll_form.addRow("SUTA rate % override", self.payroll_suta_rate)
        payroll_form.addRow("Employer type", self.payroll_construction)
        payroll_form.addRow("Employer size", self.payroll_size)
        payroll_form.addRow("Workers comp rate per $100", self.payroll_wc_rate)
        payroll_row = QHBoxLayout()
        self.payroll_calc_button = QPushButton("Calculate employer cost")
        self.payroll_calc_button.clicked.connect(lambda _checked=False: self.do_calculate_payroll())
        self.payroll_export_button = QPushButton("Export 2026 state payroll reference CSV...")
        self.payroll_export_button.clicked.connect(self._on_export_payroll_reference)
        self.payroll_estimate_button = QPushButton("Save estimate CSV...")
        self.payroll_estimate_button.clicked.connect(self._on_export_payroll_estimate)
        payroll_row.addWidget(self.payroll_calc_button)
        payroll_row.addWidget(self.payroll_export_button)
        payroll_row.addWidget(self.payroll_estimate_button)
        payroll_row.addStretch(1)
        self.payroll_table = QTableWidget(0, len(PAYROLL_COLUMNS))
        self.payroll_table.setHorizontalHeaderLabels(list(PAYROLL_COLUMNS))
        self.payroll_table.horizontalHeader().setStretchLastSection(True)
        self.payroll_table.verticalHeader().setVisible(False)
        self.payroll_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.payroll_totals = QLabel()
        self.payroll_totals.setWordWrap(True)
        layout.addWidget(self.payroll_heading)
        layout.addWidget(self.payroll_note)
        layout.addLayout(payroll_pick)
        layout.addWidget(self.payroll_label)
        layout.addLayout(payroll_form)
        layout.addLayout(payroll_row)
        layout.addWidget(self.payroll_table)
        layout.addWidget(self.payroll_totals)
        self.payroll_estimate = None
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def refresh(self):
        self.table.setRowCount(0)
        self.totals.setText("")
        self.report = None
        self.info_table.setRowCount(0)
        self.infos = {}
        self.local_table.setRowCount(0)
        self.locals = []
        self._show_sales_current()
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        self.notice.setText("")
        try:
            self.infos = payment_info(CompanyStore(ws.path))
        except StateTaxReportError as error:
            self.notice.setText(str(error))
            return
        self._fill_info_table()
        try:
            self.locals = local_sales_taxes(CompanyStore(ws.path))
        except StateTaxReportError as error:
            self.notice.setText(str(error))
            return
        self._fill_local_table()

    def _fill_info_table(self):
        self.info_table.setRowCount(0)
        for code in sorted(self.infos):
            info = self.infos[code]
            index = self.info_table.rowCount()
            self.info_table.insertRow(index)
            values = (code, info["agency"], info["pay_url"], info["phone"], info["account_ref"],
                      info["notes"], info["source"])
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.UserRole, code)
                self.info_table.setItem(index, column, cell)
        self.info_table.resizeColumnsToContents()

    def _fill_local_table(self):
        self.local_table.setRowCount(0)
        for entry in self.locals:
            index = self.local_table.rowCount()
            self.local_table.insertRow(index)
            values = (entry["state"], entry["locality"], entry["rate_percent"], entry["source"],
                      entry["notes"])
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.UserRole, (entry["state"], entry["locality"]))
                self.local_table.setItem(index, column, cell)
        self.local_table.resizeColumnsToContents()

    def sales_text(self, code):
        ref = sales_tax_reference(code)
        if ref is None:
            return "Choose a state to see the researched reference rate."
        rate = ("No general statewide sales tax" if ref["rate_percent"] is None
                else f"{ref['rate_percent']}% ({ref['rate_kind']})")
        lines = [f"{ref['name']} ({ref['code']})", f"State rate: {rate}",
                 f"Local tax: {LOCAL_LABELS[ref['local_tax']]}",
                 f"Agency: {ref['agency']}", f"Source: {ref['url']} (checked {ref['checked']})"]
        if ref["note"]:
            lines.append(f"Note: {ref['note']}")
        lines.append("Reference only: this rate is not applied to invoices.")
        return "\n".join(lines)

    def show_sales_reference(self, code):
        """Select a state in the reference combo and show its researched row. Returns the row or None."""
        wanted = str(code or "").strip().upper()
        index = self.sales_state.findData(wanted)
        if index < 0:
            self.sales_reference = None
            self.sales_label.setText("Choose a state to see the researched reference rate.")
            return None
        self.sales_state.setCurrentIndex(index)
        return self.sales_reference

    def _show_sales_current(self):
        code = self.sales_state.currentData()
        self.sales_reference = sales_tax_reference(code)
        self.sales_label.setText(self.sales_text(code))

    def payroll_text(self, code):
        ref = state_payroll_taxes.reference(code)
        if ref is None:
            return "Choose a state to see the researched 2026 payroll tax reference."
        if ref["suta_new_rate"] is None:
            suta = f"New-employer rate: no single published rate. {ref['suta_note']}"
        else:
            suta = f"New-employer rate: {ref['suta_new_rate']}%"
            if ref["suta_construction_rate"] is not None:
                suta += f" (construction {ref['suta_construction_rate']}%)"
        lines = [f"{ref['name']} ({ref['code']}) - 2026 state payroll tax reference",
                 f"SUTA taxable wage base: ${ref['suta_wage_base']:,}", suta]
        if ref["suta_range"]:
            lines.append(f"SUTA rate range: {ref['suta_range']}")
        lines += [f"SUTA agency: {ref['suta_agency']}", f"State employee withholding form: {ref['w4_form']}",
                  f"Leave / disability: {ref['leave_label']}"]
        for program in ref["programs"]:
            cap = ("no wage cap" if program["wage_cap"] is None
                   else f"wage cap ${program['wage_cap']:,}")
            if program["employee_cap_annual"] is not None:
                cap += f", employee annual max ${program['employee_cap_annual']:,}"
            lines.append(f"- {program['name']}: employee {program['employee_rate']}%, "
                         f"employer {program['employer_rate']}%, {cap}. {program['note']}")
        if ref["leave_note"]:
            lines.append(f"Leave note: {ref['leave_note']}")
        lines += [f"Workers comp: {ref['wc_label']}. {ref['wc_note']}",
                  f"Workers comp agency: {ref['wc_agency']}",
                  "Workers comp premium: type the rate per $100 from your policy; no rate is built in.",
                  f"Sources: SUTA {ref['suta_url']} | W-4 {ref['w4_url']} | Workers comp {ref['wc_url']}",
                  f"Checked {ref['checked']}. Reference only: check your rate notice and policy."]
        return "\n".join(lines)

    def show_payroll_reference(self, code):
        """Select a state in the payroll combo and show its 2026 reference row. Returns the row or None."""
        wanted = str(code or "").strip().upper()
        index = self.payroll_state.findData(wanted)
        if index < 0:
            self.payroll_label.setText("Choose a state to see the researched 2026 payroll tax reference.")
            return None
        self.payroll_state.setCurrentIndex(index)
        return state_payroll_taxes.reference(wanted)

    def _show_payroll_current(self):
        code = self.payroll_state.currentData()
        self.payroll_label.setText(self.payroll_text(code))

    def do_calculate_payroll(self, employee_id=None, wages=None, state=None, suta_rate=None,
                             construction=None, employer_size=None, wc_rate=None):
        """Estimate one employee's SUTA, leave/PFML and workers comp for 2026. Nothing is saved."""
        code = (state if state is not None else self.payroll_state.currentData()) or ""
        employee = (employee_id if employee_id is not None else self.payroll_employee.text()).strip()
        amount = (wages if wages is not None else self.payroll_wages.text()).strip()
        suta = (suta_rate if suta_rate is not None else self.payroll_suta_rate.text()).strip()
        build = bool(construction) if construction is not None else self.payroll_construction.isChecked()
        size = employer_size if employer_size is not None else self.payroll_size.currentData()
        comp = (wc_rate if wc_rate is not None else self.payroll_wc_rate.text()).strip()
        try:
            estimate = state_payroll_taxes.estimate_costs(
                code, [{"employee_id": employee or "E-1", "wages": amount}],
                suta_rate=suta or None, construction=build, workers_comp_rate_per_100=comp or None,
                employer_size=size)
        except state_payroll_taxes.StatePayrollError as error:
            self.payroll_estimate = None
            self.payroll_table.setRowCount(0)
            self.payroll_totals.setText("")
            self.notice.setText(f"Not calculated: {error}")
            return None
        self.payroll_estimate = estimate
        self.payroll_table.setRowCount(0)
        for row in estimate["rows"]:
            index = self.payroll_table.rowCount()
            self.payroll_table.insertRow(index)
            values = (row["employee_id"], f"{row['wages']:.2f}", f"{row['suta_tax']:.2f}",
                      f"{row['leave_employee']:.2f}", f"{row['leave_employer']:.2f}",
                      f"{row['workers_comp']:.2f}", f"{row['employer_total']:.2f}")
            for column, value in enumerate(values):
                self.payroll_table.setItem(index, column, QTableWidgetItem(value))
        self.payroll_table.resizeColumnsToContents()
        totals = estimate["totals"]
        self.payroll_totals.setText(
            f"{estimate['name']} ({estimate['state']}) employer cost: SUTA {totals['suta_tax']:.2f}; "
            f"leave/PFML employer {totals['leave_employer']:.2f} and employee {totals['leave_employee']:.2f}; "
            f"workers comp {totals['workers_comp']:.2f}; employer total {totals['employer_total']:.2f}. "
            + " ".join(estimate["warnings"]))
        self.notice.setText("Estimate calculated. Nothing was saved or posted. " + estimate["limits"])
        return estimate

    def do_export_payroll_reference(self, path):
        try:
            Path(path).write_text(state_payroll_taxes.reference_csv(), encoding="utf-8", newline="")
        except OSError as error:
            self.notice.setText(f"Not exported: {error}")
            return False
        self.notice.setText(f"Exported the 2026 state payroll tax reference to {path}.")
        return True

    def do_export_payroll_estimate(self, path):
        if self.payroll_estimate is None:
            self.notice.setText("Calculate an employer cost first. Nothing was exported.")
            return False
        try:
            Path(path).write_text(state_payroll_taxes.estimate_csv(self.payroll_estimate), encoding="utf-8", newline="")
        except OSError as error:
            self.notice.setText(f"Not exported: {error}")
            return False
        self.notice.setText(f"Exported the state payroll cost estimate to {path}.")
        return True

    def do_run(self, year=None):
        """Build the worksheet for a year (default: the year field). Returns the report or None."""
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was read.")
            return None
        wanted = (self.year.text() if year is None else str(year)).strip()
        try:
            report = payment_report(CompanyStore(self.workspace.path), wanted)
        except StateTaxReportError as error:
            self.report = None
            self.table.setRowCount(0)
            self.totals.setText("")
            self.notice.setText(str(error))
            return None
        self.report = report
        self.infos = payment_info(CompanyStore(self.workspace.path))
        self._fill_info_table()
        self.locals = report["local_sales_taxes"]
        self._fill_local_table()
        self.table.setRowCount(0)
        for row_data in report["rows"]:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (row_data["state"], row_data["quarter"], str(row_data["employee_count"]),
                      format(row_data["gross"], "f"), format(row_data["state_income_tax"], "f"))
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        self.state.clear()
        for state in report["states"]:
            self.state.addItem(state["state"])
        totals = report["totals"]
        if not report["rows"]:
            self.totals.setText(f"No pay runs are saved for {report['year']}.")
            self.notice.setText(f"No pay runs are saved for {report['year']}.")
            return report
        text = (f"Year total: {totals['employee_count']} employee(s), gross wages {totals['gross']:.2f}, "
                f"state income tax withheld {totals['state_income_tax']:.2f}.")
        if report["missing_info"]:
            text += (" No payment details are saved yet for: " + ", ".join(report["missing_info"])
                     + ". Type the details from your state agency and save them.")
        self.totals.setText(text)
        self.notice.setText(f"Worksheet built from saved pay runs for {report['year']}. "
                            "No tax rules were applied and no tax form was produced.")
        return report

    def do_save_info(self, fields):
        """Save typed payment details for one state. Returns the saved record or None."""
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            saved = save_state_info(CompanyStore(self.workspace.path), fields)
            self.infos = payment_info(CompanyStore(self.workspace.path))
        except StateTaxReportError as error:
            self.notice.setText(f"Payment details not saved: {error}")
            return None
        self._fill_info_table()
        self.notice.setText(f"Payment details saved for {saved['state']}. Nothing was posted.")
        return saved

    def do_remove_info(self, state):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was removed.")
            return None
        try:
            removed = remove_state_info(CompanyStore(self.workspace.path), state)
            self.infos = payment_info(CompanyStore(self.workspace.path))
        except StateTaxReportError as error:
            self.notice.setText(f"Payment details not removed: {error}")
            return None
        self._fill_info_table()
        self.notice.setText(f"Payment details removed for {removed['state']}.")
        return removed

    def do_save_local(self, fields):
        """Save one typed local sales tax line. Returns the saved record or None."""
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            saved = save_local_sales_tax(CompanyStore(self.workspace.path), fields)
            self.locals = local_sales_taxes(CompanyStore(self.workspace.path))
        except StateTaxReportError as error:
            self.notice.setText(f"Local sales tax not saved: {error}")
            return None
        self._fill_local_table()
        self.notice.setText(f"Local sales tax saved for {saved['locality']}, {saved['state']}. "
                            "It is not applied to invoices.")
        return saved

    def do_remove_local(self, state, locality):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was removed.")
            return None
        try:
            removed = remove_local_sales_tax(CompanyStore(self.workspace.path), state, locality)
            self.locals = local_sales_taxes(CompanyStore(self.workspace.path))
        except StateTaxReportError as error:
            self.notice.setText(f"Local sales tax not removed: {error}")
            return None
        self._fill_local_table()
        self.notice.setText(f"Local sales tax removed for {removed['locality']}, {removed['state']}.")
        return removed

    def do_export(self, path):
        if self.report is None:
            self.notice.setText("Run the worksheet first. Nothing was exported.")
            return False
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                notes = report_footnotes.notes_for_store(CompanyStore(self.workspace.path))
                handle.write(report_footnotes.append_csv_footnotes(report_csv(self.report), notes))
        except OSError as error:
            self.notice.setText(f"Not exported: {error}")
            return False
        self.notice.setText(f"Exported the state tax worksheet to {path}.")
        return True

    def widget_fields(self):
        fields = {"state": self.state.currentText()}
        for key, edit in self.fields.items():
            fields[key] = edit.text()
        return fields

    def local_widget_fields(self):
        fields = {"state": self.local_state.currentText()}
        for key, edit in self.local_fields.items():
            fields[key] = edit.text()
        return fields

    def _on_pick_info(self, row, _column):
        cell = self.info_table.item(row, 0)
        if cell is None:
            return
        code = cell.data(Qt.UserRole)
        info = self.infos.get(code)
        if info is None:
            return
        self.state.setCurrentText(code)
        for key, edit in self.fields.items():
            edit.setText(info[key])

    def _on_pick_local(self, row, _column):
        cell = self.local_table.item(row, 0)
        if cell is None:
            return
        key = cell.data(Qt.UserRole)
        entry = next((item for item in self.locals
                      if (item["state"], item["locality"]) == key), None)
        if entry is None:
            return
        self.local_state.setCurrentText(entry["state"])
        for name, edit in self.local_fields.items():
            edit.setText(entry[name])

    def _on_run(self):
        self.do_run(self.year.text())

    def _on_export(self):
        if self.report is None:
            self.notice.setText("Run the worksheet first. Nothing was exported.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export state tax worksheet", "", "CSV files (*.csv)")
        if path:
            self.do_export(path)

    def _on_save_info(self):
        self.do_save_info(self.widget_fields())

    def _on_remove_info(self):
        self.do_remove_info(self.state.currentText().strip())

    def _on_save_local(self):
        self.do_save_local(self.local_widget_fields())

    def _on_remove_local(self):
        fields = self.local_widget_fields()
        self.do_remove_local(fields["state"].strip(), fields["locality"].strip())

    def _on_export_payroll_reference(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Export 2026 state payroll tax reference",
                                                    "state-payroll-reference-2026.csv", "CSV files (*.csv)")
        if path:
            self.do_export_payroll_reference(path)

    def _on_export_payroll_estimate(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save state payroll cost estimate",
                                                    "state-payroll-estimate.csv", "CSV files (*.csv)")
        if path:
            self.do_export_payroll_estimate(path)

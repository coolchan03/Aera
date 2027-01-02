"""Enter a new pay run: one row per employee. Figures are worked out when it is saved as a draft."""
from datetime import date

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

COLUMNS = (("employee_id", "Employee ID"), ("name", "Name"), ("state", "State"),
           ("filing_status", "Filing status"), ("pay_periods", "Pay periods a year"), ("salary", "Salary this pay"),
           ("hourly_rate", "Hourly rate"), ("regular_hours", "Hours"), ("overtime_hours", "Extra overtime hours"),
           ("step2", "W-4 step 2 (yes/no)"), ("step3", "W-4 step 3"), ("step4a", "W-4 4a"),
           ("step4b", "W-4 4b"), ("step4c", "W-4 4c"), ("il_line1", "IL-W-4 line 1"),
           ("il_line2", "IL-W-4 line 2"),
           ("state_exemptions", "Exemptions (AL AR GA IN KS MD MI NJ NY OH RI VA WI WV)"),
           ("la_block", "LA L-4 block A"), ("az_percent", "AZ A-4 percent"),
           ("al_exemption", "AL A-4 exemption"), ("co_allowance", "CO DR 0004 line 2"), ("mo_status", "MO W-4 status"),
           ("ks_personal", "KS K-4 personal (0-2)"), ("state_allow", "Allowances (CA DC HI ME MN NC NE OK OR SC VT)"),
           ("ca_estimated", "CA estimated deductions"), ("id_child", "ID child credit allowance ($/year)"),
           ("state_code", "CT code or NJ rate letter"), ("use_2026_state_rules", "Use 2026 state rules (yes)"), ("state_amount", "IA allowances or MS exemption ($/year)"),
           ("second_income", "IA, MS, MT: spouse also earns (1 yes, 0 no)"), ("one_earner", "WV one job only (1 yes)"), ("county_rate", "IN or MD county rate %"), ("in_dependents", "IN WH-4 line 6"), ("in_first_time", "IN WH-4 line 7"), ("in_adopted", "IN WH-4 line 8"), ("va_age_blind", "VA age/blind, MA blind"),
           ("state_extra", "Extra state tax per pay"), ("prior_wages", "Wages already paid this year"),
           ("pretax", "Pre-tax health and cafeteria plan"), ("retirement", "Retirement contribution"), ("retirement_plan", "Plan (401k, 403b, simple)"),
           ("hsa", "HSA through cafeteria plan"),
           ("employer_match", "Employer match"), ("posttax", "After-tax deductions"),
           ("suta_rate", "Unemployment rate %"), ("suta_wage_base", "Unemployment wage base (if different)"),
           ("training_rate", "Second employer rate % (MS, CA, RI, NJ)"), ("employer_size", "Headcount for paid leave"),
           ("program_exempt", "Exempt state program codes"), ("mn_small_rate", "MN small-employer rate (yes)"),
           ("catch_up", "Retirement catch-up: 50, or 60 for ages 60-63"),
           ("prior_deferrals", "Retirement deferred before Aera"),
           ("suta_status", "Unemployment exempt: reason / reimbursing: reason"),
           ("bonus", "Bonus taxed at flat 22% federal"),
           ("period_start", "Pay period first day"), ("period_end", "Pay period last day"),
          ("local_name", "Local tax: city or district"), ("local_rate", "Local tax rate %"),
          ("local_exemption", "Local exempt amount each pay"),
          ("tips_paid", "Tips paid with this check"), ("tips_kept", "Cash tips the employee kept"),
          ("tip_code", "Tipped occupation code"),
          ("state_split", "Split this pay with other states: GA 30; NY 20 exemptions=1"))
HELP = ("One row per employee. Filing status is single, mfj, mfs or hoh. Give a salary, or an hourly rate "
        "and hours. Put hours over 40 in any week in the extra overtime column. DC income tax cannot be figured and is refused; states without a "
        "wage income tax need nothing. Local income taxes are not figured, except the Indiana and Maryland county rate you enter. Wages already paid this year matter for the wage bases. "
        "Enter your assigned state unemployment rate to have that tax figured. State disability, paid leave and "
        "employee unemployment contributions are deducted; give your headcount so the employer share can be "
        "figured. Hawaii and New York disability take the most the employer may deduct; enter the program code HI-TDI or NY-DBL as exempt if the employer pays it all. "
        "A 401(k), 403(b) or SIMPLE contribution lowers income tax but not Social Security or Medicare; Roth "
        "contributions go under "
        "after-tax deductions.")


class PayRunDialog(QDialog):
    def __init__(self, parent=None, saved_rows=None):
        """saved_rows: optional function(pay date text) -> rows for the saved employees."""
        super().__init__(parent)
        self.setWindowTitle("New pay run")
        self.run_id = QLineEdit()
        self.pay_date = QLineEdit(date.today().isoformat())
        self.preparer = QLineEdit()
        form = QFormLayout()
        form.addRow("Run ID", self.run_id)
        form.addRow("Pay date (YYYY-MM-DD)", self.pay_date)
        form.addRow("Prepared by", self.preparer)
        self._saved = {}
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setAccessibleName("Employees in this pay run")
        self.table.setHorizontalHeaderLabels([title for _key, title in COLUMNS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        add = QPushButton("Add employee")
        add.clicked.connect(lambda _c=False: self.add_row())
        saved = QPushButton("Add saved employees")
        saved.setEnabled(saved_rows is not None)
        saved.clicked.connect(lambda _c=False: self.fill(saved_rows(self.pay_date.text().strip())))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        help_text = QLabel(HELP)
        help_text.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(help_text)
        layout.addWidget(self.table)
        layout.addWidget(add)
        layout.addWidget(saved)
        layout.addWidget(buttons)
        self.resize(1000, 420)
        self.add_row()

    def add_row(self):
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column in range(len(COLUMNS)):
            self.table.setItem(row, column, QTableWidgetItem(""))

    def set_cell(self, row, key, value):
        self.table.item(row, [k for k, _ in COLUMNS].index(key)).setText(value)

    def fill(self, rows):
        """Put rows in the table, replacing blank ones."""
        keep = self.rows()
        self._saved.update({r["employee_id"]: r for r in rows if r.get("employee_id")})
        self.table.setRowCount(0)
        have = {r["employee_id"] for r in keep}
        for values in keep + [r for r in rows if r.get("employee_id") not in have]:
            self.add_row()
            for key, _title in COLUMNS:
                self.set_cell(self.table.rowCount() - 1, key, values.get(key, ""))

    def rows(self):
        """The filled rows as dictionaries; wholly empty rows are left out."""
        out = []
        for row in range(self.table.rowCount()):
            values = {key: self.table.item(row, i).text().strip() for i, (key, _t) in enumerate(COLUMNS)}
            if any(values.values()):
                out.append(values)
        return out

    def apply_states(self):
        """When a saved employee's state was changed for this pay, use that state's answers. Raises ValueError."""
        from aera.ui.worksheet_logic import for_state
        for row in range(self.table.rowCount()):
            values = {key: self.table.item(row, i).text().strip() for i, (key, _t) in enumerate(COLUMNS)}
            saved = self._saved.get(values["employee_id"])
            if not saved or values["state"].upper() == saved.get("state", "").strip().upper():
                continue
            person = for_state(saved, values["state"], self.pay_date.text().strip())
            from aera.ui.worksheet_logic import STATE_KEYS
            for key, _title in COLUMNS:
                if key in STATE_KEYS and values[key] == saved.get(key, ""):
                    self.set_cell(row, key, person.get(key, ""))

"""Saved employees, reused when a pay run is entered. No taxpayer numbers are kept here."""
from decimal import Decimal

from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.worksheets import WorksheetPage

FIELDS = (("employee_id", "Employee ID"), ("name", "Name"), ("state", "State"), ("filing_status", "Filing status"),
          ("pay_periods", "Pay periods a year"), ("salary", "Salary per pay"), ("hourly_rate", "Hourly rate"),
          ("il_line1", "IL line 1"), ("il_line2", "IL line 2"), ("state_exemptions", "Exemptions / dependents"),
          ("la_block", "LA block A"), ("az_percent", "AZ percent"), ("al_exemption", "AL exemption"), ("co_allowance", "CO allowance"),
          ("mo_status", "MO status"),
          ("ks_personal", "KS personal"), ("state_allow", "Allowances"), ("ca_estimated", "CA estimated"), ("id_child", "ID child $"), ("state_code", "CT/NJ code"), ("state_amount", "IA/MS $"),
           ("second_income", "Spouse earns"), ("one_earner", "WV one job"), ("county_rate", "MD county %"), ("va_age_blind", "VA age/blind"), ("state_extra", "Extra state tax"),
          ("suta_rate", "Unemployment rate %"), ("step2", "W-4 step 2 (yes/no)"), ("step3", "W-4 step 3"),
          ("step4a", "W-4 4a"), ("step4b", "W-4 4b"), ("step4c", "W-4 4c"), ("pretax", "Pre-tax deductions"), ("posttax", "After-tax deductions"))


class EmployeesPage(WorksheetPage):
    group, title = "employees_pay", "Employees"
    hint = ("Saved here once, then added to a new pay run with 'Add saved employees'. Filing status is single, "
            "mfj, mfs or hoh.")
    tables = (("employees", "Employee", tuple(label for _key, label in FIELDS)),)
    result_headers = ("Employee ID", "Name", "State")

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

    def compute(self, data):
        seen = set()
        for row in data["employees"]:
            if not row[0] or not row[1]:
                raise ValueError("Every employee needs an ID and a name.")
            if row[0] in seen:
                raise ValueError(f"Two employees have the ID {row[0]!r}.")
            seen.add(row[0])
        return [(row[0], row[1], row[2]) for row in data["employees"]]


def saved_pay_rows(workspace, pay_date):
    """Pay-run rows for the saved employees, with this year's wages from approved earlier runs filled in."""
    from aera.payroll_run_store import load_pay_runs
    services.require(workspace, "payroll")
    store = CompanyStore(workspace.path)
    saved = (load_state(store).get("employees_pay") or {}).get("employees", [])
    year = str(pay_date)[:4]
    paid = {}
    for run in load_pay_runs(store):
        day = run.pay_date.isoformat()
        if run.status == "approved" and day.startswith(year) and day < str(pay_date):
            for result in run.results:
                paid[result.employee_id] = paid.get(result.employee_id, Decimal("0")) + result.fica_wages
    keys = [key for key, _label in FIELDS]
    return [dict(zip(keys, row), prior_wages=str(paid.get(row[0], Decimal("0")))) for row in saved]


SAMPLE_ROWS = [["E-1", "Test Employee", "TX", "single", "26", "2000.00"] + [""] * 7 + ["2.7"] + [""] * 20]

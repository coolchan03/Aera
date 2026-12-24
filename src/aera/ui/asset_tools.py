"""Dialogs for leases, tax depreciation, property purchases, market values and the repair check.

The calculations are in aera.lease_accounting, aera.tax_depreciation, aera.assets and aera.ui.services;
these dialogs collect the inputs, show the results and post lease journals once."""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from aera.assets import review_repair
from aera.ui import entry_service, services


def _form_dialog(parent, title, fields, check=None):
    """A dialog with one line edit per (key, label, default); returns the dialog and its edits."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    form = QFormLayout(dialog)
    edits = {}
    for key, label, default in fields:
        edits[key] = QLineEdit(default)
        edits[key].setAccessibleName(label)
        form.addRow(label, edits[key])
    if check is not None:
        form.addRow("", check)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    return dialog, edits


def account_box(workspace, kinds, hint=""):
    box = QComboBox()
    box.addItem("Choose an account", "")
    for identity, name, kind in entry_service.accounts(workspace):
        if kind in kinds:
            box.addItem(name, identity)
    match = next((i for i in range(box.count()) if hint and hint in box.itemText(i).lower()), 0)
    box.setCurrentIndex(match)
    return box


def _table(headers, rows, name):
    table = QTableWidget(len(rows), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setAccessibleName(name)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.verticalHeader().hide()
    fill(table, rows)
    return table


def fill(table, rows):
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem("" if value is None else str(value))
            table.setItem(r, c, item)
    table.resizeColumnsToContents()


# --- property purchase, market value, repair check ----------------------------------------------------------

PROPERTY_FIELDS = (("land_id", "Land asset ID", ""), ("building_id", "Building asset ID", ""),
                   ("description", "Property", ""), ("acquisition_date", "Bought (YYYY-MM-DD)", ""),
                   ("placed_in_service", "In service (YYYY-MM-DD)", ""), ("total_cost", "Price", ""),
                   ("land_value", "Land value on the document", ""),
                   ("building_value", "Building value on the document", ""),
                   ("allocation_basis", "Values come from", "County assessment"),
                   ("business_use_pct", "Business use %", "100"))


def save_property(workspace, values):
    return services.add_real_property(workspace, **values)


REPAIR_QUESTIONS = (("betterment", "It makes the property better or bigger"),
                    ("restoration", "It restores or replaces a major part"),
                    ("adaptation", "It adapts the property to a new use"),
                    ("routine_maintenance", "It is routine maintenance expected to recur"),
                    ("has_applicable_financial_statement", "The business has audited or filed financial statements"))


def repair_text(amount, answers):
    result = review_repair(amount, **answers)
    head = ("You can expense it under the de minimis safe harbor." if result["status"] == "expense"
            else "Review it before expensing; it may have to be capitalized.")
    return "\n".join([head, *result["warnings"], "", *(f"Source: {s}" for s in result["sources"].values())])


class RepairCheckDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Repair or improvement?")
        form = QFormLayout(self)
        self.amount = QLineEdit()
        self.amount.setAccessibleName("Amount on the invoice")
        form.addRow("Amount on the invoice", self.amount)
        self.checks = {}
        for key, label in REPAIR_QUESTIONS:
            self.checks[key] = QCheckBox(label)
            form.addRow("", self.checks[key])
        button = QPushButton("Check")
        button.clicked.connect(self.check)
        form.addRow(button)
        self.result = QLabel()
        self.result.setWordWrap(True)
        form.addRow(self.result)

    def check(self):
        try:
            self.result.setText(repair_text(self.amount.text().strip() or "0",
                                            {k: box.isChecked() for k, box in self.checks.items()}))
        except (ValueError, InvalidOperation) as error:
            self.result.setText(f"Not checked: {error}")


# --- tax depreciation -----------------------------------------------------------------------------------------

class TaxDepreciationDialog(QDialog):
    """Each asset's tax attribute for one jurisdiction, and the tax-ready report for a year."""

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Tax depreciation")
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.asset = QComboBox()
        for asset in services.list_assets(workspace):
            if asset.depreciable:
                self.asset.addItem(f"{asset.asset_id}: {asset.description}", asset.asset_id)
        self.jurisdiction = QLineEdit("US-federal")
        self.method = QComboBox()
        self.method.addItem("MACRS (IRS Publication 946)", "MACRS")
        self.method.addItem("Another method (enter its figures by hand)", "other")
        self.years = QComboBox()
        for value in ("3", "5", "7", "10", "15", "20", "27.5", "39"):
            self.years.addItem(f"{value} years", value)
        self.convention = QComboBox()
        for label, value in (("Chosen by the 40% test", ""), ("Half-year", "half_year"),
                             ("Mid-quarter", "mid_quarter"), ("Mid-month", "mid_month")):
            self.convention.addItem(label, value)
        self.section_179 = QLineEdit("0")
        self.bonus = QLineEdit("0")
        self.disposed_on = QLineEdit()
        self.source = QLineEdit()
        self.year = QLineEdit(str(date.today().year))
        for label, widget in (("Asset", self.asset), ("Return", self.jurisdiction), ("Method", self.method),
                              ("Recovery period", self.years), ("Convention", self.convention),
                              ("Section 179", self.section_179), ("Special allowance %", self.bonus),
                              ("Disposed of (YYYY-MM-DD)", self.disposed_on), ("Source of these choices", self.source),
                              ("Report year", self.year)):
            if isinstance(widget, QLineEdit):
                widget.setAccessibleName(label)
            form.addRow(label, widget)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        for label, handler in (("Save for this asset", self.save), ("Show the report", self.report)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.table = _table(["Asset", "Amount", "Source", "Note"], [], "Tax depreciation report")
        layout.addWidget(self.table, 1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)

    def attribute(self):
        from aera.tax_depreciation import TaxAttribute
        years = self.years.currentData()
        try:
            return TaxAttribute(self.asset.currentData() or "", self.jurisdiction.text().strip(),
                                self.method.currentData(), self.source.text().strip(),
                                (years if years == "27.5" else int(years)) if self.method.currentData() == "MACRS"
                                else None,
                                self.convention.currentData(), Decimal(self.section_179.text().strip() or "0"),
                                Decimal(self.bonus.text().strip() or "0"), None, self.disposed_on.text().strip())
        except InvalidOperation:
            raise ValueError("Section 179 and the special allowance must be numbers.") from None

    def save(self):
        try:
            services.save_tax_attribute(self.workspace, self.attribute())
        except ValueError as error:
            self.notice.setText(f"Not saved: {error}")
            return
        self.notice.setText("Saved.")

    def report(self):
        try:
            result = services.tax_depreciation_report(self.workspace, int(self.year.text().strip()),
                                                      self.jurisdiction.text().strip())
        except ValueError as error:
            self.notice.setText(f"No report: {error}")
            return
        fill(self.table, [[l["asset_id"], l["amount"], l["source"], l.get("note", "")] for l in result["lines"]])
        missing = f" Missing: {', '.join(result['missing'])}." if result["missing"] else ""
        self.notice.setText(f"Total {result['total']:,.2f}.{missing}")


# --- leases -------------------------------------------------------------------------------------------------

LEASE_JOURNAL_ROLES = (("right_of_use", "Right-of-use asset", ("ASSET",), "right"),
                       ("liability", "Lease liability", ("LIABILITY",), "lease"),
                       ("cash", "Paid from", ("BANK", "CASH", "CREDIT"), "bank"),
                       ("expense", "Lease expense", ("EXPENSE",), "lease"),
                       ("gain", "Gain account", ("INCOME",), "gain"),
                       ("loss", "Loss account", ("EXPENSE",), "loss"))


class LeasesDialog(QDialog):
    """Saved leases: add one, see its schedule, record a payment and post its journals once."""

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Leases")
        self.resize(1000, 640)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.lease = QComboBox()
        self.lease.setAccessibleName("Lease")
        self.lease.currentIndexChanged.connect(self.refresh)
        top.addWidget(QLabel("Lease"))
        top.addWidget(self.lease, 1)
        add = QPushButton("New lease")
        add.clicked.connect(self.new_lease)
        top.addWidget(add)
        layout.addLayout(top)
        self.table = _table(["Month", "Due", "Payment", "Interest", "Lease cost", "Liability", "Right of use",
                             "Paid", "In the books"], [], "Lease schedule")
        layout.addWidget(self.table, 1)
        form = QFormLayout()
        self.accounts = {}
        for role, label, kinds, hint in LEASE_JOURNAL_ROLES:
            self.accounts[role] = account_box(workspace, kinds, hint)
            self.accounts[role].setAccessibleName(label)
            form.addRow(label, self.accounts[role])
        self.paid_on = QLineEdit()
        self.paid_on.setAccessibleName("Date paid")
        self.source = QLineEdit()
        self.source.setAccessibleName("Bank record")
        form.addRow("Date paid (YYYY-MM-DD)", self.paid_on)
        form.addRow("Bank record", self.source)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        for label, handler in (("Record payment", self.record_payment), ("Post commencement", self.post_commencement),
                               ("Post payment entry", self.post_payment), ("Post month's cost", self.post_cost),
                               ("Tie out to the ledger", self.tie_out)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.reload()

    def reload(self, select=None):
        self.lease.blockSignals(True)
        self.lease.clear()
        for lease in services.list_leases(self.workspace):
            self.lease.addItem(f"{lease.lease_id} ({lease.policy.replace('_', ' ')})", lease.lease_id)
        if select is not None:
            self.lease.setCurrentIndex(self.lease.findData(select))
        self.lease.blockSignals(False)
        self.refresh()

    def refresh(self):
        lease_id = self.lease.currentData()
        if not lease_id:
            fill(self.table, [])
            return
        self.rows = services.lease_schedule(self.workspace, lease_id)
        fill(self.table, [[r["period"], r["due_date"].isoformat(), r["payment"], r["interest"], r["lease_cost"],
                           r["liability"], r["right_of_use"], r["paid_on"] or "",
                           ", ".join(k for k, done in (("payment", r["payment_posted"]), ("cost", r["cost_posted"]))
                                     if done)] for r in self.rows])
        waiting = next((i for i, r in enumerate(self.rows) if not r["cost_posted"]), None)
        if waiting is not None:
            self.table.selectRow(waiting)

    def new_lease(self):
        from aera.lease_accounting import LeaseAccounting
        dialog, edits = _form_dialog(self, "New lease", (
            ("lease_id", "Lease ID", ""), ("commencement", "Starts (YYYY-MM-DD)", ""),
            ("months", "Months", "12"), ("payment", "Monthly payment", ""),
            ("rate", "Annual discount rate % (empty for a short-term lease)", ""),
            ("timing", "Paid in advance or arrears", "arrears"), ("source", "Lease document", ""),
            ("approved_by", "Treatment approved by", "")))
        if dialog.exec() != QDialog.Accepted:
            return
        v = {k: e.text().strip() for k, e in edits.items()}
        try:
            short = not v["rate"]
            lease = LeaseAccounting(lease_id=v["lease_id"],
                                    policy="short_term_straight_line" if short else "asc842_operating",
                                    commencement=date.fromisoformat(v["commencement"]),
                                    payments=(v["payment"],) * int(v["months"]), timing=v["timing"],
                                    annual_rate_percent=None if short else v["rate"], source_id=v["source"],
                                    approved_by=v["approved_by"])
            services.save_new_lease(self.workspace, lease)
        except ValueError as error:
            self.notice.setText(f"Not saved: {error}")
            return
        self.notice.setText("Saved.")
        self.reload(select=v["lease_id"])

    def _period(self):
        at = self.table.currentRow()
        return self.rows[at]["period"] if at >= 0 and self.rows else None

    def _do(self, action, done):
        try:
            action()
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not done: {error}")
            return
        self.refresh()
        self.notice.setText(done)

    def record_payment(self):
        period = self._period()
        if period is None:
            self.notice.setText("Select a month first.")
            return
        row = self.rows[period - 1]
        paid_on = self.paid_on.text().strip() or row["due_date"].isoformat()
        self._do(lambda: services.record_lease_payment(self.workspace, self.lease.currentData(), period,
                                                       paid_on=paid_on, amount=row["payment"],
                                                       source_id=self.source.text().strip()),
                 f"Month {period}'s payment is recorded.")

    def _post(self, journal_id):
        accounts = {role: box.currentData() for role, box in self.accounts.items()}
        self._do(lambda: services.post_lease_entry(self.workspace, self.lease.currentData(), journal_id, accounts),
                 f"{journal_id} is in the books.")

    def post_commencement(self):
        self._post("commencement")

    def post_payment(self):
        period = self._period()
        if period is not None:
            self._post(f"payment:{period}")

    def post_cost(self):
        period = self._period()
        if period is not None:
            self._post(f"cost:{period}")

    def tie_out(self):
        period = self._period()
        try:
            tie = services.lease_tie_out(self.workspace, self.lease.currentData(), period or 0,
                                         liability_account=self.accounts["liability"].currentData(),
                                         right_of_use_account=self.accounts["right_of_use"].currentData())
        except ValueError as error:
            self.notice.setText(f"Not tied out: {error}")
            return
        self.notice.setText(("Ties out. " if tie["reconciled"] else "Does not tie out. ")
                            + f"Liability: schedule {tie['scheduled_liability']}, ledger {tie['ledger_liability']}. "
                            + f"Right of use: schedule {tie['scheduled_right_of_use']}, "
                            + f"ledger {tie['ledger_right_of_use']}.")

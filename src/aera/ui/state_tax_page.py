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

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import report_footnotes
from aera.state_sales_tax_rates import LOCAL_LABELS
from aera.state_tax_report import (StateTaxReportError, all_sales_tax_references, local_sales_taxes,
                                   payment_info, payment_report, remove_local_sales_tax, remove_state_info,
                                   report_csv, save_local_sales_tax, save_state_info, sales_tax_reference)
from aera.storage import CompanyStore

COLUMNS = ("State", "Quarter", "Employees", "Gross wages", "State income tax withheld")
INFO_COLUMNS = ("State", "Agency", "Payment website", "Phone", "Account reference", "Notes", "Source")
LOCAL_COLUMNS = ("State", "Locality", "Rate percent", "Source", "Notes")
STATUS = ("Reads saved pay runs and adds the amounts already saved in each run. This version runs "
          "payroll only for states with no wage income tax, so state income tax withheld is zero. "
          "State unemployment tax is not calculated. No tax rules are applied and no tax form is produced.")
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

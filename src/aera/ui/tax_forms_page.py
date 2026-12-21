"""Tax forms screen: official IRS PDFs and draft worksheets from saved records.

The screen lays out the form setup fields, rows from saved payroll and vendor records and the
buttons that write filled official IRS PDFs (Form 941, 940, W-2, W-3, 1099-NEC, 1099-MISC, W-9)
or draft worksheets. Figures and checks come from aera.tax_forms and the aera.irs_form_* modules.
Form 941 and 940 have their own tab. SSNs, TINs and addresses typed here are passed to the PDF
and are not saved in the company file.
"""
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from aera import (irs_form_940, irs_form_941, irs_form_944, irs_form_1096, irs_form_1099,
                  irs_form_w2, irs_form_w2c, irs_form_w4, tax_forms)
from aera.storage import CompanyStore
from aera.tax_forms import MISC_BOXES, TaxFormError

STATUS = ("Official IRS PDFs are downloaded from irs.gov, checked for the supported revision, "
          "and filled from saved records on this computer. Lines that Aera does not track stay "
          "blank and are listed in the notice. Signatures and dates stay blank for you to sign. "
          "Copy A of W-2 and 1099 forms is not filled (it is not scannable when self-printed). "
          "Draft worksheets are also still available. SSNs, TINs and addresses typed here are "
          "not saved.")
SETUP_FIELDS = (("employer_name", "Employer name"), ("employer_address", "Employer address"),
                ("employer_ein", "Employer EIN"), ("state_id", "State ID number"),
                ("contact_name", "Contact name"), ("contact_phone", "Contact phone"),
                ("contact_email", "Contact email"))
W2_COLUMNS = ("Employee ID", "Name", "State", "Box 1", "Box 2", "Box 3", "Box 4", "Box 5",
              "Box 6", "Box 16", "Box 17")
NEC_COLUMNS = ("Vendor", "Paid (Box 1a)")


def _cell_text(value):
    return "" if value is None else f"{value:.2f}"


def _table(columns):
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(list(columns))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    return table


class TaxFormsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.w2rows = []
        self.necrows = []
        self.heading = QLabel("<h2>Tax forms</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.year = QLineEdit(str(date.today().year))
        self.year.setMaximumWidth(80)
        top = QHBoxLayout()
        top.addWidget(QLabel("Year"))
        top.addWidget(self.year)
        top.addStretch(1)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_setup_tab(), "Setup")
        self.tabs.addTab(self._build_w2_tab(), "W-2")
        self.tabs.addTab(self._build_w3_tab(), "W-3")
        self.tabs.addTab(self._build_nec_tab(), "1099-NEC")
        self.tabs.addTab(self._build_misc_tab(), "1099-MISC")
        self.tabs.addTab(self._build_941_940_tab(), "941 and 940")
        self.tabs.addTab(self._build_w9_tab(), "W-9")
        self.tabs.addTab(self._build_w4_tab(), "W-4")
        self.tabs.addTab(self._build_1096_tab(), "1096")
        self.tabs.addTab(self._build_944_tab(), "944")
        self.tabs.addTab(self._build_w2c_tab(), "W-2c")

        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(top)
        layout.addWidget(self.tabs)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def _build_setup_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)
        self.setup_edits = {}
        for key, label in SETUP_FIELDS:
            edit = QLineEdit()
            self.setup_edits[key] = edit
            form.addRow(label, edit)
        self.save_setup_button = QPushButton("Save setup")
        self.save_setup_button.clicked.connect(lambda _checked=False: self._on_save_setup())
        form.addRow(self.save_setup_button)
        return tab

    def _build_w2_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Saved W-2 rows for the year. Only tracked boxes are shown; "
                                "other boxes are marked in the PDF."))
        self.w2_table = _table(W2_COLUMNS)
        layout.addWidget(self.w2_table)
        form = QFormLayout()
        self.w2_ssn = QLineEdit()
        self.w2_ssn.setPlaceholderText("Typed for the PDF only; not saved")
        self.w2_address = QLineEdit()
        self.w2_address.setPlaceholderText("Typed for the PDF only; not saved")
        form.addRow("Employee SSN", self.w2_ssn)
        form.addRow("Employee address", self.w2_address)
        layout.addLayout(form)
        self.w2_button = QPushButton("Save W-2 draft PDF...")
        self.w2_button.clicked.connect(self._on_w2_pdf)
        layout.addWidget(self.w2_button)
        self.w2_official_button = QPushButton("Save filled official W-2 PDF...")
        self.w2_official_button.clicked.connect(self._on_w2_official)
        layout.addWidget(self.w2_official_button)
        return tab

    def _build_w3_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.w3_label = QLabel()
        self.w3_label.setWordWrap(True)
        layout.addWidget(self.w3_label)
        self.w3_button = QPushButton("Save W-3 draft PDF...")
        self.w3_button.clicked.connect(self._on_w3_pdf)
        layout.addWidget(self.w3_button)
        self.w3_official_button = QPushButton("Save filled official W-3 PDF...")
        self.w3_official_button.clicked.connect(self._on_w3_official)
        layout.addWidget(self.w3_official_button)
        layout.addStretch(1)
        return tab

    def _build_nec_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Vendors marked 1099 eligible with a saved paid total for the year. "
                                "No threshold is applied here."))
        self.nec_table = _table(NEC_COLUMNS)
        self.nec_table.cellClicked.connect(self._on_pick_nec)
        layout.addWidget(self.nec_table)
        form = QFormLayout()
        self.nec_name = QLineEdit()
        self.nec_address = QLineEdit()
        self.nec_tin = QLineEdit()
        self.nec_tin.setPlaceholderText("Typed for the PDF only; not saved")
        self.nec_state = QLineEdit()
        self.nec_state.setPlaceholderText("Two-letter code, optional")
        self.nec_state_id = QLineEdit()
        self.nec_state_tax = QLineEdit()
        self.nec_state_income = QLineEdit()
        for label, edit in (("Recipient name", self.nec_name), ("Recipient address", self.nec_address),
                            ("Recipient TIN", self.nec_tin), ("State", self.nec_state),
                            ("State/Payer's state no.", self.nec_state_id),
                            ("State tax withheld", self.nec_state_tax),
                            ("State income", self.nec_state_income)):
            form.addRow(label, edit)
        layout.addLayout(form)
        self.nec_button = QPushButton("Save 1099-NEC draft PDF...")
        self.nec_button.clicked.connect(self._on_nec_pdf)
        layout.addWidget(self.nec_button)
        self.nec_official_button = QPushButton("Save filled official 1099-NEC PDF...")
        self.nec_official_button.clicked.connect(self._on_nec_official)
        layout.addWidget(self.nec_official_button)
        return tab

    def _build_misc_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Nothing in Aera classifies payments into 1099-MISC boxes. Type "
                                "the recipient details and each box amount; leave the rest blank."))
        form = QFormLayout()
        self.misc_name = QLineEdit()
        self.misc_address = QLineEdit()
        self.misc_tin = QLineEdit()
        self.misc_tin.setPlaceholderText("Typed for the PDF only; not saved")
        form.addRow("Recipient name", self.misc_name)
        form.addRow("Recipient address", self.misc_address)
        form.addRow("Recipient TIN", self.misc_tin)
        layout.addLayout(form)
        boxes_form = QFormLayout()
        self.misc_boxes = {}
        for key, label in MISC_BOXES:
            edit = QLineEdit()
            if key in ("13b", "17"):
                edit.setPlaceholderText("text")
            else:
                edit.setPlaceholderText("USD amount")
            self.misc_boxes[key] = edit
            boxes_form.addRow(f"Box {key} - {label}", edit)
        layout.addLayout(boxes_form)
        self.misc_button = QPushButton("Save 1099-MISC draft PDF...")
        self.misc_button.clicked.connect(self._on_misc_pdf)
        layout.addWidget(self.misc_button)
        self.misc_official_button = QPushButton("Save filled official 1099-MISC PDF...")
        self.misc_official_button.clicked.connect(self._on_misc_official)
        layout.addWidget(self.misc_official_button)
        return tab

    def _build_941_940_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Official Form 941 for 2026 (one quarter) and Form 940 for 2026. "
                                "Figures come from saved pay runs. Untracked lines stay blank."))
        form941 = QFormLayout()
        self.q941_quarter = QComboBox()
        for quarter in (1, 2, 3, 4):
            self.q941_quarter.addItem(f"Q{quarter}", quarter)
        self.q941_deposits = QLineEdit()
        self.q941_deposits.setPlaceholderText("Optional total deposits for the quarter")
        self.q941_schedule = QComboBox()
        self.q941_schedule.addItem("(leave line 12 blank)", "")
        self.q941_schedule.addItem("Line 12 under $2,500 (no schedule required)", "under_2500")
        self.q941_schedule.addItem("Monthly schedule depositor", "monthly")
        self.q941_schedule.addItem("Semiweekly schedule depositor", "semiweekly")
        self.q941_signer_name = QLineEdit()
        self.q941_signer_title = QLineEdit()
        self.q941_signer_phone = QLineEdit()
        for label, widget in (("Quarter", self.q941_quarter), ("Deposits (optional)", self.q941_deposits),
                              ("Line 12 schedule", self.q941_schedule),
                              ("Printed signer name", self.q941_signer_name),
                              ("Signer title", self.q941_signer_title),
                              ("Signer phone", self.q941_signer_phone)):
            form941.addRow(label, widget)
        layout.addLayout(form941)
        self.form941_button = QPushButton("Save filled Form 941 PDF...")
        self.form941_button.clicked.connect(self._on_form941_pdf)
        layout.addWidget(self.form941_button)

        form940 = QFormLayout()
        self.q940_deposits = QLineEdit()
        self.q940_deposits.setPlaceholderText("Optional total deposits for the year")
        self.q940_signer_name = QLineEdit()
        self.q940_signer_title = QLineEdit()
        self.q940_signer_phone = QLineEdit()
        for label, widget in (("940 deposits (optional)", self.q940_deposits),
                              ("940 printed signer name", self.q940_signer_name),
                              ("940 signer title", self.q940_signer_title),
                              ("940 signer phone", self.q940_signer_phone)):
            form940.addRow(label, widget)
        layout.addLayout(form940)
        self.form940_button = QPushButton("Save filled Form 940 PDF...")
        self.form940_button.clicked.connect(self._on_form940_pdf)
        layout.addWidget(self.form940_button)
        layout.addStretch(1)
        return tab

    def _build_w9_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Official Form W-9 (Rev. March 2024). Fill it for a new vendor and "
                                "give it to the vendor to sign. Values typed here are not saved."))
        form = QFormLayout()
        self.w9_name1 = QLineEdit()
        self.w9_name2 = QLineEdit()
        self.w9_classification = QComboBox()
        self.w9_classification.addItem("(not chosen)", "")
        for choice in irs_form_1099.W9_CLASSIFICATIONS:
            self.w9_classification.addItem(choice.replace("_", " "), choice)
        self.w9_llc_code = QLineEdit()
        self.w9_address = QLineEdit()
        self.w9_city_state_zip = QLineEdit()
        self.w9_ssn = QLineEdit()
        self.w9_ein = QLineEdit()
        self.w9_requester = QLineEdit()
        self.w9_account_numbers = QLineEdit()
        for label, widget in (("Name (line 1)", self.w9_name1),
                              ("Business name (line 2)", self.w9_name2),
                              ("Federal tax classification", self.w9_classification),
                              ("LLC tax classification code", self.w9_llc_code),
                              ("Address", self.w9_address),
                              ("City, state, ZIP", self.w9_city_state_zip),
                              ("SSN", self.w9_ssn), ("EIN", self.w9_ein),
                              ("Requester name and address", self.w9_requester),
                              ("Account numbers", self.w9_account_numbers)):
            form.addRow(label, widget)
        layout.addLayout(form)
        self.w9_button = QPushButton("Save filled Form W-9 PDF...")
        self.w9_button.clicked.connect(self._on_w9_pdf)
        layout.addWidget(self.w9_button)
        layout.addStretch(1)
        return tab

    def _build_w4_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Official Form W-4 (2027). Type employee certificate values. "
                                "Values typed here are not saved. Signatures, dates, employer boxes "
                                "and worksheets stay blank."))
        form = QFormLayout()
        self.w4_first = QLineEdit()
        self.w4_last = QLineEdit()
        self.w4_address = QLineEdit()
        self.w4_city_state_zip = QLineEdit()
        self.w4_ssn = QLineEdit()
        self.w4_filing = QComboBox()
        self.w4_filing.addItem("(not chosen)", "")
        for label, value in (("Single or married filing separately", "single"),
                             ("Married filing jointly", "married_filing_jointly"),
                             ("Head of household", "head_of_household")):
            self.w4_filing.addItem(label, value)
        self.w4_multiple_jobs = QCheckBox("Step 2: multiple jobs or spouse works")
        self.w4_exempt = QCheckBox("Exempt")
        self.w4_step3a = QLineEdit()
        self.w4_step3b = QLineEdit()
        self.w4_step4a = QLineEdit()
        self.w4_step4b = QLineEdit()
        self.w4_step4c = QLineEdit()
        for label, widget in (("First name and middle initial", self.w4_first),
                              ("Last name", self.w4_last), ("Address", self.w4_address),
                              ("City, state and ZIP", self.w4_city_state_zip), ("SSN", self.w4_ssn),
                              ("Filing status", self.w4_filing), ("", self.w4_multiple_jobs),
                              ("Step 3(a) credit", self.w4_step3a), ("Step 3(b) credit", self.w4_step3b),
                              ("Step 4(a) other income", self.w4_step4a),
                              ("Step 4(b) deductions", self.w4_step4b),
                              ("Step 4(c) extra withholding", self.w4_step4c), ("", self.w4_exempt)):
            form.addRow(label, widget)
        layout.addLayout(form)
        self.w4_button = QPushButton("Save filled Form W-4 PDF...")
        self.w4_button.clicked.connect(self._on_w4_pdf)
        layout.addWidget(self.w4_button)
        layout.addStretch(1)
        return tab

    def _build_1096_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Official Form 1096 (2026). Enter filer details and the transmittal "
                                "totals. Totals are typed, not calculated from saved 1099 forms. "
                                "Signatures and dates stay blank."))
        form = QFormLayout()
        self.f1096_filer = QLineEdit()
        self.f1096_street = QLineEdit()
        self.f1096_suite = QLineEdit()
        self.f1096_city = QLineEdit()
        self.f1096_state = QLineEdit()
        self.f1096_zip = QLineEdit()
        self.f1096_contact = QLineEdit()
        self.f1096_phone = QLineEdit()
        self.f1096_email = QLineEdit()
        self.f1096_ein = QLineEdit()
        self.f1096_ssn = QLineEdit()
        self.f1096_forms = QLineEdit()
        self.f1096_withheld = QLineEdit("0")
        self.f1096_amount = QLineEdit("0")
        self.f1096_type = QComboBox()
        for key in sorted(irs_form_1096.FORM_TYPES):
            self.f1096_type.addItem(key, key)
        self.f1096_title = QLineEdit()
        for label, widget in (("Filer name", self.f1096_filer), ("Street address", self.f1096_street),
                              ("Room or suite", self.f1096_suite), ("City", self.f1096_city),
                              ("State", self.f1096_state), ("ZIP or postal code", self.f1096_zip),
                              ("Contact name", self.f1096_contact), ("Phone", self.f1096_phone),
                              ("Email", self.f1096_email), ("EIN", self.f1096_ein),
                              ("SSN", self.f1096_ssn), ("Box 3 total forms", self.f1096_forms),
                              ("Box 4 federal tax withheld", self.f1096_withheld),
                              ("Box 5 total amount reported", self.f1096_amount),
                              ("Box 6 form type", self.f1096_type), ("Title", self.f1096_title)):
            form.addRow(label, widget)
        layout.addLayout(form)
        self.f1096_button = QPushButton("Save filled Form 1096 PDF...")
        self.f1096_button.clicked.connect(self._on_1096_pdf)
        layout.addWidget(self.f1096_button)
        layout.addStretch(1)
        return tab

    def _build_944_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Official Form 944 for 2026 from saved pay runs and saved form setup. "
                                "Untracked lines stay blank. Deposits and bank details are optional "
                                "typed inputs. Signatures and dates stay blank."))
        form = QFormLayout()
        self.f944_deposits = QLineEdit()
        self.f944_overpayment = QComboBox()
        self.f944_overpayment.addItem("(not chosen)", "")
        self.f944_overpayment.addItem("Apply to next return", "apply")
        self.f944_overpayment.addItem("Send a refund", "refund")
        self.f944_routing = QLineEdit()
        self.f944_account = QLineEdit()
        self.f944_account_type = QComboBox()
        self.f944_account_type.addItem("(not chosen)", "")
        self.f944_account_type.addItem("Checking", "checking")
        self.f944_account_type.addItem("Savings", "savings")
        self.f944_signer_name = QLineEdit()
        self.f944_signer_title = QLineEdit()
        self.f944_signer_phone = QLineEdit()
        for label, widget in (("Deposits (optional)", self.f944_deposits),
                              ("Line 12b overpayment", self.f944_overpayment),
                              ("Routing number (optional)", self.f944_routing),
                              ("Account number (optional)", self.f944_account),
                              ("Account type", self.f944_account_type),
                              ("Printed signer name", self.f944_signer_name),
                              ("Signer title", self.f944_signer_title),
                              ("Signer phone", self.f944_signer_phone)):
            form.addRow(label, widget)
        layout.addLayout(form)
        self.f944_button = QPushButton("Save filled Form 944 PDF...")
        self.f944_button.clicked.connect(self._on_form944_pdf)
        layout.addWidget(self.f944_button)
        layout.addStretch(1)
        return tab

    def _build_w2c_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(QLabel("Official Form W-2c correction. Enter the employee header and at "
                                "least one box amount in the table. Copy A stays blank. Values are "
                                "not saved."))
        form = QFormLayout()
        self.w2c_employer = QLineEdit()
        self.w2c_ein = QLineEdit()
        self.w2c_year = QLineEdit(str(date.today().year))
        self.w2c_correct_ssn = QLineEdit()
        self.w2c_corrected_check = QCheckBox("Corrected SSN or name")
        self.w2c_prev_ssn = QLineEdit()
        self.w2c_prev_name = QLineEdit()
        self.w2c_first = QLineEdit()
        self.w2c_last = QLineEdit()
        self.w2c_suffix = QLineEdit()
        self.w2c_address = QLineEdit()
        for label, widget in (("Employer name and address", self.w2c_employer),
                              ("Employer EIN", self.w2c_ein), ("Tax year", self.w2c_year),
                              ("Employee correct SSN", self.w2c_correct_ssn),
                              ("", self.w2c_corrected_check),
                              ("Previously reported SSN", self.w2c_prev_ssn),
                              ("Previously reported name", self.w2c_prev_name),
                              ("Employee first name", self.w2c_first),
                              ("Employee last name", self.w2c_last),
                              ("Suffix", self.w2c_suffix), ("Employee address", self.w2c_address)):
            form.addRow(label, widget)
        layout.addLayout(form)
        self.w2c_boxes = QTableWidget(len(irs_form_w2c.MONEY_BOXES), 3)
        self.w2c_boxes.setHorizontalHeaderLabels(["Box", "Previously reported", "Corrected"])
        self.w2c_boxes.horizontalHeader().setStretchLastSection(True)
        self.w2c_boxes.verticalHeader().setVisible(False)
        self.w2c_box_rows = {}
        for row, box in enumerate(irs_form_w2c.MONEY_BOXES):
            label = QTableWidgetItem(f"Box {box}")
            label.setFlags(label.flags() & ~Qt.ItemIsEditable)
            self.w2c_boxes.setItem(row, 0, label)
            self.w2c_boxes.setItem(row, 1, QTableWidgetItem(""))
            self.w2c_boxes.setItem(row, 2, QTableWidgetItem(""))
            self.w2c_box_rows[box] = row
        layout.addWidget(self.w2c_boxes)
        self.w2c_button = QPushButton("Save filled Form W-2c PDF...")
        self.w2c_button.clicked.connect(self._on_w2c_pdf)
        layout.addWidget(self.w2c_button)
        layout.addStretch(1)
        return tab

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def refresh(self):
        self.w2_table.setRowCount(0)
        self.nec_table.setRowCount(0)
        self.w3_label.setText("")
        self.w2rows = []
        self.necrows = []
        self.notice.setText("")
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        store = self._store()
        try:
            info = tax_forms.load_form_info(store)
        except TaxFormError as error:
            self.notice.setText(str(error))
            info = {}
        for key, edit in self.setup_edits.items():
            edit.setText(info.get(key, ""))
        try:
            data = tax_forms.w2_rows(store, self.year.text())
        except TaxFormError as error:
            self.notice.setText(str(error))
            data = None
        if data is not None:
            self.w2rows = data["rows"]
            for row in self.w2rows:
                index = self.w2_table.rowCount()
                self.w2_table.insertRow(index)
                boxes = row["boxes"]
                values = (row["employee_id"], row["name"], row["state"] or "",
                          _cell_text(boxes["1"]), _cell_text(boxes["2"]), _cell_text(boxes["3"]),
                          _cell_text(boxes["4"]), _cell_text(boxes["5"]), _cell_text(boxes["6"]),
                          _cell_text(boxes["16"]), _cell_text(boxes["17"]))
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setData(Qt.UserRole, row["employee_id"])
                    self.w2_table.setItem(index, column, item)
            self.w2_table.resizeColumnsToContents()
            try:
                summary = tax_forms.w3_summary(store, self.year.text())
            except TaxFormError as error:
                self.notice.setText(str(error))
                summary = None
            if summary is not None:
                boxes = summary["boxes"]
                lines = [f"Forms W-2 for {summary['year']}: {summary['form_count']}",
                         f"Box 1 wages {_cell_text(boxes['1'])}; Box 2 federal income tax "
                         f"{_cell_text(boxes['2'])}; Box 3 Social Security wages "
                         f"{_cell_text(boxes['3'])}; Box 4 Social Security tax {_cell_text(boxes['4'])}",
                         f"Box 5 Medicare wages {_cell_text(boxes['5'])}; Box 6 Medicare tax "
                         f"{_cell_text(boxes['6'])}; Box 16 state wages {_cell_text(boxes['16'])}; "
                         f"Box 17 state income tax {_cell_text(boxes['17'])}"]
                lines += [f"Note: {note}" for note in list(data["warnings"]) + list(summary["warnings"])]
                self.w3_label.setText("\n".join(lines))
        try:
            nec = tax_forms.nec_rows(store, self.year.text())
        except TaxFormError as error:
            self.notice.setText(str(error))
            nec = None
        if nec is not None:
            self.necrows = nec["rows"]
            for row in self.necrows:
                index = self.nec_table.rowCount()
                self.nec_table.insertRow(index)
                for column, value in enumerate((row["name"], _cell_text(row["box_1a"]))):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setData(Qt.UserRole, row["party_id"])
                    self.nec_table.setItem(index, column, item)
            self.nec_table.resizeColumnsToContents()

    def setup_widget_fields(self):
        return {key: edit.text() for key, edit in self.setup_edits.items()}

    def _need_workspace(self):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return False
        return True

    def _saved_info(self):
        try:
            info = tax_forms.load_form_info(self._store())
        except TaxFormError as error:
            self.notice.setText(str(error))
            return None
        if not info:
            self.notice.setText("Save the form setup (employer name and EIN) before you make a "
                                "draft PDF. Nothing was exported.")
            return None
        return info

    def do_save_setup(self, fields=None):
        if not self._need_workspace():
            return None
        values = self.setup_widget_fields() if fields is None else fields
        try:
            saved = tax_forms.save_form_info(self._store(), values)
        except TaxFormError as error:
            self.notice.setText(f"Setup not saved: {error}")
            return None
        self.refresh()
        self.notice.setText("Form setup saved in this company. Draft PDFs use it; it is not filed anywhere.")
        return saved

    def _selected_id(self, table, rows, key):
        current = table.currentRow()
        if current < 0 or current >= len(rows):
            return None
        return rows[current][key]

    def do_w2_pdf(self, path, employee_id=None):
        if not self._need_workspace():
            return None
        store = self._store()
        try:
            data = tax_forms.w2_rows(store, self.year.text())
        except TaxFormError as error:
            self.notice.setText(str(error))
            return None
        rows = data["rows"]
        if employee_id is None:
            employee_id = self._selected_id(self.w2_table, self.w2rows, "employee_id")
        row = next((r for r in rows if r["employee_id"] == employee_id), None)
        if row is None:
            self.notice.setText("Select an employee in the W-2 table first. Nothing was exported.")
            return None
        info = self._saved_info()
        if info is None:
            return None
        fields = {"ssn": self.w2_ssn.text(), "address": self.w2_address.text()}
        try:
            pdf = tax_forms.w2_pdf(info, row, fields, data["year"])
            target = Path(path)
            target.write_bytes(pdf)
        except (TaxFormError, OSError) as error:
            self.notice.setText(f"W-2 draft not saved: {error}")
            return None
        self.notice.setText(f"Saved W-2 draft PDF for {row['name']} to {target}. Draft only: not "
                            "an official form and not for filing.")
        return target

    def do_w3_pdf(self, path):
        if not self._need_workspace():
            return None
        store = self._store()
        info = self._saved_info()
        if info is None:
            return None
        try:
            summary = tax_forms.w3_summary(store, self.year.text())
            pdf = tax_forms.w3_pdf(info, summary, summary["year"])
            target = Path(path)
            target.write_bytes(pdf)
        except (TaxFormError, OSError) as error:
            self.notice.setText(f"W-3 draft not saved: {error}")
            return None
        if summary["form_count"] == 0:
            self.notice.setText(f"Saved W-3 draft PDF with 0 forms to {target}. No pay runs are "
                                "saved for that year. Draft only: not for filing.")
        else:
            self.notice.setText(f"Saved W-3 draft PDF for {summary['form_count']} form(s) to "
                                f"{target}. Draft only: not an official form and not for filing.")
        return target

    def recipient_widget_fields(self, prefix):
        return {"recipient_name": getattr(self, f"{prefix}_name").text(),
                "recipient_address": getattr(self, f"{prefix}_address").text(),
                "tin": getattr(self, f"{prefix}_tin").text()}

    def do_nec_pdf(self, path, party_id=None):
        if not self._need_workspace():
            return None
        store = self._store()
        try:
            data = tax_forms.nec_rows(store, self.year.text())
        except TaxFormError as error:
            self.notice.setText(str(error))
            return None
        rows = data["rows"]
        if party_id is None:
            party_id = self._selected_id(self.nec_table, self.necrows, "party_id")
        row = next((r for r in rows if r["party_id"] == party_id), None)
        if row is None:
            self.notice.setText("Select a vendor in the 1099-NEC table first. Nothing was exported.")
            return None
        info = self._saved_info()
        if info is None:
            return None
        fields = {"recipient_name": self.nec_name.text(), "recipient_address": self.nec_address.text(),
                  "tin": self.nec_tin.text(), "state": self.nec_state.text(),
                  "state_id": self.nec_state_id.text(), "state_tax_withheld": self.nec_state_tax.text(),
                  "state_income": self.nec_state_income.text()}
        try:
            pdf = tax_forms.nec_pdf(info, row, fields, data["year"])
            target = Path(path)
            target.write_bytes(pdf)
        except (TaxFormError, OSError) as error:
            self.notice.setText(f"1099-NEC draft not saved: {error}")
            return None
        self.notice.setText(f"Saved 1099-NEC draft PDF for {row['name']} to {target}. Draft only: "
                            "not an official form and not for filing.")
        return target

    def do_misc_pdf(self, path):
        if not self._need_workspace():
            return None
        store = self._store()
        info = self._saved_info()
        if info is None:
            return None
        fields = {"recipient_name": self.misc_name.text(), "recipient_address": self.misc_address.text(),
                  "tin": self.misc_tin.text()}
        boxes = {key: edit.text() for key, edit in self.misc_boxes.items() if key not in ("16", "17", "18")}
        state_fields = {"16": self.misc_boxes["16"].text(), "17": self.misc_boxes["17"].text(),
                        "18": self.misc_boxes["18"].text()}
        try:
            pdf = tax_forms.misc_pdf(info, fields, boxes, state_fields, self.year.text())
            target = Path(path)
            target.write_bytes(pdf)
        except (TaxFormError, OSError) as error:
            self.notice.setText(f"1099-MISC draft not saved: {error}")
            return None
        self.notice.setText(f"Saved 1099-MISC draft PDF to {target}. Draft only: not an official "
                            "form and not for filing.")
        return target

    def _notice_saved(self, label, target, warnings):
        text = f"Saved filled {label} to {target}."
        if warnings:
            text += "\n" + "\n".join(f"- {warning}" for warning in warnings)
        self.notice.setText(text)

    def do_form941_pdf(self, path, quarter=None):
        if not self._need_workspace():
            return None
        if quarter is None:
            quarter = self.q941_quarter.currentData()
        deposits = self.q941_deposits.text().strip() or None
        schedule = self.q941_schedule.currentData() or None
        signer = {"name": self.q941_signer_name.text(), "title": self.q941_signer_title.text(),
                  "phone": self.q941_signer_phone.text()}
        try:
            _mapping, warnings = irs_form_941.fields_941(
                self._store(), self.year.text(), quarter, deposits=deposits, schedule=schedule,
                signer=signer)
            target = irs_form_941.fill_941_pdf(
                self._store(), self.year.text(), quarter, path, deposits=deposits,
                schedule=schedule, signer=signer)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Form 941 not saved: {error}")
            return None
        self._notice_saved(f"Form 941 (Q{quarter})", target, warnings)
        return target

    def do_form940_pdf(self, path):
        if not self._need_workspace():
            return None
        deposits = self.q940_deposits.text().strip() or None
        signer = {"printed_name": self.q940_signer_name.text(), "title": self.q940_signer_title.text(),
                  "phone": self.q940_signer_phone.text()}
        try:
            year = int(self.year.text().strip())
            _mapping, warnings = irs_form_940.fields_940(
                self._store(), year, deposits=deposits, signer=signer)
            target = irs_form_940.fill_940_pdf(
                self._store(), year, path, deposits=deposits, signer=signer)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Form 940 not saved: {error}")
            return None
        self._notice_saved("Form 940", target, warnings)
        return target

    def do_w2_official(self, path, employee_id=None):
        if not self._need_workspace():
            return None
        try:
            data = tax_forms.w2_rows(self._store(), self.year.text())
        except TaxFormError as error:
            self.notice.setText(str(error))
            return None
        rows = data["rows"]
        if employee_id is None:
            employee_id = self._selected_id(self.w2_table, self.w2rows, "employee_id")
        row = next((r for r in rows if r["employee_id"] == employee_id), None)
        if row is None:
            self.notice.setText("Select an employee in the W-2 table first. Nothing was saved.")
            return None
        info = self._saved_info()
        if info is None:
            return None
        fields = {"ssn": self.w2_ssn.text(), "address": self.w2_address.text()}
        try:
            _mapping, warnings = irs_form_w2.fields_w2(row, info, data["year"], fields)
            target = irs_form_w2.fill_w2_pdf(row, info, data["year"], path,
                                             employee_fields=fields)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Official W-2 not saved: {error}")
            return None
        self._notice_saved(f"Form W-2 for {row['name']}", target, warnings)
        return target

    def do_w3_official(self, path):
        if not self._need_workspace():
            return None
        info = self._saved_info()
        if info is None:
            return None
        try:
            summary = tax_forms.w3_summary(self._store(), self.year.text())
            _mapping, warnings = irs_form_w2.fields_w3(summary, info, summary["year"])
            target = irs_form_w2.fill_w3_pdf(summary, info, summary["year"], path)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Official W-3 not saved: {error}")
            return None
        self._notice_saved("Form W-3", target, warnings)
        return target

    def do_nec_official(self, path, party_id=None):
        if not self._need_workspace():
            return None
        store = self._store()
        try:
            data = tax_forms.nec_rows(store, self.year.text())
        except TaxFormError as error:
            self.notice.setText(str(error))
            return None
        rows = data["rows"]
        if party_id is None:
            party_id = self._selected_id(self.nec_table, self.necrows, "party_id")
        row = next((r for r in rows if r["party_id"] == party_id), None)
        if row is None:
            self.notice.setText("Select a vendor in the 1099-NEC table first. Nothing was saved.")
            return None
        info = self._saved_info()
        if info is None:
            return None
        recipient = {"tin": self.nec_tin.text(), "street": self.nec_address.text(),
                     "state": self.nec_state.text()}
        state_row = {"state_tax_withheld": self.nec_state_tax.text(),
                     "payer_state_no": self.nec_state_id.text(),
                     "state_income": self.nec_state_income.text()}
        state = {"row_1": state_row} if any(state_row.values()) else None
        try:
            _mapping, warnings = irs_form_1099.fields_nec(
                row, info, data["year"], recipient=recipient, state=state)
            target = irs_form_1099.fill_nec_pdf(row, info, data["year"], path,
                                                recipient=recipient, state=state)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Official 1099-NEC not saved: {error}")
            return None
        self._notice_saved(f"Form 1099-NEC for {row['name']}", target, warnings)
        return target

    def do_misc_official(self, path):
        if not self._need_workspace():
            return None
        info = self._saved_info()
        if info is None:
            return None
        recipient = {"name": self.misc_name.text(), "tin": self.misc_tin.text(),
                     "street": self.misc_address.text()}
        boxes = {key: edit.text() for key, edit in self.misc_boxes.items()
                 if key not in ("16", "17", "18")}
        try:
            _mapping, warnings = irs_form_1099.fields_misc(
                info, self.year.text(), recipient, boxes)
            target = irs_form_1099.fill_misc_pdf(
                info, self.year.text(), recipient, boxes, path)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Official 1099-MISC not saved: {error}")
            return None
        self._notice_saved("Form 1099-MISC", target, warnings)
        return target

    def do_w9_pdf(self, path):
        typed = {"name1": self.w9_name1.text(), "name2": self.w9_name2.text(),
                 "classification": self.w9_classification.currentData(),
                 "llc_code": self.w9_llc_code.text(), "address": self.w9_address.text(),
                 "city_state_zip": self.w9_city_state_zip.text(), "ssn": self.w9_ssn.text(),
                 "ein": self.w9_ein.text(), "requester": self.w9_requester.text(),
                 "account_numbers": self.w9_account_numbers.text()}
        try:
            _mapping, warnings = irs_form_1099.fields_w9(typed)
            target = irs_form_1099.fill_w9_pdf(typed, path)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Form W-9 not saved: {error}")
            return None
        self._notice_saved("Form W-9", target, warnings)
        return target

    def do_w4_pdf(self, path):
        values = {"first_name_middle_initial": self.w4_first.text(), "last_name": self.w4_last.text(),
                  "address": self.w4_address.text(), "city_state_zip": self.w4_city_state_zip.text(),
                  "ssn": self.w4_ssn.text(), "filing_status": self.w4_filing.currentData() or None,
                  "multiple_jobs": self.w4_multiple_jobs.isChecked(),
                  "step3a_credit": self.w4_step3a.text().strip() or None,
                  "step3b_credit": self.w4_step3b.text().strip() or None,
                  "step4a_other_income": self.w4_step4a.text().strip() or None,
                  "step4b_deductions": self.w4_step4b.text().strip() or None,
                  "step4c_extra_withholding": self.w4_step4c.text().strip() or None,
                  "exempt": self.w4_exempt.isChecked()}
        try:
            _mapping, warnings = irs_form_w4.fields_w4(**values)
            target = irs_form_w4.fill_w4_pdf(path, **values)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Form W-4 not saved: {error}")
            return None
        self._notice_saved("Form W-4", target, warnings)
        return target

    def do_1096_pdf(self, path):
        try:
            total_forms = int(self.f1096_forms.text().strip())
        except ValueError:
            self.notice.setText("Form 1096 not saved: Box 3 total forms must be a whole number.")
            return None
        values = {"filer_name": self.f1096_filer.text(), "street_address": self.f1096_street.text(),
                  "room_suite": self.f1096_suite.text(), "city": self.f1096_city.text(),
                  "state": self.f1096_state.text(), "zip": self.f1096_zip.text(),
                  "contact_name": self.f1096_contact.text(), "phone": self.f1096_phone.text(),
                  "email": self.f1096_email.text(), "ein": self.f1096_ein.text(),
                  "ssn": self.f1096_ssn.text(), "total_forms": total_forms,
                  "federal_tax_withheld": self.f1096_withheld.text().strip(),
                  "total_amount": self.f1096_amount.text().strip(),
                  "form_type": self.f1096_type.currentData(), "title": self.f1096_title.text()}
        try:
            _mapping, warnings = irs_form_1096.fields_1096(**values)
            target = irs_form_1096.fill_1096_pdf(path, **values)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Form 1096 not saved: {error}")
            return None
        self._notice_saved("Form 1096", target, warnings)
        return target

    def do_form944_pdf(self, path):
        if not self._need_workspace():
            return None
        values = {"deposits": self.f944_deposits.text().strip() or None,
                  "overpayment_choice": self.f944_overpayment.currentData() or None,
                  "routing_number": self.f944_routing.text().strip() or None,
                  "account_number": self.f944_account.text().strip() or None,
                  "account_type": self.f944_account_type.currentData() or None,
                  "signer": {"printed_name": self.f944_signer_name.text(),
                             "title": self.f944_signer_title.text(),
                             "phone": self.f944_signer_phone.text()}}
        try:
            year = int(self.year.text().strip())
            _mapping, warnings = irs_form_944.fields_944(self._store(), year, **values)
            target = irs_form_944.fill_944_pdf(self._store(), year, path, **values)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Form 944 not saved: {error}")
            return None
        self._notice_saved("Form 944", target, warnings)
        return target

    def do_w2c_pdf(self, path):
        boxes = {}
        for box, row in self.w2c_box_rows.items():
            previous = self.w2c_boxes.item(row, 1).text().strip()
            correct = self.w2c_boxes.item(row, 2).text().strip()
            entry = {}
            if previous:
                entry["previous"] = previous
            if correct:
                entry["correct"] = correct
            if entry:
                boxes[box] = entry
        values = {"employer_name_address": self.w2c_employer.text(), "employer_ein": self.w2c_ein.text(),
                  "tax_year": self.w2c_year.text(),
                  "employee_correct_ssn": self.w2c_correct_ssn.text(),
                  "corrected_ssn_name": self.w2c_corrected_check.isChecked(),
                  "previously_reported_ssn": self.w2c_prev_ssn.text(),
                  "previously_reported_name": self.w2c_prev_name.text(),
                  "employee_first_name": self.w2c_first.text(),
                  "employee_last_name": self.w2c_last.text(),
                  "employee_suffix": self.w2c_suffix.text(),
                  "employee_address": self.w2c_address.text(), "boxes": boxes}
        try:
            _mapping, warnings = irs_form_w2c.fields_w2c(**values)
            target = irs_form_w2c.fill_w2c_pdf(path, **values)
        except (ValueError, OSError) as error:
            self.notice.setText(f"Form W-2c not saved: {error}")
            return None
        self._notice_saved("Form W-2c", target, warnings)
        return target

    def _on_save_setup(self):
        self.do_save_setup()

    def _on_w2_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save W-2 draft PDF", "w2-draft.pdf",
                                                    "PDF (*.pdf)")
        if path:
            self.do_w2_pdf(path)

    def _on_w3_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save W-3 draft PDF", "w3-draft.pdf",
                                                    "PDF (*.pdf)")
        if path:
            self.do_w3_pdf(path)

    def _on_nec_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save 1099-NEC draft PDF", "1099-nec-draft.pdf",
                                                    "PDF (*.pdf)")
        if path:
            self.do_nec_pdf(path)

    def _on_misc_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save 1099-MISC draft PDF", "1099-misc-draft.pdf",
                                                    "PDF (*.pdf)")
        if path:
            self.do_misc_pdf(path)

    def _on_form941_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form 941 PDF",
                                                    "form-941.pdf", "PDF (*.pdf)")
        if path:
            self.do_form941_pdf(path)

    def _on_form940_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form 940 PDF",
                                                    "form-940.pdf", "PDF (*.pdf)")
        if path:
            self.do_form940_pdf(path)

    def _on_w2_official(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form W-2 PDF",
                                                    "form-w2.pdf", "PDF (*.pdf)")
        if path:
            self.do_w2_official(path)

    def _on_w3_official(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form W-3 PDF",
                                                    "form-w3.pdf", "PDF (*.pdf)")
        if path:
            self.do_w3_official(path)

    def _on_nec_official(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form 1099-NEC PDF",
                                                    "form-1099-nec.pdf", "PDF (*.pdf)")
        if path:
            self.do_nec_official(path)

    def _on_misc_official(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form 1099-MISC PDF",
                                                    "form-1099-misc.pdf", "PDF (*.pdf)")
        if path:
            self.do_misc_official(path)

    def _on_w9_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form W-9 PDF",
                                                    "form-w9.pdf", "PDF (*.pdf)")
        if path:
            self.do_w9_pdf(path)

    def _on_w4_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form W-4 PDF",
                                                    "form-w4.pdf", "PDF (*.pdf)")
        if path:
            self.do_w4_pdf(path)

    def _on_1096_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form 1096 PDF",
                                                    "form-1096.pdf", "PDF (*.pdf)")
        if path:
            self.do_1096_pdf(path)

    def _on_form944_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form 944 PDF",
                                                    "form-944.pdf", "PDF (*.pdf)")
        if path:
            self.do_form944_pdf(path)

    def _on_w2c_pdf(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save filled Form W-2c PDF",
                                                    "form-w2c.pdf", "PDF (*.pdf)")
        if path:
            self.do_w2c_pdf(path)

    def _on_pick_nec(self, row, _column):
        if 0 <= row < len(self.necrows):
            self.nec_name.setText(self.necrows[row]["name"])
            self.nec_address.setText(self.necrows[row].get("address", ""))

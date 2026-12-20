"""Report designer screen: pick a base report, choose account rows, add formula rows, save it
in the company file and run or export the result. Figures come from services.run_report and
aera.report_designer; this widget only lays out controls, the table and the notice.
"""
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QComboBox, QDateEdit, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import export, report_designer as rd, report_footnotes
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.report_view import export_report

FILTERS = {"csv": "CSV (*.csv)", "pdf": "PDF (*.pdf)"}


def _date(value):
    edit = QDateEdit(value)
    edit.setCalendarPopup(True)
    edit.setDisplayFormat("yyyy-MM-dd")
    return edit


class ReportDesignerPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._result = None
        self.current_design_id = ""
        today = QDate.currentDate()

        self.heading = QLabel("<h2>Report designer</h2>")
        self.saved = QComboBox()
        self.saved.setMinimumWidth(200)
        self.load_saved_button = QPushButton("Load saved")
        self.load_saved_button.clicked.connect(self._on_load_saved)
        self.new_button = QPushButton("New report")
        self.new_button.clicked.connect(self._on_new)
        top = QHBoxLayout()
        top.addWidget(QLabel("Saved reports"))
        top.addWidget(self.saved)
        top.addWidget(self.load_saved_button)
        top.addWidget(self.new_button)
        top.addStretch(1)

        self.name = QLineEdit()
        self.name.setPlaceholderText("Report name")
        self.kind = QComboBox()
        for key in rd.KINDS:
            self.kind.addItem(rd.KIND_LABELS[key], key)
        self.start = _date(QDate(today.year(), 1, 1))
        self.end = _date(today)
        self.load_rows_button = QPushButton("Load rows")
        self.load_rows_button.clicked.connect(self.do_load_rows)
        fields = QHBoxLayout()
        for label, widget in (("Name", self.name), ("Base report", self.kind),
                              ("From", self.start), ("To", self.end)):
            fields.addWidget(QLabel(label))
            fields.addWidget(widget)
        fields.addWidget(self.load_rows_button)
        fields.addStretch(1)

        self.accounts = QListWidget()
        self.accounts.setMinimumHeight(120)
        self.accounts.setToolTip("Tick the account rows to include. The identifier in brackets "
                                 "is the name to use in formulas.")
        self.formulas = QTableWidget(0, 2)
        self.formulas.setHorizontalHeaderLabels(["Formula label", "Expression"])
        self.formulas.horizontalHeader().setStretchLastSection(True)
        self.formulas.verticalHeader().setVisible(False)
        self.formulas.setMinimumHeight(110)
        add_formula = QPushButton("Add formula")
        add_formula.clicked.connect(lambda _checked=False: self.do_add_formula())
        remove_formula = QPushButton("Remove formula")
        remove_formula.clicked.connect(self.do_remove_formula)
        formula_controls = QHBoxLayout()
        formula_controls.addWidget(add_formula)
        formula_controls.addWidget(remove_formula)
        formula_controls.addStretch(1)
        hint = QLabel("Formulas use row identifiers and earlier formula labels with + - * / and "
                      "parentheses. Example: DEMO_income__synthetic - DEMO_expense__synthetic")
        hint.setWordWrap(True)

        actions = QHBoxLayout()
        self.save_button = QPushButton("Save report")
        self.save_button.clicked.connect(self.do_save)
        self.run_button = QPushButton("Run report")
        self.run_button.clicked.connect(self.do_run)
        self.csv_button = QPushButton("Export CSV")
        self.csv_button.clicked.connect(lambda _checked=False: self.do_export("csv"))
        self.pdf_button = QPushButton("Export PDF")
        self.pdf_button.clicked.connect(lambda _checked=False: self.do_export("pdf"))
        for button in (self.save_button, self.run_button, self.csv_button, self.pdf_button):
            actions.addWidget(button)
        actions.addStretch(1)

        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.table = QTableWidget(0, 0)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addLayout(top)
        layout.addLayout(fields)
        layout.addWidget(QLabel("Account rows (from the base report)"))
        layout.addWidget(self.accounts)
        layout.addWidget(QLabel("Formula rows"))
        layout.addWidget(self.formulas)
        layout.addLayout(formula_controls)
        layout.addWidget(hint)
        layout.addLayout(actions)
        layout.addWidget(self.notice)
        layout.addWidget(self.table)
        layout.addStretch(1)
        self.refresh()

    # --- helpers -------------------------------------------------------
    def _store(self):
        ws = self.window.workspace
        return None if ws is None else CompanyStore(ws.path)

    def _period(self):
        return self.start.date().toString("yyyy-MM-dd"), self.end.date().toString("yyyy-MM-dd")

    def _formula_pairs(self):
        pairs = []
        for row in range(self.formulas.rowCount()):
            label_item = self.formulas.item(row, 0)
            expr_item = self.formulas.item(row, 1)
            label = label_item.text() if label_item else ""
            expr = expr_item.text() if expr_item else ""
            if not label.strip() and not expr.strip():
                continue
            pairs.append((label, expr))
        return pairs

    def _checked_accounts(self):
        out = []
        for row in range(self.accounts.count()):
            item = self.accounts.item(row)
            if item.checkState() == Qt.Checked:
                out.append(item.data(Qt.UserRole))
        return out

    def _show(self, result):
        self.table.clear()
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        if result.rows:
            header, body = result.rows[0], result.rows[1:]
            self.table.setColumnCount(len(header))
            self.table.setHorizontalHeaderLabels(list(header))
            self.table.setRowCount(len(body))
            for row, values in enumerate(body):
                for column, value in enumerate(values):
                    self.table.setItem(row, column, QTableWidgetItem(str(value)))
            self.table.resizeColumnsToContents()
        ok = bool(result.exportable)
        self.csv_button.setEnabled(ok)
        self.pdf_button.setEnabled(ok)

    # --- saved designs ------------------------------------------------
    def refresh(self):
        self.saved.clear()
        store = self._store()
        self.load_saved_button.setEnabled(store is not None)
        self.new_button.setEnabled(store is not None)
        self.save_button.setEnabled(store is not None)
        if store is None:
            self.notice.setText("No company is open. Open or create a company to design reports.")
            self.accounts.clear()
            self.formulas.setRowCount(0)
            self._result = None
            self._show(rd.CustomResult("custom", "", (), "unavailable", "No company is open."))
            return
        try:
            designs = rd.list_designs(store)
        except rd.DesignerError as error:
            self.saved.addItem("(saved reports could not be read)", "")
            self.notice.setText(f"Saved reports could not be read: {error}")
            designs = ()
        for design in designs:
            self.saved.addItem(f"{design.name} (v{design.version})", design.definition_id)
        index = self.saved.findData(self.current_design_id) if self.current_design_id else -1
        self.saved.setCurrentIndex(max(index, 0))
        if not self.notice.text() or self.window.workspace is not None:
            self.notice.setText("Choose a base report and press Load rows, or open a saved report.")

    def _on_load_saved(self):
        self.do_load_selected()

    def do_load_selected(self):
        """Load the saved report picked in the combo into the fields. Returns the design or None."""
        store = self._store()
        definition_id = self.saved.currentData()
        if store is None or not definition_id:
            self.notice.setText("Choose a saved report to load.")
            return None
        try:
            design = rd.load_store(store).latest(definition_id)
        except rd.DesignerError as error:
            self.notice.setText(f"Saved report could not be loaded: {error}")
            return None
        self.current_design_id = design.definition_id
        self.name.setText(design.name)
        self.kind.setCurrentIndex(max(self.kind.findData(design.kind), 0))
        self.formulas.setRowCount(len(design.formulas))
        for row, (label, expression) in enumerate(design.formulas):
            self.formulas.setItem(row, 0, QTableWidgetItem(label))
            self.formulas.setItem(row, 1, QTableWidgetItem(expression))
        self.do_load_rows()
        for row in range(self.accounts.count()):
            item = self.accounts.item(row)
            item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in design.accounts else Qt.Unchecked)
        self.notice.setText(f"Loaded {design.name} (v{design.version}).")
        return design

    def _on_new(self):
        self.current_design_id = ""
        self.name.clear()
        self.kind.setCurrentIndex(0)
        self.formulas.setRowCount(0)
        for row in range(self.accounts.count()):
            self.accounts.item(row).setCheckState(Qt.Unchecked)
        self._result = None
        self._show(rd.CustomResult("custom", "", (), "unavailable", "Nothing run yet."))
        self.notice.setText("New report. Choose a base report, press Load rows, then tick accounts.")

    def do_load_rows(self):
        """Load the account rows available in the chosen base report for the chosen dates."""
        self.accounts.clear()
        try:
            start, end = self._period()
            kind = self.kind.currentData()
            base = services.run_report(self.window.workspace, kind, start, end)
            variables = rd.available_variables(kind, base)
        except rd.DesignerError as error:
            self.notice.setText(f"Rows not loaded: {error}")
            return ()
        for ident, label, amount in variables:
            item = QListWidgetItem(f"{label}  [{ident}]  {amount}")
            item.setData(Qt.UserRole, label)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.accounts.addItem(item)
        self.notice.setText(f"Loaded {len(variables)} account row(s) from {rd.KIND_LABELS[self.kind.currentData()]}.")
        return variables

    def do_add_formula(self, label="", expression=""):
        row = self.formulas.rowCount()
        self.formulas.insertRow(row)
        self.formulas.setItem(row, 0, QTableWidgetItem(label))
        self.formulas.setItem(row, 1, QTableWidgetItem(expression))

    def do_remove_formula(self):
        row = self.formulas.currentRow()
        if row >= 0:
            self.formulas.removeRow(row)
        return row

    # --- save, run, export --------------------------------------------
    def do_save(self):
        """Save the fields as a new version. Returns the saved Design or None."""
        store = self._store()
        if store is None:
            self.notice.setText("No company is open. Report not saved.")
            return None
        try:
            saved = rd.save_design(store, self.name.text(), self.kind.currentData(),
                                   self._checked_accounts(), self._formula_pairs(),
                                   self.current_design_id or None)
        except rd.DesignerError as error:
            self.notice.setText(f"Report not saved: {error}")
            return None
        self.current_design_id = saved.definition_id
        self.refresh()
        self.notice.setText(f"Saved {saved.name} (v{saved.version}).")
        return saved

    def do_run(self):
        """Run the fields as they are (no save needed). Returns the CustomResult or None."""
        store = self._store()
        if store is None:
            self.notice.setText("No company is open. Nothing to run.")
            return None
        try:
            design = rd.validate(rd.Design(self.name.text(), self.kind.currentData(),
                                           tuple(self._checked_accounts()),
                                           rd._clean_formulas(self._formula_pairs())))
            start, end = self._period()
            base = services.run_report(self.window.workspace, design.kind, start, end)
            result = rd.run_design(design, base)
        except rd.DesignerError as error:
            self.notice.setText(f"Report not run: {error}")
            self._show(rd.CustomResult("custom", "", (), "unavailable", str(error)))
            return None
        self._result = result
        self._show(result)
        self.notice.setText(f"{result.title}: {len(result.rows) - 1} row(s).")
        return result

    def do_export(self, fmt, path=None):
        """Export the last run report to a CSV or PDF file. Returns True on success."""
        result = self._result
        if result is None or not result.exportable:
            self.notice.setText("Nothing to export: run the report first.")
            return False
        if fmt not in FILTERS:
            self.notice.setText(f"Export failed: unknown format {fmt!r}.")
            return False
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Export custom report",
                                                  f"{result.kind}.{fmt}", FILTERS[fmt])
            if not path:
                return False
        path = str(path)
        if not path.lower().endswith(f".{fmt}"):
            path += f".{fmt}"
        store = self._store()
        notes = report_footnotes.notes_for_store(store) if store is not None else ()
        try:
            data = export_report(result, fmt, footnotes=notes)
        except (export.ExportDependencyError, ValueError) as error:
            self.notice.setText(f"Export failed: {error}")
            return False
        try:
            if isinstance(data, str):
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    handle.write(data)
            else:
                with open(path, "wb") as handle:
                    handle.write(data)
        except OSError as error:
            self.notice.setText(f"Export failed: {error}")
            return False
        self.notice.setText(f"Exported {result.title} to {path}.")
        return True

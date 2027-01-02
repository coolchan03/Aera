"""Reports screen: report, date range, account filter, table and CSV, HTML, XLSX and PDF export.

Figures come from services.run_report (aera.reports). This widget only lays out the controls, the
table and the notice; an unavailable report shows its reason and no figures.
"""
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QMessageBox, QInputDialog, QComboBox, QDateEdit, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import export
from aera.storage import CompanyStore
from aera.ui import entry_service, report_templates, services
from aera.ui.report_view import (COLUMN_CHOICES, EXPORT_FORMATS, REPORTS, TAG_REPORTS, ReportResult, apply_columns, apply_formulas, export_report,
                                 formula_names)

_FILTERS = {"csv": "CSV (*.csv)", "html": "HTML (*.html)", "xlsx": "Excel workbook (*.xlsx)",
            "pdf": "PDF (*.pdf)"}


def _shrinkable(box, letters):
    """Let a pick list be narrower than its longest entry; the open list still shows each one whole."""
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(letters)
    box.view().setTextElideMode(Qt.ElideNone)


class ReportsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._result = None
        self.formulas = []  # (label, expression) calculated rows
        self.column_formulas = []  # (label, expression) calculated columns
        today = QDate.currentDate()

        self.kind = QComboBox()
        for key, label in REPORTS:
            self.kind.addItem(label, key)
        self.start = self._date(QDate(today.year(), 1, 1))
        self.end = self._date(today)
        self.period = QComboBox()
        self.period.addItem("Custom", "")
        for key, label in services.PERIODS:
            self.period.addItem(label, key)
        self.period.setAccessibleName("Report dates")
        self.period.currentIndexChanged.connect(lambda _index: self.choose_period())
        for edit in (self.start, self.end):
            edit.dateChanged.connect(lambda _date: self._dates_typed())
        self.columns = QComboBox()
        for key, label in COLUMN_CHOICES:
            self.columns.addItem(label, key)
        self.columns.setToolTip("Compare by fiscal year, fiscal quarter or month between the two dates")
        self.account = QComboBox()
        self.run_button = QPushButton("Run report")
        self.run_button.setProperty("primary", True)
        self.run_button.clicked.connect(self.run)
        self.kind.currentIndexChanged.connect(lambda _index: self._sync_controls())

        # Long report and account names must not push the Run button off a 1366-pixel screen.
        for box, letters in ((self.kind, 18), (self.account, 10)):
            _shrinkable(box, letters)
        controls, more = QHBoxLayout(), QHBoxLayout()
        for label, widget in (("Report", self.kind), ("Dates", self.period), ("From", self.start), ("To", self.end),
                              ("Columns", self.columns), ("Account", self.account)):
            caption = QLabel(label)
            caption.setBuddy(widget)
            row = more if widget in (self.columns, self.account) else controls
            row.addWidget(caption)
            row.addWidget(widget, 1 if widget is self.account else 0)
        controls.addStretch(1)
        more.addWidget(self.run_button)

        self.formula_label = QLineEdit()
        self.formula_text = QLineEdit()
        self.formula_text.setPlaceholderText("for example ratio(net_income, total_income) * 100")
        self.template_name = QLineEdit()
        self.templates = QComboBox()
        self.templates.setAccessibleName("Saved templates")
        _shrinkable(self.templates, 12)
        calculated = QHBoxLayout()
        for label, widget, stretch in (("Label", self.formula_label, 1), ("Formula", self.formula_text, 2)):
            caption = QLabel(label)
            caption.setBuddy(widget)
            calculated.addWidget(caption)
            calculated.addWidget(widget, stretch)
        for text, action in (("Add row", self.add_formula), ("Add column", self.add_column),
                             ("Remove added", self.clear_formulas)):
            button = QPushButton(text)
            button.clicked.connect(lambda _checked=False, a=action: a())
            calculated.addWidget(button)
        saved = QHBoxLayout()
        saved.addWidget(QLabel("Template name"))
        saved.addWidget(self.template_name, 1)
        save_button = QPushButton("Save template")
        save_button.clicked.connect(lambda _checked=False: self.save_template())
        saved.addWidget(save_button)
        saved.addWidget(self.templates, 1)
        load_button = QPushButton("Use template")
        load_button.clicked.connect(lambda _checked=False: self.load_template())
        saved.addWidget(load_button)

        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.table = QTableWidget(0, 0)
        self.table.cellDoubleClicked.connect(lambda row, column: self.drill(row, column))
        self.table.setToolTip("Double-click an account line to open its ledger")
        self.table.verticalHeader().setVisible(False)
        self.exports = {}
        exports = QHBoxLayout()
        exports.addWidget(QLabel("Export"))
        for fmt in EXPORT_FORMATS:
            button = QPushButton(fmt.upper())
            button.clicked.connect(lambda _checked=False, f=fmt: self.export(f))
            self.exports[fmt] = button
            exports.addWidget(button)
        exports.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addLayout(more)
        layout.addLayout(calculated)
        layout.addLayout(saved)
        layout.addWidget(self.notice)
        package = QPushButton("Financial package...")
        package.clicked.connect(lambda _c=False: self.package_requested())
        design = QPushButton("Design report...")
        design.clicked.connect(lambda _c=False: self.design_requested())
        keep, self.copies = QPushButton("Keep a copy..."), QComboBox()
        self.copies.setAccessibleName("Kept reports")
        _shrinkable(self.copies, 16)
        show, compare = QPushButton("Show kept report"), QPushButton("Compare with the books")
        for button, action in ((keep, self.keep_requested), (show, self.show_kept), (compare, self.compare_kept)):
            button.clicked.connect(lambda _c=False, a=action: a())
        kept = QHBoxLayout()
        for widget, stretch in ((package, 0), (design, 0), (keep, 0), (self.copies, 1), (show, 0), (compare, 0)):
            kept.addWidget(widget, stretch)
        layout.addLayout(kept)
        layout.addWidget(self.table)
        layout.addLayout(exports)
        self._sync_controls()
        self.run()

    @staticmethod
    def _date(value):
        edit = QDateEdit(value)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("yyyy-MM-dd")
        return edit

    def _sync_controls(self):
        ledger = self.kind.currentData() == "general_ledger"
        self.account.setEnabled(ledger or self.kind.currentData() in ("customer_statement", "printed_invoice", "packing_slip",
                                                             "printed_order"))
        self.columns.setEnabled(not ledger and self.kind.currentData() not in ("general_ledger_all", "audit_trail", "account_list", "customer_contacts", "vendor_contacts", "by_customer", "by_vendor", "unemployment",
                                                                       "federal_deposits", "tip_credit", "form_figures", *services.BOOK_REPORTS, "state_programs",
                                                                       "state_wage_detail", "sales_tax_figures", "backup_withholding", "bank_duplicates")
                                and not self._by_tag() and not str(self.kind.currentData() or "").startswith("design:"))

    def _by_tag(self):
        kind = self.kind.currentData() or ""
        return kind in TAG_REPORTS or kind.startswith("by_tag")

    def showEvent(self, event):
        self._fill_kinds()
        super().showEvent(event)

    def design_requested(self):
        """Design a report, or change the saved one that is chosen; it then shows in the report list and runs."""
        from aera.ui import report_designer
        from aera.ui.report_design_dialog import ReportDesignDialog
        workspace = self.window.workspace
        if workspace is None:
            return None
        kind = self.kind.currentData() or ""
        current = report_designer.saved(workspace).get(kind[len("design:"):]) if kind.startswith("design:") else None
        dialog = ReportDesignDialog(workspace, self, current)
        if dialog.exec() != dialog.Accepted:
            return None
        self._fill_kinds()
        self.kind.setCurrentIndex(max(self.kind.findData("design:" + dialog.saved["name"]), 0))
        self.run()
        return dialog.saved

    def _fill_kinds(self):
        """One report for each kind of tag the company added and each designed report, after the built-in ones."""
        own = services.report_choices(self.window.workspace)[len(REPORTS):]
        if own == [(self.kind.itemData(i), self.kind.itemText(i)) for i in range(len(REPORTS), self.kind.count())]:
            return
        chosen = self.kind.currentData()
        while self.kind.count() > len(REPORTS):
            self.kind.removeItem(len(REPORTS))
        for key, label in own:
            self.kind.addItem(label, key)
        self.kind.setCurrentIndex(max(self.kind.findData(chosen), 0))

    def _fill_accounts(self):
        current = self.account.currentData()
        self.account.clear()
        self.account.addItem("Choose account", None)
        for account_id, name in services.report_accounts(self.window.workspace):
            self.account.addItem(name, account_id)
        index = self.account.findData(current)
        self.account.setCurrentIndex(max(index, 0))

    def run(self):
        self._fill_kinds()
        self._fill_accounts()
        result = services.run_report(
            self.window.workspace, self.kind.currentData(),
            self.start.date().toString("yyyy-MM-dd"), self.end.date().toString("yyyy-MM-dd"),
            account=self.account.currentData(),
            columns=self.columns.currentData() if self.columns.isEnabled() else "total")
        self._names = formula_names(result)
        result = apply_columns(apply_formulas(result, self.formulas), self.column_formulas)
        self.formula_text.setToolTip("Row names: " + ", ".join(self._names) +
                                     "\nColumn formulas use c1, c2, ... for the amount columns, and total.")
        self._result = result
        self._show(result)
        self._fill_templates()
        self._fill_copies()

    def _fill_copies(self):
        chosen = self.copies.currentData()
        self.copies.clear()
        for copy in services.kept_reports(self.window.workspace):
            self.copies.addItem(f"{copy['number']}. {copy['title']}, kept {copy['saved_at'][:10]}"
                                + (f" ({copy['note']})" if copy["note"] else ""), copy["number"])
        self.copies.setCurrentIndex(max(self.copies.findData(chosen), 0 if self.copies.count() else -1))

    def keep_requested(self):
        note, ok = QInputDialog.getText(self, "Keep a copy", "Note (optional), for example who it was sent to:")
        if ok:
            self.keep(note)

    def keep(self, note=""):
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        if self.formulas or self.column_formulas:
            self.notice.setText("Not kept: remove the calculated rows and columns first. A copy is checked against the books.")
            return
        try:
            made = services.keep_report(
                self.window.workspace, self.kind.currentData(), self.start.date().toString("yyyy-MM-dd"),
                self.end.date().toString("yyyy-MM-dd"), account=self.account.currentData(),
                columns=self.columns.currentData() if self.columns.isEnabled() else "total", note=note)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not kept: {error}")
            return
        self._fill_copies()
        self.copies.setCurrentIndex(self.copies.findData(made["number"]))
        self.notice.setText(f"Kept as number {made['number']}.")

    def _with_kept(self, action):
        if self.copies.currentData() is None:
            self.notice.setText("No report has been kept yet.")
            return
        try:
            action(self.copies.currentData())
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))

    def show_kept(self):
        def show(number):
            copy = services.kept_report(self.window.workspace, number)
            self._result = ReportResult(copy["kind"], f"{copy['title']} (kept {copy['saved_at'][:10]})",
                                        tuple(map(tuple, copy["rows"])), amount_columns=copy["amount_columns"])
            self._show(self._result)
        self._with_kept(show)

    def compare_kept(self):
        def compare(number):
            rows, message = services.compare_kept_report(self.window.workspace, number)
            self._result = ReportResult("compare", "Differences", rows, "ok" if rows else "no data")
            self._show(self._result)
            self.notice.setText(message)
        self._with_kept(compare)

    def _store(self):
        workspace = self.window.workspace
        return None if workspace is None else CompanyStore(workspace.path)

    def _fill_templates(self):
        current = self.templates.currentText()
        self.templates.clear()
        store = self._store()
        self._templates = report_templates.saved(store) if store else []
        self.templates.addItems([t.name for t in self._templates])
        self.templates.setCurrentIndex(max(self.templates.findText(current), 0 if self._templates else -1))

    def add_formula(self):
        label, expression = self.formula_label.text().strip(), self.formula_text.text().strip()
        if not label or not expression:
            self.notice.setText("A calculated row needs a label and a formula.")
            return
        if label in [a for a, _b in self.formulas]:
            self.notice.setText(f"There is already a calculated row called {label!r}.")
            return
        self.run()
        trial = apply_formulas(self._result, [(label, expression)])
        if trial.state != "ok":
            self.notice.setText(trial.reason or "Run a report before adding a row.")
            return
        self.formulas.append((label, expression))
        self.run()

    def add_column(self):
        label, expression = self.formula_label.text().strip(), self.formula_text.text().strip()
        if not label or not expression:
            self.notice.setText("A calculated column needs a label and a formula, for example c2 - c1.")
            return
        if label in [a for a, _b in self.column_formulas + self.formulas]:
            self.notice.setText(f"There is already a calculated row or column called {label!r}.")
            return
        self.run()
        trial = apply_columns(self._result, [(label, expression)])
        if trial.state != "ok":
            self.notice.setText(trial.reason or "Run a report before adding a column.")
            return
        self.column_formulas.append((label, expression))
        self.run()

    def clear_formulas(self):
        self.formulas, self.column_formulas = [], []
        self.run()

    def save_template(self):
        store = self._store()
        if store is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        try:
            report_templates.save(store, self.template_name.text(), self.kind.currentData(),
                                  self.columns.currentData(), self.formulas, self.column_formulas)
        except ValueError as error:
            self.notice.setText(f"Template not saved: {error}")
            return
        self._fill_templates()
        self.templates.setCurrentIndex(self.templates.findText(self.template_name.text().strip()))
        self.notice.setText(f"Saved template {self.template_name.text().strip()!r}.")

    def load_template(self):
        index = self.templates.currentIndex()
        if index < 0:
            self.notice.setText("No saved template to use.")
            return
        template = self._templates[index]
        self.kind.setCurrentIndex(self.kind.findData(template.kind))
        self.columns.setCurrentIndex(self.columns.findData(template.columns))
        self.formulas = list(template.formulas)
        self.column_formulas = list(template.column_formulas)
        self.template_name.setText(template.name)
        self.run()

    def choose_period(self):
        key = self.period.currentData()
        if not key:
            return
        dates = services.company_period_range(self.window.workspace, key)
        for edit, value in zip((self.start, self.end), dates):
            edit.blockSignals(True)
            edit.setDate(QDate.fromString(value, "yyyy-MM-dd"))
            edit.blockSignals(False)
        self.run()

    def _dates_typed(self):
        self.period.blockSignals(True)
        self.period.setCurrentIndex(0)
        self.period.blockSignals(False)

    def save_package(self, path, prepared_by, note):
        """One HTML or PDF file: cover, P&L, balance sheet, trial balance and the note."""
        from aera.package import Cover
        from aera.package_bundle import PackageBundle, Table, bundle_to_html, bundle_to_pdf
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open.")
            return False
        start, end = (d.date().toString("yyyy-MM-dd") for d in (self.start, self.end))
        try:
            services.require(workspace, "export")
            notes = {"1": note.strip()} if note.strip() else {}
            tables, revision = [], workspace.summary()["generation"]
            for kind in ("profit_and_loss", "balance_sheet", "trial_balance"):
                result = services.run_report(workspace, kind, start, end)
                if result.exportable:
                    tables.append(Table(result.title, tuple(tuple(r) for r in result.rows), tuple(notes)))
            period = f"{start or 'start'} to {end or 'latest'}"
            bundle = PackageBundle(Cover("Financial statements", workspace.name, period,
                                         prepared_by.strip(), revision), tuple(tables), notes)
            as_pdf = str(path).lower().endswith(".pdf")
            with open(path, "wb") as handle:
                made = bundle_to_pdf(bundle) if as_pdf else bundle_to_html(bundle)
                handle.write(made if isinstance(made, bytes) else made.encode("utf-8"))
        except (ValueError, PermissionError, OSError) as error:
            self.notice.setText(f"Package not saved: {error}")
            return False
        self.notice.setText(f"Saved {path}.")
        return True

    def package_requested(self):
        who, ok = QInputDialog.getText(self, "Financial package", "Prepared by:")
        if not ok:
            return
        note, ok = QInputDialog.getMultiLineText(self, "Financial package", "Note to include (optional):")
        if not ok:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save package", "statements.pdf", "PDF (*.pdf);;HTML (*.html)")
        if path:
            self.save_package(path, who, note)

    def drill(self, row, column=None):
        """From a summary line open that account's ledger; from a ledger line show the whole entry; from a
        customer or vendor line show its invoices or bills; from a job, project, class or fund amount show
        the entries behind it."""
        if self._by_tag() and column is not None and column >= 2 \
                and column < self.table.columnCount() - 1 - len(self.column_formulas):
            header, account = self.table.horizontalHeaderItem(column), self.table.item(row, 1)
            if header and account:
                start, end = (d.date().toString("yyyy-MM-dd") for d in (self.start, self.end))
                text = services.tag_entries_text(self.window.workspace, start, end, self.kind.currentData(),
                                                 header.text(), account.text())
                QMessageBox.information(self, f"{header.text()}: {account.text()}", text or "No entries.")
                return
        if self.kind.currentData() in ("by_customer", "by_vendor"):
            item = self.table.item(row, 0)
            start, end = (d.date().toString("yyyy-MM-dd") for d in (self.start, self.end))
            text = services.report_documents_text(self.window.workspace, start, end, self.kind.currentData(),
                                                  item.text() if item else "")
            if text:
                QMessageBox.information(self, item.text(), text)
            return
        if self.kind.currentData() == "general_ledger":
            text = self.entry_text(row)
            if text:
                QMessageBox.information(self, "Entry", text)
            return
        labels = [self.table.item(row, c).text().strip() for c in (1, 0) if self.table.item(row, c)]
        for label in labels:
            for index in range(self.account.count()):
                if self.account.itemData(index) and self.account.itemText(index).strip() == label:
                    self.kind.setCurrentIndex(self.kind.findData("general_ledger"))
                    self.account.setCurrentIndex(index)
                    self.run()
                    return

    def entry_text(self, row):
        """Every line of the entry on one general-ledger row, or "" for a balance row."""
        ids = self._result.ids
        identity = ids[row + 1] if 0 <= row + 1 < len(ids) else ""
        if not identity:
            return ""
        _types, names, _cash = services.company_types(self.window.workspace)
        for posting in entry_service.saved_postings(self.window.workspace):
            if posting["command_id"] == identity:
                lines = [f"{posting['posted_on']}  {posting.get('description', '')}"]
                lines += [f"{names.get(account, account)}: {value}" for account, value in posting["splits"]]
                return "\n".join(lines)
        return ""

    def _show(self, result):
        self.table.clear()
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        if result.rows:
            header, body = result.rows[0], result.rows[1:]
            first_amount = len(header) - result.amount_columns
            right = Qt.AlignRight | Qt.AlignVCenter
            self.table.setColumnCount(len(header))
            self.table.setHorizontalHeaderLabels(list(header))
            self.table.setRowCount(len(body))
            for row, values in enumerate(body):
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    if column >= first_amount:
                        item.setTextAlignment(right)
                    self.table.setItem(row, column, item)
            for column in range(len(header)):
                align = right if column >= first_amount else Qt.AlignLeft | Qt.AlignVCenter
                self.table.horizontalHeaderItem(column).setTextAlignment(align)
            self.table.resizeColumnsToContents()
        if result.state == "ok":
            self.notice.setText(result.title)
        elif result.state == "no data":
            self.notice.setText(f"{result.title}: {result.reason}")
        else:
            self.notice.setText(f"{result.title} is not available. {result.reason}")
        for button in self.exports.values():
            button.setEnabled(result.exportable)

    def export(self, fmt):
        result = self._result
        if result is None or not result.exportable:
            self.notice.setText("Nothing to export: the report has no figures.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export report", f"{result.kind}.{fmt}", _FILTERS[fmt])
        if not path:
            return
        if not path.lower().endswith(f".{fmt}"):
            path += f".{fmt}"
        try:
            data = export_report(result, fmt)
        except (export.ExportDependencyError, ValueError) as error:
            self.notice.setText(f"Export failed: {error}")
            return
        if isinstance(data, str):
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(data)
        else:
            with open(path, "wb") as handle:
                handle.write(data)
        self.notice.setText(f"Exported {result.title} to {path}")

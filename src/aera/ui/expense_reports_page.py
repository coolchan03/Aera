"""Employee expense reports screen: reports saved in the company file.

Reports are saved in records group "expense_reports" (aera.expense_reports). The workflow is
records only: approving or marking a report reimbursed does not pay anyone and never posts to
the ledger.
"""
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import expense_reports
from aera.expense_reports import ExpenseReportError
from aera.storage import CompanyStore
from aera import report_footnotes
from aera.ui import entry_service

COLUMNS = ("Number", "Employee", "Purpose", "Date", "Status", "Total", "Posted")
LINE_COLUMNS = ("Date", "Category", "Description", "Amount", "Account")
STATUS = ("Expense reports are saved inside this company file. Approving a report or marking it "
          "reimbursed does not pay anyone. Post reimbursement posts one journal (debit each line "
          "account, credit the payment account) when a ledger engine is available; otherwise "
          "nothing posts.")


def _fill_accounts(combo, accounts, selected=""):
    combo.addItem("(not set)", "")
    for acct_id, name, _type in accounts or ():
        combo.addItem(f"{name} ({acct_id})", acct_id)
    if selected:
        index = combo.findData(selected)
        if index < 0:
            combo.addItem(f"{selected} (current)", selected)
            index = combo.findData(selected)
        combo.setCurrentIndex(index)


class ReportDialog(QDialog):
    """New or edited expense report: employee, purpose, date, note and expense lines."""

    def __init__(self, record=None, parent=None, accounts=None):
        super().__init__(parent)
        self.accounts = list(accounts or [])
        self.setWindowTitle("Edit expense report" if record is not None else "New expense report")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.employee = QLineEdit()
        self.employee.setPlaceholderText("employee name (required)")
        self.purpose = QLineEdit()
        self.purpose.setPlaceholderText("required, e.g. client visit")
        self.report_date = QLineEdit((record["date"] if record else date.today().isoformat()))
        self.note = QLineEdit()
        self.payment_account = QComboBox()
        _fill_accounts(self.payment_account, self.accounts,
                        record.get("payment_account_id", "") if record else "")
        form.addRow("Employee", self.employee)
        form.addRow("Purpose", self.purpose)
        form.addRow("Date", self.report_date)
        form.addRow("Note", self.note)
        form.addRow("Payment account (for posting)", self.payment_account)
        layout.addLayout(form)
        self.lines = QTableWidget(0, 5)
        self.lines.setHorizontalHeaderLabels(list(LINE_COLUMNS))
        self.lines.horizontalHeader().setStretchLastSection(True)
        self.lines.verticalHeader().setVisible(False)
        self.lines.setFixedHeight(140)
        self.lines.itemChanged.connect(lambda _item: self._total())
        layout.addWidget(self.lines)
        row = QHBoxLayout()
        self.add_button = QPushButton("Add line")
        self.remove_button = QPushButton("Remove line")
        self.add_button.clicked.connect(lambda: self.add_line())
        self.remove_button.clicked.connect(self._remove_line)
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.total_label = QLabel("Total: 0.00")
        layout.addWidget(self.total_label)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if record is not None:
            self.employee.setText(record["employee"])
            self.purpose.setText(record["purpose"])
            self.report_date.setText(record["date"])
            self.note.setText(record["note"])
            for line in record["lines"]:
                self.add_line(line["date"], line["category"], line["description"], line["amount"],
                              line.get("account_id", ""))
        else:
            self.add_line(date.today().isoformat())
        self._total()

    def add_line(self, day="", category="", description="", amount="", account_id=""):
        row = self.lines.rowCount()
        self.lines.insertRow(row)
        for column, text in enumerate((day, category, description, amount)):
            self.lines.setItem(row, column, QTableWidgetItem(str(text)))
        combo = QComboBox()
        _fill_accounts(combo, self.accounts, account_id)
        self.lines.setCellWidget(row, 4, combo)

    def _remove_line(self):
        row = self.lines.currentRow()
        if row >= 0:
            self.lines.removeRow(row)
            self._total()

    def _total(self):
        total = 0.0
        for row in range(self.lines.rowCount()):
            item = self.lines.item(row, 3)
            text = item.text().strip() if item is not None else ""
            if not text:
                continue
            try:
                total += float(text)
            except ValueError:
                self.total_label.setText("Total: check the line amounts")
                return
        self.total_label.setText(f"Total: {total:.2f}")

    def values(self):
        lines = []
        for row in range(self.lines.rowCount()):
            cells = [(self.lines.item(row, column).text() if self.lines.item(row, column) else "").strip()
                     for column in range(4)]
            if not any(cells):
                continue
            combo = self.lines.cellWidget(row, 4)
            account_id = (combo.currentData() or "") if isinstance(combo, QComboBox) else ""
            line = {"date": cells[0], "category": cells[1], "description": cells[2], "amount": cells[3]}
            if account_id:
                line["account_id"] = account_id
            lines.append(line)
        values = {"employee": self.employee.text(), "purpose": self.purpose.text(),
                  "date": self.report_date.text().strip(), "note": self.note.text(), "lines": lines}
        payment_account_id = self.payment_account.currentData() or ""
        if payment_account_id:
            values["payment_account_id"] = payment_account_id
        return values


class PostingDialog(QDialog):
    """Reimbursement posting inputs: date, reference and the payment account."""

    def __init__(self, accounts, record, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Post reimbursement")
        form = QFormLayout(self)
        self.on = QLineEdit(date.today().isoformat())
        self.ref = QLineEdit(record.get("reimbursement_ref", ""))
        self.payment_account = QComboBox()
        _fill_accounts(self.payment_account, accounts, record.get("payment_account_id", ""))
        form.addRow("Reimbursement date", self.on)
        form.addRow("Reference (optional)", self.ref)
        form.addRow("Payment account", self.payment_account)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"on": self.on.text().strip(), "ref": self.ref.text(),
                "payment_account_id": self.payment_account.currentData() or ""}


class ExpenseReportsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self._reports = []
        self.heading = QLabel("<h2>Expense reports</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.lines_table = QTableWidget(0, len(LINE_COLUMNS))
        self.lines_table.setHorizontalHeaderLabels(list(LINE_COLUMNS))
        self.lines_table.horizontalHeader().setStretchLastSection(True)
        self.lines_table.verticalHeader().setVisible(False)
        self.lines_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        row = QHBoxLayout()
        for label, handler in (("New report...", self._on_new), ("Edit report...", self._on_edit),
                               ("Submit", self._on_submit), ("Approve", self._on_approve),
                               ("Refuse", self._on_refuse), ("Mark reimbursed...", self._on_reimburse),
                               ("Post reimbursement...", self._on_post_reimbursement),
                               ("Reopen", self._on_reopen), ("Remove draft", self._on_remove),
                               ("Export CSV...", self._on_export)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addWidget(QLabel("Expense lines"))
        layout.addWidget(self.lines_table)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def refresh(self):
        self.table.setRowCount(0)
        self.lines_table.setRowCount(0)
        self._reports = []
        ws = self.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            self._reports = list(expense_reports.list_reports(self._store()))
        except ExpenseReportError as error:
            self.notice.setText(str(error))
            return
        for record in self._reports:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (record["number"], record["employee"], record["purpose"], record["date"],
                      record["status"], record["total"], "posted" if record["posted"] else "")
            for column, text in enumerate(values):
                item = QTableWidgetItem(str(text))
                item.setData(Qt.UserRole, record["report_id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        if self._reports:
            self.do_select(self._reports[0]["report_id"])
            self.notice.setText("")
        else:
            self.notice.setText("No expense reports saved yet.")

    def _find(self, report_id):
        return next((record for record in self._reports if record["report_id"] == report_id), None)

    def selected_report_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def do_select(self, report_id):
        """Show the expense lines of one saved report. Returns the record or None."""
        record = self._find(report_id)
        if record is None:
            self.notice.setText("Select an expense report in the table first.")
            return None
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == report_id:
                self.table.setCurrentCell(row, 0)
                break
        self.lines_table.setRowCount(0)
        for line in record["lines"]:
            row = self.lines_table.rowCount()
            self.lines_table.insertRow(row)
            for column, text in enumerate((line["date"], line["category"], line["description"],
                                           line["amount"], line.get("account_id", ""))):
                self.lines_table.setItem(row, column, QTableWidgetItem(str(text)))
        self.lines_table.resizeColumnsToContents()
        return record

    def _show(self, text):
        self.notice.setText(text)

    def _require_selection(self):
        report_id = self.selected_report_id()
        if report_id is None:
            self._show("Select an expense report in the table first.")
        return report_id

    def _no_company(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return True
        return False

    def do_create(self, fields):
        if self._no_company():
            return None
        try:
            record = expense_reports.create_report(self._store(), fields)
        except ExpenseReportError as error:
            self.refresh()
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["report_id"])
        self._show(f"Expense report {record['number']} saved as a draft. Nothing was posted.")
        return record

    def do_update(self, report_id, fields):
        if self._no_company():
            return None
        try:
            record = expense_reports.update_report(self._store(), report_id, fields)
        except ExpenseReportError as error:
            self.refresh()
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["report_id"])
        self._show(f"Expense report {record['number']} updated. Nothing was posted.")
        return record

    def _workflow(self, report_id, action, done_text):
        if self._no_company():
            return None
        if not report_id:
            self._show("Select an expense report in the table first.")
            return None
        try:
            record = action(self._store(), report_id)
        except ExpenseReportError as error:
            self.refresh()
            self._show(str(error))
            return None
        self.refresh()
        self.do_select(record["report_id"])
        self._show(done_text.format(number=record["number"]))
        return record

    def do_submit(self, report_id, on):
        return self._workflow(report_id, lambda store, rid: expense_reports.submit_report(store, rid, on),
                              "Expense report {number} submitted.")

    def do_approve(self, report_id, on):
        return self._workflow(report_id, lambda store, rid: expense_reports.approve_report(store, rid, on),
                              "Expense report {number} approved. No payment was posted.")

    def do_refuse(self, report_id, on):
        return self._workflow(report_id, lambda store, rid: expense_reports.refuse_report(store, rid, on),
                              "Expense report {number} refused.")

    def do_reimburse(self, report_id, on, ref=""):
        return self._workflow(report_id,
                              lambda store, rid: expense_reports.reimburse_report(store, rid, on, ref),
                              "Expense report {number} marked reimbursed. No payment was posted.")

    def do_reopen(self, report_id):
        return self._workflow(report_id, expense_reports.reopen_report,
                              "Expense report {number} reopened as a draft.")

    def do_post_reimbursement(self, report_id, on=None, ref="", payment_account_id=None):
        """Post an approved reimbursement to the ledger. Returns the posting summary or None."""
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was posted.")
            return None
        if not report_id:
            self._show("Select an expense report in the table first.")
            return None
        try:
            result = expense_reports.post_reimbursement(self._store(), report_id, service=ws.service,
                                                        on=on, ref=ref,
                                                        payment_account_id=payment_account_id)
        except ExpenseReportError as error:
            self.refresh()
            if self._find(report_id) is not None:
                self.do_select(report_id)
            self._show(str(error))
            return None
        self.refresh()
        record = self.do_select(report_id)
        number = record["number"] if record else report_id
        if result["posted"]:
            self._show(f"Posted reimbursement for {number} (journal {result['command_id']}).")
        else:
            self._show(f"Expense report {number} was already posted (journal {result['command_id']}).")
        return result

    def _accounts(self):
        ws = self.workspace
        if ws is None:
            return []
        try:
            return entry_service.accounts(ws)
        except Exception:
            return []

    def do_remove(self, report_id):
        if self._no_company():
            return False
        try:
            expense_reports.remove_report(self._store(), report_id)
        except ExpenseReportError as error:
            self.refresh()
            self._show(str(error))
            return False
        self.refresh()
        self._show("Expense report removed.")
        return True

    def do_export(self, path):
        if self._no_company():
            return False
        try:
            data = expense_reports.summary(self._store())
            text = report_footnotes.append_csv_footnotes(
                expense_reports.reports_csv(data["rows"]), report_footnotes.notes_for_store(self._store()))
            Path(path).write_text(text, encoding="utf-8")
        except (ExpenseReportError, OSError) as error:
            self._show(f"Not exported: {error}")
            return False
        self._show(f"Exported {data['count']} expense reports.")
        return True

    # --- dialog handlers ---------------------------------------------------
    def _on_new(self):
        dialog = ReportDialog(None, self, self._accounts())
        if dialog.exec() == QDialog.Accepted:
            self.do_create(dialog.values())

    def _on_edit(self):
        report_id = self._require_selection()
        if report_id is None:
            return
        record = self._find(report_id)
        if record is None:
            return
        if record["status"] != "draft":
            self._show("Only a draft expense report can be edited.")
            return
        dialog = ReportDialog(record, self, self._accounts())
        if dialog.exec() == QDialog.Accepted:
            self.do_update(report_id, dialog.values())

    def _on_post_reimbursement(self):
        report_id = self._require_selection()
        if report_id is None:
            return
        record = self._find(report_id)
        if record is None:
            return
        dialog = PostingDialog(self._accounts(), record, self)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_post_reimbursement(report_id, values["on"], values["ref"], values["payment_account_id"])

    def _on_submit(self):
        report_id = self._require_selection()
        if report_id is not None:
            self.do_submit(report_id, date.today().isoformat())

    def _on_approve(self):
        report_id = self._require_selection()
        if report_id is not None:
            self.do_approve(report_id, date.today().isoformat())

    def _on_refuse(self):
        report_id = self._require_selection()
        if report_id is not None:
            self.do_refuse(report_id, date.today().isoformat())

    def _on_reimburse(self):
        report_id = self._require_selection()
        if report_id is None:
            return
        ref, ok = QInputDialog.getText(self, "Mark reimbursed", "Reimbursement reference (optional):")
        if ok:
            self.do_reimburse(report_id, date.today().isoformat(), ref)

    def _on_reopen(self):
        report_id = self._require_selection()
        if report_id is not None:
            self.do_reopen(report_id)

    def _on_remove(self):
        report_id = self._require_selection()
        if report_id is not None:
            self.do_remove(report_id)

    def _on_export(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Export expense reports", "expense_reports.csv",
                                                    "CSV files (*.csv)")
        if path:
            self.do_export(path)

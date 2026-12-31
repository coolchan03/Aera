"""Write and print checks: numbered register, void, positive-pay export.

The page layout is a plain default for blank or pre-printed stock. Printer and bank alignment are not
claimed: print on plain paper first and move the print with the offsets."""
from datetime import date
from pathlib import Path

from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QPushButton, QVBoxLayout, QWidget)

from aera.ui import check_service, services
from aera.ui.check_service import amount_in_words, check_pdf  # noqa: F401 (re-exported)
from aera.ui.inventory_page import add_row, editable_table

class ChecksPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.payee, self.amount, self.memo = QLineEdit(), QLineEdit(), QLineEdit()
        self.day, self.account_name = QLineEdit(date.today().isoformat()), QLineEdit("Operating expenses")
        self.pay_from = QLineEdit()
        self.pay_from.setPlaceholderText("Bank account name; leave empty to post nothing")
        self.first_number, self.offset_x, self.offset_y = QLineEdit("1001"), QLineEdit("0"), QLineEdit("0")
        form = QFormLayout()
        for label, widget in (("Payee", self.payee), ("Amount", self.amount), ("Date", self.day),
                              ("Memo", self.memo), ("Expense account", self.account_name),
                              ("Pay from (posts the payment)", self.pay_from),
                              ("First check number", self.first_number), ("Move right (mm)", self.offset_x),
                              ("Move down (mm)", self.offset_y)):
            form.addRow(label, widget)
        buttons = QHBoxLayout()
        for text, action in (("Print check...", self.print_requested), ("Layout...", self.layout_requested),
                             ("Export positive pay...", self.export_requested)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, a=action: a())
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.table = editable_table(("Number", "Date", "Payee", "Amount", "Status"), "Check register")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        note = QLabel("Fill in Pay from to post the payment as the check is printed. Leave it empty if the payment "
                      "is already in the books, for example from Pay bills. "
                      "Alignment with your check stock is not guaranteed; test on plain paper.")
        note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Checks</h2>"))
        layout.addWidget(note)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        self.refresh()

    def layout_requested(self, values=None, sample_path=None):
        """Edit where each item prints; values and sample_path are given by tests instead of the dialogs."""
        workspace = self.window.workspace
        if workspace is None:
            return
        if values is None:
            from PySide6.QtWidgets import QDialog, QDialogButtonBox
            current = check_service.layout_values(check_service.check_layout(workspace))
            dialog = QDialog(self)
            dialog.setWindowTitle("Check layout")
            form = QFormLayout(dialog)
            edits = {}
            for key, label in check_service.LAYOUT_FIELDS:
                for axis, word in (("x", "across"), ("y", "down")):
                    edits[f"{key}_{axis}"] = QLineEdit(current[f"{key}_{axis}"])
                    form.addRow(f"{label}: {word} (mm)", edits[f"{key}_{axis}"])
            edits["font_size"] = QLineEdit(current["font_size"])
            form.addRow("Font size (8 to 14)", edits["font_size"])
            box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            sample = box.addButton("Print sample...", QDialogButtonBox.ActionRole)
            box.accepted.connect(dialog.accept)
            box.rejected.connect(dialog.reject)
            form.addRow(box)

            def print_sample():
                path, _ = QFileDialog.getSaveFileName(dialog, "Save sample", "check-sample.pdf", "PDF (*.pdf)")
                if path:
                    self.layout_requested({k: e.text() for k, e in edits.items()}, sample_path=path)
            sample.clicked.connect(lambda _c=False: print_sample())
            if dialog.exec() != QDialog.Accepted:
                return
            values = {k: e.text() for k, e in edits.items()}
        try:
            layout = check_service.clean_layout(values)
        except ValueError as error:
            self.notice.setText(str(error))
            return
        if sample_path:
            Path(sample_path).write_bytes(check_service.sample_pdf(layout))
            self.notice.setText("Sample page saved; nothing was recorded. Print it on plain paper and hold it "
                                "against your check stock.")
            return
        check_service.save_layout(workspace, layout)
        self.notice.setText("Check layout saved.")

    def refresh(self):
        self.table.setRowCount(0)
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        rows = check_service.rows(self.window.workspace)
        if rows:
            self.first_number.setEnabled(False)
        for row in rows:
            add_row(self.table, row)

    def print_check(self, path):
        if self.window.workspace is None:
            return False
        try:
            services.require(self.window.workspace, "post")
            book, pdf = check_service.write(
                self.window.workspace, payee=self.payee.text(), amount=self.amount.text(), day=self.day.text(),
                memo=self.memo.text(), account=self.account_name.text(), first_number=self.first_number.text(),
                offset_x=self.offset_x.text(), offset_y=self.offset_y.text())
            with open(path, "wb") as handle:
                handle.write(pdf)
        except (ValueError, PermissionError, OSError) as error:
            self.notice.setText(f"Not printed: {error or 'check the amount'}")
            return False
        try:
            check_service.record(self.window.workspace, book, self.pay_from.text())  # only after the file exists
        except (ValueError, PermissionError) as error:
            Path(path).unlink(missing_ok=True)  # a check that was not recorded must not be printed
            self.notice.setText(f"Not recorded, and no check file was kept: {error}")
            return False
        self.refresh()
        self.notice.setText(f"Check {book.vouchers[-1].number} saved to {path}.")
        return True

    def void_selected(self, reason):
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            self.notice.setText("Select a check first.")
            return
        try:
            services.require(self.window.workspace, "delete")
            check_service.void(self.window.workspace, self.table.item(selected[0].row(), 0).text(), reason)
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.refresh()

    def print_requested(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save check", "check.pdf", "PDF (*.pdf)")
        if path:
            self.print_check(path)

    def void_requested(self):
        reason, ok = QInputDialog.getText(self, "Void check", "Reason:")
        if ok:
            self.void_selected(reason)

    def export_requested(self):
        if self.window.workspace is None:
            return
        try:
            text = check_service.positive_pay(self.window.workspace)
        except ValueError as error:
            self.notice.setText(str(error))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Positive pay", "positive-pay.csv", "CSV (*.csv)")
        if path:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
            self.notice.setText(f"Saved {path}. Check your bank's required format before sending it.")

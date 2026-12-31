"""Banking review: saved feed lines with status, categorise, match to a saved entry, post, and reconcile.

Every write goes through aera.bank_review, which saves through the company file and posts through
CompanyService.post. Refusals are shown in the notice line and nothing is written.
"""
import os
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import bank_file_import, bank_review, import_table, list_status, loan_review, simplefin_store
from aera.bank_review import BankReviewError
from aera.loan_review import LoanReviewError
from aera.bank_file_import import BankFileError, FORMATS
from aera.imports import ColumnMapping
from aera.company_records import load_state
from aera.reconciliation import ReconciliationHistory
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.account_picker import AccountPicker

ACTOR = "aera-desktop-banking"
COLUMNS = ("Date", "Description", "Amount", "Status", "Category or entry", "Action")
WAITING = ("unmatched", "categorised")
FILE_FILTER = "Bank files (*.xlsx *.xlsm *.csv *.tsv *.txt *.ofx *.qfx *.qbo *.qif *.pdf)"


class ColumnMappingDialog(QDialog):
    """Choose which CSV columns hold the date, amount and payee. Shown only when no mapping is saved."""

    def __init__(self, header, guess, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Map CSV columns")
        layout = QFormLayout(self)
        self.combos = {}
        for field, label in (("date", "Date column (YYYY-MM-DD)"), ("amount", "Amount column"),
                             ("payee", "Payee or description column (optional)")):
            combo = QComboBox()
            if field == "payee":
                combo.addItem("(none)", None)
            for name in header:
                combo.addItem(name, name)
            index = combo.findData(guess.get(field))
            if index >= 0:
                combo.setCurrentIndex(index)
            self.combos[field] = combo
            layout.addRow(label, combo)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def mapping(self):
        fields = {field: combo.currentData() for field, combo in self.combos.items()}
        return ColumnMapping("bank-file", {field: name for field, name in fields.items() if name})


class EditLineDialog(QDialog):
    """Correct the date, description or amount of one imported bank line still to review."""

    def __init__(self, line, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit bank line")
        self.date = QLineEdit(line.date)
        self.date.setAccessibleName("Line date (YYYY-MM-DD)")
        self.description = QLineEdit(line.description)
        self.description.setAccessibleName("Line description")
        self.amount = QLineEdit(format(line.amount, "f"))
        self.amount.setAccessibleName("Line amount (minus for money out)")
        self.hint = QLabel("Use a minus sign for money out. Changes apply to this line only and nothing is posted. "
                           "Lines already matched or posted in the books cannot be edited.")
        self.hint.setWordWrap(True)
        form = QFormLayout()
        form.addRow("Date (YYYY-MM-DD)", self.date)
        form.addRow("Description", self.description)
        form.addRow("Amount", self.amount)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.hint)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def values(self):
        return {"date": self.date.text().strip(), "description": self.description.text().strip(),
                "amount": self.amount.text().strip()}


class BankFilePreviewDialog(QDialog):
    """Detected format and the first rows of the file, shown before anything is imported."""

    def __init__(self, preview, account_label, parent=None, *, advice=None, first_amount=None):
        super().__init__(parent)
        self.setWindowTitle("Import bank file")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Detected format: {preview.format} (confidence {preview.confidence:.2f}). "
                                f"Bank account: {account_label}. Rows in file: {preview.row_count}. "
                                f"Showing the first {len(preview.sample)}."))
        table = QTableWidget(len(preview.sample), len(preview.header))
        table.setHorizontalHeaderLabels(list(preview.header))
        table.verticalHeader().setVisible(False)
        for r, row in enumerate(preview.sample):
            for c, text in enumerate(row):
                table.setItem(r, c, QTableWidgetItem(text))
        table.resizeColumnsToContents()
        layout.addWidget(table)
        advice = advice or {"reversed": False, "remembered": None}
        if advice["reversed"] and not advice["remembered"]:
            warning = QLabel("Warning: this credit card file lists charges as positive amounts. Aera records a charge "
                             "as money out, so importing it unchanged would turn purchases into payments. "
                             "Reversing the signs is recommended and is ticked below.")
            warning.setObjectName("warning")
            warning.setWordWrap(True)
            layout.addWidget(warning)
        self.reverse = QCheckBox("Reverse all signs: positive becomes negative, and negative becomes positive")
        remembered = advice["remembered"]
        self.reverse.setChecked(advice["reversed"] if remembered is None else remembered)
        self.example = QLabel()
        layout.addWidget(self.reverse)
        layout.addWidget(self.example)
        self.first_amount = first_amount
        self.reverse.toggled.connect(self._show_example)
        self._show_example()
        buttons = QDialogButtonBox()
        buttons.addButton("Import", QDialogButtonBox.AcceptRole).clicked.connect(self.accept)
        buttons.addButton(QDialogButtonBox.Cancel).clicked.connect(self.reject)
        layout.addWidget(buttons)


    def _show_example(self, _on=False):
        if self.first_amount is None:
            return
        amount = -self.first_amount if self.reverse.isChecked() else self.first_amount
        self.example.setText(f"The first line will be imported as {amount:,.2f}: money "
                             f"{'in' if amount > 0 else 'out'}. This choice is remembered for the account.")


def _account_label(names, account_id):
    return names.get(account_id, account_id)


def _display_money(value):
    return str(Decimal(value).quantize(Decimal("0.01")))


class LoanPaymentDialog(QDialog):
    """Review one bank line against a loan: lender schedule beside the proposed split, approval and post."""

    def __init__(self, page, provider_id, parent=None):
        super().__init__(parent if parent is not None else page)
        self.page = page
        self.workspace = page.workspace
        self.provider_id = provider_id
        self._updating = True
        self._review = None
        self._result = None
        self.setWindowTitle("Loan payment from bank line")
        self.setMinimumWidth(980)
        self._loans = services.list_loans(self.workspace)
        book = page._book()
        if book is None:
            raise LoanReviewError("No bank feed has been synced into this company file. Nothing was posted.")
        try:
            self._line = book.line(provider_id)
        except ValueError as error:
            raise LoanReviewError(str(error)) from None
        self._bank_account_id = book.bank_account_id
        self._candidates = loan_review.suggest_loans(self.workspace, provider_id)
        self._accounts = entry_service.accounts(self.workspace)

        self.bank_label = QLabel(
            f"Bank line: {self._line.date}  {self._line.description}  {_display_money(self._line.amount)} "
            f"({'money out' if self._line.amount < 0 else 'money in'}).")
        self.bank_label.setWordWrap(True)
        self.suggestion_label = QLabel()
        self.suggestion_label.setWordWrap(True)
        if self._candidates:
            self.suggestion_label.setText("Suggested for this line: " + "; ".join(
                f"{item.loan_id} {item.name}: {item.reason}." for item in self._candidates))
        else:
            self.suggestion_label.setText("No loan looks like this line. Choose a loan and the payment to review.")

        self.loan_combo = QComboBox()
        self.loan_combo.setAccessibleName("Loan")
        ordered, seen = [], set()
        by_id = {loan.loan_id: loan for loan in self._loans}
        for candidate in self._candidates:
            loan = by_id.get(candidate.loan_id)
            if loan is not None and loan.loan_id not in seen:
                ordered.append(loan)
                seen.add(loan.loan_id)
        for loan in self._loans:
            if loan.loan_id not in seen:
                ordered.append(loan)
                seen.add(loan.loan_id)
        suggested_ids = {candidate.loan_id for candidate in self._candidates}
        for loan in ordered:
            label = f"{loan.loan_id}: {loan.name}" + ("  (suggested)" if loan.loan_id in suggested_ids else "")
            self.loan_combo.addItem(label, loan.loan_id)

        self.period_combo = QComboBox()
        self.period_combo.setAccessibleName("Loan payment")
        self.mode_combo = QComboBox()
        self.mode_combo.setAccessibleName("Split mode")
        for mode in ("suggested", "manual", "automatic"):
            self.mode_combo.addItem(loan_review.MODE_LABELS[mode], mode)

        self.schedule_table = self._make_table(
            ("Period", "Due", "Rate", "Payment", "Interest", "Principal", "Closing balance", "Status"),
            "Lender schedule")
        self.split_table = self._make_table(("Part", "Lender schedule", "This split", "Difference"),
                                            "Proposed split")

        self.interest_edit = QLineEdit()
        self.principal_edit = QLineEdit()
        self.fees_edit = QLineEdit("0")
        self.escrow_edit = QLineEdit("0")
        for edit, name in ((self.interest_edit, "Interest amount"), (self.principal_edit, "Principal amount"),
                           (self.fees_edit, "Fees amount"), (self.escrow_edit, "Escrow amount")):
            edit.setAccessibleName(name)

        self.loan_account = QComboBox()
        self.interest_account = QComboBox()
        self.fee_account = QComboBox()
        self.escrow_account = QComboBox()
        for combo, name in ((self.loan_account, "Loan account"), (self.interest_account, "Interest account"),
                            (self.fee_account, "Fee account"), (self.escrow_account, "Escrow account")):
            combo.setAccessibleName(name)

        def fill(combo, kinds, prefer=(), skip=()):
            for identity, name, kind in self._accounts:
                if kind in kinds and identity not in skip:
                    combo.addItem(name, identity)
            for wanted in prefer:
                index = combo.findText(wanted)
                if index >= 0:
                    combo.setCurrentIndex(index)
                    break

        fill(self.loan_account, ("LIABILITY",), ("Loans payable",))
        fill(self.interest_account, ("EXPENSE",))
        fill(self.fee_account, ("EXPENSE",))
        if self.fee_account.count() and self.interest_account.count():
            self.fee_account.setCurrentIndex(self.interest_account.currentIndex())
        skip = (self._bank_account_id,) if self._bank_account_id else ()
        fill(self.escrow_account, ("ASSET",), ("Equipment",), skip=skip)
        if self.escrow_account.count() == 0 and skip:
            fill(self.escrow_account, ("ASSET",), ("Equipment",))

        form = QFormLayout()
        form.addRow("Loan", self.loan_combo)
        form.addRow("Payment", self.period_combo)
        form.addRow("Split mode", self.mode_combo)
        left = QVBoxLayout()
        left.addWidget(QLabel("Lender schedule"))
        left.addWidget(self.schedule_table)
        right = QVBoxLayout()
        right.addWidget(QLabel("Lender schedule beside this split"))
        right.addWidget(self.split_table)
        fields = QFormLayout()
        fields.addRow("Interest (expense)", self.interest_edit)
        fields.addRow("Principal (loan)", self.principal_edit)
        fields.addRow("Fees (expense)", self.fees_edit)
        fields.addRow("Escrow (asset)", self.escrow_edit)
        accounts = QFormLayout()
        accounts.addRow("Loan account", self.loan_account)
        accounts.addRow("Interest account", self.interest_account)
        accounts.addRow("Fee account", self.fee_account)
        accounts.addRow("Escrow account", self.escrow_account)
        right.addLayout(fields)
        right.addLayout(accounts)
        columns = QHBoxLayout()
        columns.addLayout(left, 3)
        columns.addLayout(right, 2)

        self.approved_by = QLineEdit()
        self.approved_by.setAccessibleName("Approved by")
        self.source = QLineEdit()
        self.source.setAccessibleName("Source or reason")
        approval = QFormLayout()
        approval.addRow("Approved by", self.approved_by)
        approval.addRow("Source or reason", self.source)
        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.approve_button = QPushButton("Approve and post")
        self.rule_button = QPushButton("Save automatic rule")
        close_button = QPushButton("Close")
        self.approve_button.clicked.connect(self._approve_and_post)
        self.rule_button.clicked.connect(self._save_rule)
        close_button.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(self.rule_button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        buttons.addWidget(self.approve_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.bank_label)
        layout.addWidget(self.suggestion_label)
        layout.addLayout(form)
        layout.addLayout(columns)
        layout.addLayout(approval)
        layout.addWidget(self.warning_label)
        layout.addWidget(self.notice)
        layout.addLayout(buttons)

        self._fill_periods()
        self._set_fields_for_loan()
        self._updating = False
        self.loan_combo.currentIndexChanged.connect(self._on_loan_changed)
        self.period_combo.currentIndexChanged.connect(lambda _i: self._refresh_review())
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        for edit in (self.fees_edit, self.escrow_edit, self.interest_edit, self.principal_edit):
            edit.textChanged.connect(lambda _text: self._refresh_review())
        for edit in (self.approved_by, self.source):
            edit.textChanged.connect(lambda _text: self._refresh_review())
        for combo in (self.loan_account, self.interest_account, self.fee_account, self.escrow_account):
            combo.currentIndexChanged.connect(lambda _index: self._refresh_review())
        self._refresh_review()

    @staticmethod
    def _make_table(headers, name):
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(list(headers))
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setAccessibleName(name)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    @property
    def review(self):
        return self._review

    def _loan(self):
        loan_id = self.loan_combo.currentData()
        return next((loan for loan in self._loans if loan.loan_id == loan_id), None)

    def _candidate_for(self, loan_id):
        return next((item for item in self._candidates if item.loan_id == loan_id), None)

    def _account_types(self):
        return {identity: kind for identity, _name, kind in self._accounts}

    def _fill_periods(self, preferred=None):
        loan = self._loan()
        self.period_combo.blockSignals(True)
        self.period_combo.clear()
        if loan is None:
            self.period_combo.blockSignals(False)
            return
        rows = loan_review.schedule_rows(self.workspace, loan.loan_id)
        candidate = self._candidate_for(loan.loan_id)
        target = preferred if preferred is not None else (candidate.period if candidate is not None else None)
        if target is None:
            unpaid = [row["number"] for row in rows if not row["posted"]]
            target = unpaid[0] if unpaid else (rows[0]["number"] if rows else None)
        for row in rows:
            label = (f"Payment {row['number']} - due {row['due'] or 'not set'} - total "
                     f"{_display_money(row['payment'])} (interest {_display_money(row['interest'])}, principal "
                     f"{_display_money(row['principal'])})" + (" - in the books" if row["posted"] else ""))
            self.period_combo.addItem(label, row["number"])
        index = self.period_combo.findData(target)
        self.period_combo.setCurrentIndex(index if index >= 0 else 0)
        self.period_combo.blockSignals(False)

    def _set_fields_for_loan(self):
        loan = self._loan()
        if loan is None:
            return
        rule = loan_review.active_rule(self.workspace, loan.loan_id)
        values = loan_review.rule_values(rule) if rule is not None else None
        fees, escrow = (str(values[1]), str(values[2])) if values is not None else ("0", "0")
        self.fees_edit.setText(fees)
        self.escrow_edit.setText(escrow)
        period = self.period_combo.currentData()
        mode = "suggested"
        if rule is not None and values is not None:
            try:
                automatic = loan_review.review_payment(self.workspace, self.provider_id, loan.loan_id, period=period,
                                                       mode="automatic", fees=fees, escrow=escrow)
                if automatic.can_post:
                    mode = "automatic"
            except (LoanReviewError, ValueError):
                pass
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(mode)))
        self.mode_combo.blockSignals(False)

    def _on_loan_changed(self, _index=0):
        if self._updating:
            return
        self._updating = True
        try:
            self._fill_periods()
            self._set_fields_for_loan()
        finally:
            self._updating = False
        self._refresh_review()

    def _on_mode_changed(self, _index=0):
        if self._updating:
            return
        if self.mode_combo.currentData() == "automatic":
            loan = self._loan()
            if loan is not None:
                rule = loan_review.active_rule(self.workspace, loan.loan_id)
                values = loan_review.rule_values(rule) if rule is not None else None
                if values is not None:
                    self._updating = True
                    try:
                        self.fees_edit.setText(str(values[1]))
                        self.escrow_edit.setText(str(values[2]))
                    finally:
                        self._updating = False
        self._refresh_review()

    def _account_problem_for(self, review):
        fee_account = self.fee_account.currentData() if self.fee_account.currentIndex() >= 0 else None
        escrow_account = self.escrow_account.currentData() if self.escrow_account.currentIndex() >= 0 else None
        return loan_review.account_problem(self._account_types(), review, self.loan_account.currentData(),
                                           self.interest_account.currentData(), fee_account, escrow_account,
                                           self._bank_account_id)

    def _can_save_rule(self):
        if self.mode_combo.currentData() != "automatic" or self._updating:
            return False
        if not (self.approved_by.text().strip() and self.source.text().strip()):
            return False
        loan = self._loan()
        if loan is None:
            return False
        try:
            fees = loan_review.parse_money(self.fees_edit.text(), "Fees")
            escrow = loan_review.parse_money(self.escrow_edit.text(), "Escrow")
        except LoanReviewError:
            return False
        if fees < 0 or escrow < 0:
            return False
        rows = loan_review.schedule_rows(self.workspace, loan.loan_id)
        entry = next((row for row in rows if row["number"] == self.period_combo.currentData()), None)
        return entry is not None and not entry["posted"] and self._line.status in WAITING

    def _fill_schedule(self, loan, review, period):
        self.schedule_table.setRowCount(0)
        for entry in review.schedule:
            row = self.schedule_table.rowCount()
            self.schedule_table.insertRow(row)
            values = (str(entry["number"]), entry["due"] or "not set", loan_review.rate_text(entry["rate"]),
                      _display_money(entry["payment"]), _display_money(entry["interest"]),
                      _display_money(entry["principal"]), _display_money(entry["balance"]),
                      "in the books" if entry["posted"] else "open")
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column in (3, 4, 5, 6):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.schedule_table.setItem(row, column, item)
        index = next((i for i, entry in enumerate(review.schedule) if entry["number"] == period), None)
        if index is not None:
            self.schedule_table.selectRow(index)
        self.schedule_table.resizeColumnsToContents()

    def _fill_split_table(self, review):
        self.split_table.setRowCount(0)
        entry = next((item for item in review.schedule if item["number"] == review.period), None)
        rows = []
        if entry is not None:
            rows = [("Interest", entry["interest"], review.interest),
                    ("Principal", entry["principal"], review.principal),
                    ("Fees", review.fees, review.fees), ("Escrow", review.escrow, review.escrow),
                    ("Total payment", review.expected_total, review.total)]
        for label, scheduled, actual in rows:
            row = self.split_table.rowCount()
            self.split_table.insertRow(row)
            values = (label, _display_money(scheduled), _display_money(actual),
                      _display_money(Decimal(actual) - Decimal(scheduled)))
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.split_table.setItem(row, column, item)
        self.split_table.resizeColumnsToContents()

    def _refresh_review(self):
        if self._updating:
            return
        loan = self._loan()
        if loan is None:
            self._review = None
            self.warning_label.setText("Choose a loan first.")
            self._sync_actions()
            return
        self._updating = True
        try:
            period = self.period_combo.currentData()
            mode = self.mode_combo.currentData()
            manual_mode = mode == "manual"
            self.interest_edit.setReadOnly(not manual_mode)
            self.principal_edit.setReadOnly(not manual_mode)
            fees_text, escrow_text = self.fees_edit.text(), self.escrow_edit.text()
            try:
                preview = loan_review.review_payment(self.workspace, self.provider_id, loan.loan_id, period=period,
                                                     mode="suggested", fees=fees_text, escrow=escrow_text)
            except (LoanReviewError, ValueError) as error:
                self._review = None
                self.split_table.setRowCount(0)
                self.warning_label.setText(f"Cannot post: {error}")
                self._updating = False
                self._sync_actions()
                return
            if manual_mode:
                manual = {"interest": self.interest_edit.text(), "principal": self.principal_edit.text(),
                          "fees": fees_text, "escrow": escrow_text}
                review = loan_review.review_payment(self.workspace, self.provider_id, loan.loan_id, period=period,
                                                    mode="manual", manual=manual)
                displayed = review
            elif mode == "automatic":
                review = loan_review.review_payment(self.workspace, self.provider_id, loan.loan_id, period=period,
                                                    mode="automatic", fees=fees_text, escrow=escrow_text)
                displayed = review if (review.rule is not None and loan_review.rule_values(review.rule) is not None) \
                    else preview
            else:
                review = preview
                displayed = preview
            if not manual_mode:
                self.interest_edit.setText(_display_money(displayed.interest))
                self.principal_edit.setText(_display_money(displayed.principal))
            self._review = review
            self._fill_schedule(loan, review, period)
            self._fill_split_table(review)
        finally:
            self._updating = False
        lines = review.issue_lines()
        problem = self._account_problem_for(review)
        if problem:
            lines.append("Cannot post: " + problem)
        if not (self.approved_by.text().strip() and self.source.text().strip()):
            lines.append("Approval needed: enter who approved this split and the source or reason.")
        self.warning_label.setText("\n".join(lines) if lines else
                                   "Ready to approve. Check the split, then click Approve and post.")
        self._sync_actions()

    def _sync_actions(self):
        review = self._review
        approval_ready = bool(self.approved_by.text().strip() and self.source.text().strip())
        problem = self._account_problem_for(review) if review is not None else ""
        can_post = review is not None and review.can_post and approval_ready and not problem
        self.approve_button.setEnabled(can_post)
        self.rule_button.setEnabled(self._can_save_rule())
        if can_post:
            self.approve_button.setToolTip("Post this approved split, match the bank line and record the approval.")
        else:
            self.approve_button.setToolTip(problem or (review.blockers[0] if review is not None and review.blockers
                                         else "Enter who approved this split and the source or reason."))

    def values(self):
        mode = self.mode_combo.currentData()
        manual = ({"interest": self.interest_edit.text(), "principal": self.principal_edit.text(),
                   "fees": self.fees_edit.text(), "escrow": self.escrow_edit.text()} if mode == "manual" else None)
        return {"loan_id": self.loan_combo.currentData(), "period": self.period_combo.currentData(), "mode": mode,
                "fees": self.fees_edit.text(), "escrow": self.escrow_edit.text(), "manual": manual,
                "loan_account": self.loan_account.currentData(),
                "interest_account": self.interest_account.currentData(),
                "fee_account": self.fee_account.currentData() if self.fee_account.currentIndex() >= 0 else None,
                "escrow_account": self.escrow_account.currentData() if self.escrow_account.currentIndex() >= 0 else None,
                "approved_by": self.approved_by.text(), "source": self.source.text()}

    def _save_rule(self):
        if self._updating:
            return
        loan = self._loan()
        if loan is None:
            return
        self._refresh_review()
        try:
            rule = loan_review.approve_rule(self.workspace, loan.loan_id, period=self.period_combo.currentData(),
                                            fees=self.fees_edit.text(), escrow=self.escrow_edit.text(),
                                            approved_by=self.approved_by.text(), source=self.source.text(),
                                            actor=ACTOR)
        except (LoanReviewError, ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.notice.setText(f"Automatic rule saved: payment {rule['amount']} with fees {rule['fees']} and escrow "
                            f"{rule['escrow']}. Review it, then approve and post.")
        self._refresh_review()

    def _approve_and_post(self):
        if self._updating:
            return
        self._refresh_review()
        if self._review is None or not self._review.can_post:
            return
        result = self.page.do_post_loan_review(self.provider_id, self.values())
        if result is None:
            self.notice.setText(self.page.notice.text())
            self._refresh_review()
            return
        self._result = result
        self.notice.setText(self.page.notice.text())
        self.accept()


class BankingPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setObjectName("warning")
        self.warning.hide()
        self.header = QLabel()
        self.header.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}
        self.sync_adapter = None  # None means the live SimpleFIN adapter; tests inject a local fixture adapter
        self.credential_store = None  # tests inject a machine-local store; None uses the real store
        self.link_adapter = None  # None means the live SimpleFIN adapter for a setup-token claim
        self.show_lines = QComboBox()
        for label, statuses in (("To review", WAITING), ("In the books", ("matched", "posted")),
                                ("Excluded", ("excluded",)), ("All lines", None)):
            self.show_lines.addItem(label, statuses)
        self.show_lines.setAccessibleName("Which bank lines to show")
        self.show_lines.currentIndexChanged.connect(lambda _i: self.refresh())
        self.add_all = QPushButton("Add all with a category")
        self.add_all.clicked.connect(self._on_add_all)
        self.flip = QPushButton("Reverse signs...")
        self.flip.clicked.connect(self._on_reverse)
        top = QHBoxLayout()
        top.addWidget(self.show_lines)
        top.addWidget(self.add_all)
        self.exclude = QPushButton("Exclude selected")
        self.exclude.clicked.connect(lambda: self.do_exclude(True))
        self.restore = QPushButton("Restore selected")
        self.restore.clicked.connect(lambda: self.do_exclude(False))
        self.set_category = QPushButton("Set category for selected...")
        self.set_category.clicked.connect(self._on_bulk_category)
        for button in (self.set_category, self.exclude, self.restore):
            top.addWidget(button)
        top.addStretch(1)
        top.addWidget(self.flip)
        row = QHBoxLayout()
        for label, handler in (("Link SimpleFIN...", self._on_link_simplefin), ("Sync SimpleFIN...", self._on_sync),
                               ("Import bank file...", self._on_import_file),
                               ("Edit line...", self._on_edit_line),
                               ("Categorise...", self._on_categorise),
                               ("Match to entry...", self._on_match), ("Unmatch", self._on_unmatch), ("Post line", self._on_post),
                               ("Deposit net of fee...", self._on_net_of_fee),
                               ("Reconcile...", self._on_reconcile), ("Undo reconciliation...", self._on_undo_reconcile),
                               ("Loan payment...", self._on_loan_payment),
                               ("Statement page...", self._on_statement_page), ("Imports...", self._on_imports),
                               ("Void a check...", self._on_void_check)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.warning)
        layout.addWidget(self.header)
        layout.addLayout(top)
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        self.last_edit_dialog = None
        self.refresh()

    # --- state -------------------------------------------------------------
    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _credential_store(self):
        """The SimpleFIN credential store for this company file (or a test-injected store)."""
        return self.credential_store or simplefin_store.for_company(self.workspace.path)

    def _book(self):
        return bank_review.read_book(self._store())

    def _names(self):
        return {acct_id: name for acct_id, name, _type in entry_service.accounts(self.workspace)}

    def _update_warning(self, book):
        """Top-of-screen warning: changes to posted transactions since the last reconciliation."""
        watch = None
        if book is not None and book.bank_account_id is not None:
            watch = bank_review.reconciliation_watch(self._store(), as_of=date.today().isoformat())
        if watch is None:
            self.warning.hide()
            return
        flag = "[DEMO] " if self.workspace.demo else ""
        if watch.problem:
            text = f"{flag}Warning: {watch.problem} Reconciliation is refused until the history can be checked."
        elif watch.reconciled_changes:
            text = (f"{flag}Warning: {len(watch.reconciled_changes)} change(s) to reconciled transactions since the "
                    f"last reconciliation. The next reconciliation will show them and the adjusted beginning balance.")
        else:
            self.warning.hide()
            return
        self.warning.setText(text)
        self.warning.show()

    def refresh(self):
        self.table.setRowCount(0)
        ws = self.workspace
        if ws is None:
            self.warning.hide()
            self.header.setText("No company is open.")
            self.buttons["Edit line..."].setEnabled(False)
            return
        book = self._book()
        self._update_warning(book)
        if book is None:
            self.header.setText("Bank feed: not available. No feed has been synced into this company file.")
            self.buttons["Edit line..."].setEnabled(False)
            return
        self.buttons["Edit line..."].setEnabled(any(line.status in WAITING for line in book.lines))
        names = self._names()
        bank = _account_label(names, book.bank_account_id) if book.bank_account_id else "not chosen"
        flag = "[DEMO] " if ws.demo else ""
        self.header.setText(f"{flag}Bank account: {bank}. Lines: {len(book.lines)}. "
                            f"Unmatched: {book.unmatched_count()}.")
        wanted = self.show_lines.currentData()
        waiting = [line for line in book.lines if line.status in WAITING]
        self.show_lines.setItemText(0, f"To review ({len(waiting)})")
        self.add_all.setEnabled(any(line.status == "categorised" for line in waiting))
        self.flip.setEnabled(bool(waiting))
        entries = [(p, Decimal(v)) for p in entry_service.saved_postings(ws) for a, v in p["splits"]
                   if a == book.bank_account_id] if waiting else []
        used = {line.command_id for line in book.lines if line.command_id}
        for line in book.lines:
            if wanted is not None and line.status not in wanted:
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            if line.status == "categorised":
                detail = _account_label(names, line.category_account_id)
            elif line.status in ("matched", "posted"):
                detail = f"entry {line.command_id}"
            else:
                detail = ""
            values = (line.date, line.description, format(line.amount, "f"), line.status, detail)
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, line.provider_id)
                if column == 2:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if line.status in WAITING:
                        try:
                            suggestions = loan_review.suggest_loans(ws, line.provider_id)
                        except ValueError:
                            suggestions = ()
                        if suggestions:
                            top = suggestions[0]
                            item.setToolTip(f"Looks like a loan payment: {top.loan_id} {top.name} - {top.reason}. "
                                            f"Select the row and click Loan payment...")
                self.table.setItem(row, column, item)
            if line.status in WAITING:
                self._add_controls(row, line, [p for p, v in entries if v == line.amount
                                               and p["posted_on"] == line.date and p["command_id"] not in used])
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(1, max(self.table.columnWidth(1), 260))
        self.table.setColumnWidth(4, max(self.table.columnWidth(4), 280))

    def _add_controls(self, row, line, matches):
        """Choose a category on the line itself, then add it to the books or match what is already there."""
        picker = AccountPicker(self.window)
        picker.fill(line.category_account_id, exclude=(self._book().bank_account_id,))
        picker.setAccessibleName(f"Category for {line.description}")
        self.table.setCellWidget(row, 4, picker)
        if matches:
            button = QPushButton("Match")
            button.setToolTip(f"Already in the books: {matches[0]['description']}")
            button.clicked.connect(lambda: self.do_match(line.provider_id, matches[0]["command_id"]))
        else:
            button = QPushButton("Add")
            button.setEnabled(picker.account_id() is not None)
            button.clicked.connect(lambda: self.do_add(line.provider_id, picker.account_id()))
        button.setAccessibleName(f"{button.text()} {line.description}")
        picker.activated.connect(lambda _i: self._chosen(line.provider_id, picker, button))
        self.table.setCellWidget(row, 5, button)
        self.table.setRowHeight(row, 44)

    def _chosen(self, provider_id, picker, button):
        account_id = picker.account_id()
        if account_id is None:
            return
        try:
            services.bank_categorise(self.workspace, provider_id, account_id)  # kept if the screen is closed
        except (BankReviewError, ValueError) as error:
            self._show(str(error))
            return
        button.setEnabled(True)
        self.add_all.setEnabled(True)

    def do_add(self, provider_id, account_id):
        """Categorise and post one line in a single step."""
        if account_id is None:
            self._show("Choose a category first.")
            return
        try:
            services.bank_categorise(self.workspace, provider_id, account_id)
        except (BankReviewError, ValueError) as error:
            self._show(str(error))
            return
        self.do_post(provider_id)

    def _on_add_all(self):
        lines = [line for line in self._book().lines if line.status == "categorised"]
        if QMessageBox.question(self, "Add to the books", f"Add {len(lines)} categorised transaction(s) to the books?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
            self.do_add_all()

    def do_add_all(self):
        added = 0
        for line in [line for line in self._book().lines if line.status == "categorised"]:
            try:
                bank_review.post_line(self._store(), self.workspace.service, line.provider_id, actor=ACTOR)
            except BankReviewError as error:
                self.refresh()
                self._show(f"Added {added}. Stopped at {line.date} {line.description}: {error}")
                return
            added += 1
        self.refresh()
        self._show(f"Added {added} transaction(s) to the books.")

    def _on_reverse(self):
        if QMessageBox.question(
                self, "Reverse signs", "Reverse every line still to review? Money in becomes money out and the other "
                "way round. Lines already in the books are not changed. Later imports into this account are reversed "
                "the same way.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.do_reverse()

    def do_reverse(self):
        try:
            count = services.reverse_bank_signs(self.workspace)
        except BankReviewError as error:
            self._show(str(error))
            return
        self.refresh()
        self._show(f"Reversed the sign of {count} line(s).")

    def selected_provider_id(self):
        row = self.table.currentRow()
        if row < 0:
            raise BankReviewError("Select a line first. Nothing was changed.")
        return self.table.item(row, 0).data(Qt.UserRole)

    def _show(self, text):
        self.notice.setText(text)

    def selected_ids(self, statuses):
        """Provider IDs of the selected rows whose line is in one of these statuses."""
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        wanted = {line.provider_id for line in self._book().lines if line.status in statuses} if rows else set()
        return [i for i in (self.table.item(r, 0).data(Qt.UserRole) for r in rows) if i in wanted]

    def do_exclude(self, excluded):
        ids = self.selected_ids(WAITING if excluded else ("excluded",))
        if not ids:
            self._show("Select the transactions first (hold Ctrl or Shift for several)." if excluded else
                       "Open the Excluded list and select the transactions to restore.")
            return
        try:
            bank_review.set_excluded(self._store(), ids, excluded)
        except BankReviewError as error:
            self._show(str(error))
            return
        self.refresh()
        self._show(f"{'Excluded' if excluded else 'Restored'} {len(ids)} transaction(s).")

    def _on_bulk_category(self):
        ids = self.selected_ids(WAITING) if self.workspace else []
        if not ids:
            self._show("Select the transactions first (hold Ctrl or Shift for several).")
            return
        choices = entry_service.accounts(self.workspace)
        labels = [f"{name} ({acct_id})" for acct_id, name, _t in choices]
        picked, ok = QInputDialog.getItem(self, "Set category", f"Category for {len(ids)} transaction(s):",
                                          labels, 0, False)
        if ok:
            self.do_bulk_category(ids, choices[labels.index(picked)][0])

    def do_bulk_category(self, ids, account_id):
        try:
            for provider_id in ids:
                services.bank_categorise(self.workspace, provider_id, account_id)
        except (BankReviewError, ValueError) as error:
            self.refresh()
            self._show(str(error))
            return
        self.refresh()
        self._show(f"Category set on {len(ids)} transaction(s). Use Add all with a category to enter them.")

    # --- actions (dialogs only choose values; the do_* methods do the work) ----
    def _on_sync(self):
        """Use the environment URL or this company's saved credential, or ask for a one-sync URL, then sync.
        A typed access URL is held only in this call and is never saved to the company file."""
        try:
            if self.workspace is None:
                raise BankReviewError("No company is open. Nothing was synced.")
            access_url = None
            if bank_review.access_url_from_environment(os.environ) is None:
                status = self._credential_store().status()
                if status.get("error"):
                    raise BankReviewError(status["error"] + " Nothing was synced.")
                if not status.get("connected"):
                    access_url, ok = QInputDialog.getText(self, "Sync SimpleFIN",
                                                          "SimpleFIN access URL (used for this sync only, not saved):",
                                                          QLineEdit.Password)
                    if not ok:
                        return
            bank_account_id = self._choose_bank_account()
            since = (date.today() - timedelta(days=90)).isoformat()
            self.do_sync(access_url, bank_account_id, since)
        except (BankReviewError, ValueError, OSError) as error:
            self._show(str(error))

    def _on_link_simplefin(self):
        """Claim a one-time setup token and save the access URL on this computer (not in the company file)."""
        try:
            if self.workspace is None:
                raise BankReviewError("No company is open. Nothing was linked.")
            token, ok = QInputDialog.getText(
                self, "Link SimpleFIN",
                "SimpleFIN setup token (one-time; kept only on this computer, not in the company file):",
                QLineEdit.Password)
            if not ok:
                return
            self.do_link_simplefin(token)
        except (ValueError, OSError) as error:
            self._show(str(error))

    def do_link_simplefin(self, setup_token):
        """Claim a setup token with the configured adapter and store. Returns public status (never the secret)."""
        try:
            status = services.simplefin_connect(self.workspace, setup_token=setup_token, adapter=self.link_adapter,
                                                credential_store=self._credential_store())
        except (ValueError, OSError) as error:
            self._show(f"Not linked: {error}")
            return None
        self.refresh()
        host = status.get("host") if isinstance(status, dict) else None
        self._show(f"SimpleFIN linked to {host or 'the provider'}. The access URL is kept on this computer, "
                   "not in the company file.")
        return status

    def _choose_bank_account(self):
        book = self._book()
        if book is not None and book.bank_account_id:
            return book.bank_account_id
        choices = [(a, n) for a, n, t in entry_service.accounts(self.workspace) if t in ("BANK", "CASH", "CREDIT", "ASSET")]
        if not choices:
            raise BankReviewError("No bank, cash or credit account exists to receive these lines. Nothing was synced.")
        labels = [f"{name} ({acct_id})" for acct_id, name in choices]
        picked, ok = QInputDialog.getItem(self, "Sync SimpleFIN", "Bank account for this feed:", labels, 0, False)
        if not ok:
            raise BankReviewError("No bank account chosen. Nothing was synced.")
        return choices[labels.index(picked)][0]

    # --- file import (OFX/QFX, QIF, CSV) -------------------------------------
    def _on_import_file(self):
        try:
            if self.workspace is None:
                raise BankFileError("No company is open. Nothing was imported.")
            path, _ = QFileDialog.getOpenFileName(self, "Import bank file", "", FILE_FILTER)
            if not path:
                return
            try:
                data = Path(path).read_bytes()
            except OSError as error:
                raise BankFileError(f"Could not read the file: {error}. Nothing was imported.") from None
            self.import_bytes(data, Path(path).name)
        except (BankFileError, BankReviewError) as error:
            self._show(str(error))

    def import_bytes(self, data, filename, *, fmt=None, bank_account_id=None):
        """Format, account and mapping choices, then the preview. Nothing is written until the user confirms."""
        try:
            if fmt is None and filename.lower().endswith((".xlsx", ".xlsm", ".tsv", ".csv")):
                data, filename, fmt, proceed = self._from_table(data, filename)
                if not proceed:
                    raise BankFileError("Import cancelled. Nothing was imported.")
            fmt = fmt or bank_file_import.resolve_format(data, filename)
            if fmt is None:
                picked, ok = QInputDialog.getItem(self, "Import bank file",
                                                  "The format could not be detected. Choose the format:",
                                                  list(FORMATS), 0, False)
                if not ok:
                    raise BankFileError("Import cancelled. Nothing was imported.")
                fmt = picked
            account = bank_account_id or self._choose_bank_account()
            mapping = None
            if fmt == "pdf":
                year, ok = QInputDialog.getInt(self, "PDF statement", "Year of the statement (for dates without one):",
                                               date.today().year, 1990, 2100)
                if not ok:
                    raise BankFileError("Import cancelled. Nothing was imported.")
                mapping = {"year": str(year)}
                balances, ok = QInputDialog.getText(
                    self, "PDF statement", "Opening and closing balance, such as 1000.00 1225.00 "
                    "(leave blank to skip the check):")
                if not ok:
                    raise BankFileError("Import cancelled. Nothing was imported.")
                if balances.split():
                    mapping.update(zip(("opening", "closing"), [*balances.split(), ""][:2]))
            if fmt == "csv":
                mapping = bank_file_import.saved_mapping(self._store(), account)
                if mapping is not None and not set(mapping.fields.values()) <= set(bank_file_import.csv_header(data)):
                    mapping = None  # this file is laid out differently from the last one
                if mapping is None and tuple(bank_file_import.csv_header(data)) == ("date", "amount", "payee"):
                    from aera.imports import ColumnMapping
                    mapping = ColumnMapping("bank-file", {"date": "date", "amount": "amount", "payee": "payee"})
                if mapping is None:
                    header = bank_file_import.csv_header(data)
                    dialog = ColumnMappingDialog(header, bank_file_import.guess_mapping(header), self)
                    if dialog.exec() != QDialog.Accepted:
                        raise BankFileError("Import cancelled. Nothing was imported.")
                    mapping = dialog.mapping()
            lines = bank_file_import.parse_file(data, fmt, mapping)  # refuses bad rows before the preview
            advice = services.import_sign_advice(self.workspace, data, filename, account, fmt=fmt, mapping=mapping)
            preview = bank_file_import.inspect_file(data, filename, fmt, mapping)
            label = _account_label(self._names(), account)
            preview_dialog = BankFilePreviewDialog(preview, label, self, advice=advice,
                                                   first_amount=lines[0].amount if lines else None)
            if preview_dialog.exec() != QDialog.Accepted:
                raise BankFileError("Import cancelled. Nothing was imported.")
        except BankFileError as error:
            self._show(str(error))
            return
        except BankReviewError as error:
            self._show(str(error))
            return
        self.do_import_file(data, fmt, account, mapping, reverse=preview_dialog.reverse.isChecked())

    def _from_table(self, data, filename):
        """A sheet in any layout becomes a plain CSV after the person picks its header and columns. A CSV that
        already imports with the usual mapping keeps the usual path."""
        if filename.lower().endswith(".csv"):
            try:
                header = bank_file_import.csv_header(data)
                if all(bank_file_import.guess_mapping(header).values()):
                    return data, filename, None, True
            except BankFileError:
                pass
        from aera.ui.table_import import TableImportDialog
        try:
            dialog = TableImportDialog(data, filename, self)
        except import_table.TableError as error:
            raise BankFileError(f"{error} Nothing was imported.") from None
        if dialog.exec() != QDialog.Accepted:
            return data, filename, None, False
        return dialog.csv_bytes(), filename.rsplit(".", 1)[0] + ".csv", "csv", True

    def do_import_file(self, data, fmt, bank_account_id, mapping=None, reverse=None):
        store = self._store()
        try:
            if reverse is not None:
                list_status.remember_reversed_import(store, bank_account_id, reverse)
            counts = bank_file_import.import_bank_file(store, data=data, fmt=fmt, bank_account_id=bank_account_id,
                                                       granted_by=ACTOR, mapping=mapping)
            if fmt == "csv":
                bank_file_import.save_mapping(store, bank_account_id, mapping)
        except (BankFileError, BankReviewError) as error:
            self._show(str(error))
            self.refresh()
            return None
        self.refresh()
        self._show(f"File import complete. Fetched {counts['fetched']}, added {counts['added']}, "
                   f"already known {counts['duplicates']}, changed (needs review) {counts['changed_needs_review']}, "
                   f"unmatched now {counts['unmatched']}.")

    def do_sync(self, access_url, bank_account_id, since):
        try:
            counts = bank_review.sync_simplefin(self._store(), access_url=access_url,
                                                bank_account_id=bank_account_id, since=since,
                                                granted_by=ACTOR, adapter=self.sync_adapter,
                                                credential_store=self._credential_store())
        except BankReviewError as error:
            self._show(str(error))
            self.refresh()
            return
        self.refresh()
        self._show(f"SimpleFIN sync complete. Fetched {counts['fetched']}, added {counts['added']}, "
                   f"already known {counts['duplicates']}, changed (needs review) {counts['changed_needs_review']}, "
                   f"unmatched now {counts['unmatched']}.")

    def _on_statement_page(self):
        try:
            provider_id = self.selected_provider_id()
        except BankReviewError as error:
            self._show(str(error))
            return
        try:
            self.open_statement_page(provider_id)
        except (BankReviewError, ValueError, OSError) as error:
            self._show(str(error))

    def open_statement_page(self, provider_id, *, execute=True):
        """Open the kept PDF statement page behind a bank line in the review-only viewer. Never posts."""
        if self.workspace is None:
            raise BankReviewError("No company is open. Nothing was opened.")
        source = services.bank_line_source(self.workspace, provider_id)
        if not source:
            self._show("This line has no kept PDF statement page. Only lines imported from a PDF statement have one.")
            return None
        book = self._book()
        found = next((line for line in (book.lines if book else ()) if line.provider_id == provider_id), None)
        record, data = services.read_attachment(self.workspace, source["attachment_id"])
        line = None if found is None else {"date": found.date, "description": found.description,
                                          "amount": format(found.amount, "f")}
        from aera.ui.statement_viewer import StatementViewerDialog
        dialog = StatementViewerDialog(self, data=data, file_name=record["file_name"], page=source.get("page", 1),
                                       provider_id=provider_id, line=line)
        self.last_statement_dialog = dialog
        self._show(f"Opened {record['file_name']}, page {source.get('page', 1)}. This window does not post.")
        if execute:
            dialog.exec()
        return dialog

    def _on_edit_line(self):
        """Open the edit dialog for the selected line. Only lines still to review can be edited."""
        try:
            if self.workspace is None:
                raise BankReviewError("No company is open. Nothing was changed.")
            services.require(self.workspace, "records")
            provider_id = self.selected_provider_id()
            book = self._book()
            if book is None:
                raise BankReviewError("No bank feed has been synced into this company file. Nothing was changed.")
            line = book.line(provider_id)
            if line.status not in WAITING:
                raise BankReviewError(f"That line is already {line.status} and cannot be edited. "
                                      "Nothing was changed.")
        except (BankReviewError, ValueError, PermissionError) as error:
            self._show(str(error))
            return
        dialog = EditLineDialog(line, self)
        self.last_edit_dialog = dialog
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_edit_line(provider_id, date=values["date"], description=values["description"],
                              amount=values["amount"])

    def do_edit_line(self, provider_id, *, date=None, description=None, amount=None):
        """Save corrected values for one line still to review. Nothing is posted."""
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was changed.")
            return None
        try:
            services.require(ws, "records")
            line = bank_review.edit_line(self._store(), provider_id, date=date, amount=amount,
                                         description=description)
        except (BankReviewError, ValueError, PermissionError) as error:
            self._show(str(error))
            self.refresh()
            return None
        self.refresh()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == provider_id:
                self.table.selectRow(row)
                break
        self._show(f"Line changed to {line['date']}  {line['amount']}  {line['description']}. Nothing was posted.")
        return line

    def _on_void_check(self):
        """Voiding belongs to reconciling: pick an issued check that will never clear."""
        from aera.ui import check_service
        ws = self.workspace
        issued = [r for r in (check_service.rows(ws) if ws else []) if str(r[4]).lower() == "issued"]
        if not issued:
            self._show("There are no outstanding checks to void.")
            return
        labels = [f"{r[0]}  {r[1]}  {r[2]}  {r[3]}" for r in issued]
        picked, ok = QInputDialog.getItem(self, "Void a check", "Check:", labels, 0, False)
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, "Void a check", "Reason:")
        if ok:
            self.do_void_check(issued[labels.index(picked)][0], reason)

    def do_void_check(self, number, reason):
        from aera.ui import check_service
        try:
            services.require(self.workspace, "delete")
            check_service.void(self.workspace, number, reason)
        except (ValueError, PermissionError) as error:
            self._show(str(error))
            return
        self._show(f"Check {number} voided.")

    def _on_categorise(self):
        try:
            provider_id = self.selected_provider_id()
            choices = entry_service.accounts(self.workspace)
            if not choices:
                raise BankReviewError("No accounts to choose from: this company has no account list yet. "
                                      "Nothing was changed.")
            labels = [f"{name} ({acct_id})" for acct_id, name, _t in choices]
            picked, ok = QInputDialog.getItem(self, "Categorise", "Offset account:", labels, 0, False)
            if not ok:
                return
            account_id = choices[labels.index(picked)][0]
            self.do_categorise(provider_id, account_id)
        except BankReviewError as error:
            self._show(str(error))

    def do_categorise(self, provider_id, account_id):
        self._attempt(self._categorise, provider_id, account_id, done="Line categorised. Nothing has been posted yet.")

    def _categorise(self, provider_id, account_id):
        known = {acct_id for acct_id, _n, _t in entry_service.accounts(self.workspace)}
        bank_review.categorise(self._store(), provider_id, account_id, known)

    def _on_match(self):
        try:
            provider_id = self.selected_provider_id()
            candidates = self.match_candidates()
            if not candidates:
                raise BankReviewError("No saved entry touches this bank account on the line's date with the same "
                                      "amount. Nothing was matched.")
            labels = [f"{p['posted_on']}  {p['description']}  {v}" for p, v in candidates]
            picked, ok = QInputDialog.getItem(self, "Match to entry", "Existing register entry:", labels, 0,
                                              False)
            if not ok:
                return
            self.do_match(provider_id, candidates[labels.index(picked)][0]["command_id"])
        except BankReviewError as error:
            self._show(str(error))

    def match_candidates(self):
        """Saved postings that touch the feed's bank account (any date or amount: the match check decides)."""
        book = self._book()
        if book is None or book.bank_account_id is None:
            return []
        line = book.line(self.selected_provider_id())
        out = []
        for entry in entry_service.saved_postings(self.workspace):
            for account, value in entry["splits"]:
                if account == book.bank_account_id and entry["posted_on"] == line.date:
                    out.append((entry, value))
        return out

    def do_match(self, provider_id, command_id):
        self._attempt(bank_review.match, self._store(), provider_id, command_id,
                      done="Line matched to the existing entry. No new posting was made.")

    def _on_unmatch(self):
        try:
            provider_id = self.selected_provider_id()
        except BankReviewError as error:
            self._show(str(error))
            return
        self._attempt(bank_review.unmatch, self._store(), provider_id,
                      done="Line unmatched. The entry stays in the books.")

    def _on_post(self):
        try:
            self.do_post(self.selected_provider_id())
        except BankReviewError as error:
            self._show(str(error))

    def _on_net_of_fee(self):
        try:
            provider_id = self.selected_provider_id()
            gross, ok = QInputDialog.getText(self, "Deposit net of fee", "Gross receipts in this deposit:")
            if not ok:
                return
            choices = entry_service.accounts(self.workspace)
            labels = [f"{name} ({acct_id})" for acct_id, name, _t in choices]
            picked = []
            for question in ("Credit (undeposited funds):", "Merchant fee expense:"):
                label, ok = QInputDialog.getItem(self, "Deposit net of fee", question, labels, 0, False)
                if not ok:
                    return
                picked.append(choices[labels.index(label)][0])
        except BankReviewError as error:
            self._show(str(error))
            return
        self.do_net_of_fee(provider_id, gross, *picked)

    def do_net_of_fee(self, provider_id, gross, clearing_account, fee_account):
        self._attempt(lambda: bank_review.post_net_of_fee(
            self._store(), self.workspace.service, provider_id, gross=gross, clearing_account=clearing_account,
            fee_account=fee_account, actor=ACTOR), done="Posted the deposit with its fee and matched the line.")

    def do_post(self, provider_id):
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was posted.")
            return
        self._attempt(self._post, provider_id)

    def _post(self, provider_id):
        receipt = bank_review.post_line(self._store(), self.workspace.service, provider_id, actor=ACTOR)
        self._show(f"Posted. Receipt generation {receipt.generation}.")

    def _on_reconcile(self):
        try:
            book = self._book()
            if book is None:
                raise BankReviewError("No bank feed has been synced into this company file. Nothing was saved.")
            saved = load_state(self._store()).get("reconciliation") or ReconciliationHistory()
            latest = saved.latest(book.bank_account_id) if book.bank_account_id else None
            begin, ok = QInputDialog.getText(self, "Reconcile", "Beginning balance:",
                                             text=str(latest.ending_balance) if latest else "")
            if not ok:
                return
            ending, ok = QInputDialog.getText(self, "Reconcile", "Statement ending balance:")
            if not ok:
                return
            statement_date, ok = QInputDialog.getText(self, "Reconcile", "Statement date (YYYY-MM-DD):")
            if not ok:
                return
            statement_date, begin, ending = statement_date.strip(), begin.strip(), ending.strip()
            if bank_review.earlier_reconciliation(self._store(), statement_date, begin, ending) is not None:
                # Already saved with the same cleared lines: report the earlier result, do not confirm again.
                self.do_reconcile(statement_date, begin, ending, confirmed=None)
                return
            preview = bank_review.reconciliation_preview(self._store(), statement_date=statement_date,
                                                         beginning=begin, ending=ending)
            if not preview.balanced:
                self._show("\n".join(bank_review.review_text(preview)))
                return
            if not self.confirm_reconciliation(preview):
                self._show("Reconciliation not saved: the changes were not confirmed. Nothing was saved.")
                return
            self.do_reconcile(statement_date, begin, ending, confirmed=preview)
        except BankReviewError as error:
            self._show(str(error))

    def _on_undo_reconcile(self):
        if not self.confirm_undo():
            return
        try:
            day = services.bank_undo_reconciliation(self.workspace, actor=ACTOR)
        except (BankReviewError, PermissionError) as error:
            self._show(str(error))
            return
        self.refresh()
        self._show(f"Reconciliation of {day} undone. Its transactions wait for a statement again.")

    def confirm_undo(self):
        return QMessageBox.question(self, "Undo reconciliation", "Undo the most recent reconciliation of this "
                                    "account? You can reconcile the statement again afterwards.") == QMessageBox.Yes

    def confirm_reconciliation(self, preview):
        """Show the changes, the adjusted beginning balance and the tie-out. True only on explicit confirmation."""
        flag = "[DEMO] " if self.workspace is not None and self.workspace.demo else ""
        box = QMessageBox(self)
        box.setWindowTitle("Confirm reconciliation")
        box.setIcon(QMessageBox.Warning if preview.balance.reconciled_changes else QMessageBox.Question)
        box.setText(flag + "Confirm this reconciliation?")
        box.setInformativeText("\n".join(bank_review.review_text(preview)))
        box.setStandardButtons(QMessageBox.Save | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        return box.exec() == QMessageBox.Save

    def do_reconcile(self, statement_date, beginning, ending, *, confirmed=None):
        """A real company writes GnuCash's reconcile flags natively. The demo company keeps the controlled
        engine path, labelled [DEMO]. Nothing is saved without a confirmed preview of the same figures."""
        if self.workspace is None or self.workspace.demo:
            self._attempt(lambda: bank_review.reconcile_account(self._store(), statement_date, beginning, ending,
                                                                confirmed=confirmed),
                          done="[DEMO] Reconciliation recorded in the demo company file (controlled engine). "
                               "No GnuCash flags were written for demo data.")
            return
        try:
            result = bank_review.reconcile_native(self._store(), self.workspace.service,
                                                  statement_date=statement_date, beginning=beginning,
                                                  ending=ending, actor=ACTOR, confirmed=confirmed)
        except BankReviewError as error:
            self._show(str(error))
            self.refresh()
            return
        self.refresh()
        self._show(f"Reconciled natively in GnuCash: {result['cleared']} cleared line(s) marked reconciled on "
                   f"{result['statement_date']}; difference {result['difference']}. "
                   f"Company generation {result['generation']}.")

    # --- imported files and loan payments ---------------------------------
    def import_log_lines(self):
        """One line per imported file: when, who agreed, how many lines, its SHA-256 and any reversal."""
        out = []
        for record in services.list_bank_imports(self.workspace):
            reversal = record.get("reversal")
            out.append(f"{record['imported_at']}  {record['format'].upper()}, {len(record['provider_ids'])} lines, "
                       f"by {record['granted_by']}, SHA-256 {record['sha256'][:12]}..."
                       + (f"  Reversed on {reversal['reversed_on']}: {reversal['reason']}" if reversal else ""))
        return out

    def _on_imports(self):
        records = services.list_bank_imports(self.workspace)
        if not records:
            self._show("No bank files have been imported.")
            return
        lines = self.import_log_lines()
        chosen, ok = QInputDialog.getItem(self, "Imported files", "Reverse every entry posted from:", lines, 0, False)
        if not ok:
            return
        record = records[lines.index(chosen)]
        on, ok = QInputDialog.getText(self, "Reverse an import", "Date of the reversing entries (YYYY-MM-DD):")
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, "Reverse an import", "Reason:")
        if ok:
            self.do_reverse_import(record["import_id"], on.strip(), reason.strip())

    def do_reverse_import(self, import_id, reversal_date, reason):
        try:
            result = services.reverse_bank_import(self.workspace, import_id, reversal_date=reversal_date,
                                                  reason=reason, actor=services.POST_ACTOR)
        except (BankReviewError, ValueError, PermissionError) as error:
            self._show(str(error))
            return
        self.refresh()
        left = result["matched_lines_left"]
        self._show(f"Reversed {len(result['command_ids'])} entr{'y' if len(result['command_ids']) == 1 else 'ies'}."
                   + (f" {len(left)} matched line(s) were left alone." if left else ""))

    def _on_loan_payment(self):
        try:
            if self.workspace is None:
                raise BankReviewError("No company is open. Nothing was posted.")
            provider_id = self.selected_provider_id()
            book = self._book()
            if book is None:
                raise BankReviewError("No bank feed has been synced into this company file. Nothing was posted.")
            line = book.line(provider_id)
            if line.amount >= 0:
                raise BankReviewError("A loan payment is money leaving the account; this line is money in.")
            if line.status not in WAITING:
                raise BankReviewError(f"That line is already {line.status}. Nothing was posted.")
            if not services.list_loans(self.workspace):
                raise BankReviewError("No loans are saved. Add one under Assets and loans.")
        except (BankReviewError, LoanReviewError, ValueError) as error:
            self._show(str(error))
            return
        try:
            dialog = LoanPaymentDialog(self, provider_id, self)
        except (LoanReviewError, ValueError) as error:
            self._show(str(error))
            return
        dialog.exec()

    def do_post_loan_review(self, provider_id, values):
        """Post the split the review dialog showed. A retry returns already_posted and writes nothing."""
        try:
            result = loan_review.post_payment(
                self.workspace, provider_id, values["loan_id"], period=values.get("period"),
                mode=values.get("mode", "suggested"), fees=values.get("fees", "0"),
                escrow=values.get("escrow", "0"), manual=values.get("manual"),
                loan_account=values.get("loan_account"), interest_account=values.get("interest_account"),
                fee_account=values.get("fee_account"), escrow_account=values.get("escrow_account"),
                approved_by=values.get("approved_by", ""), source=values.get("source", ""), actor=ACTOR)
        except (LoanReviewError, BankReviewError, ValueError, PermissionError) as error:
            self._show(str(error))
            return None
        self.refresh()
        if result["status"] == "already_posted":
            self._show(f"Payment {result['number']} is already in the books. No new posting was made.")
        else:
            message = (f"Payment {result['number']} is in the books: interest {result['interest']}, principal "
                       f"{result['principal']}, fees {result['fees']}, escrow {result['escrow']}. The line is "
                       f"matched to it.")
            if result.get("tie_out", {}).get("matches_approved_split"):
                message += " Bank and loan sides tie out."
            self._show(message)
        return result

    def do_loan_payment(self, provider_id, loan_id, loan_account, interest_account):
        try:
            result = services.bank_split_loan_payment(self.workspace, provider_id, loan_id, loan_account=loan_account,
                                                      interest_account=interest_account)
        except (BankReviewError, ValueError, PermissionError) as error:
            self._show(str(error))
            return
        self.refresh()
        if result["status"] == "posted":
            self._show(f"Payment {result['number']} is in the books: interest {result['interest']}, principal "
                       f"{result['principal']}. The line is matched to it.")
        else:
            suggestion = result.get("suggestion")
            self._show(result["reason"] + (f" Suggested split: interest {suggestion['interest']}, principal "
                                           f"{suggestion['principal']}." if suggestion else "")
                       + " Approve an automatic split under the loan's payments to post it from here.")

    def _attempt(self, action, *args, done=None):
        """Run one write. A refusal is shown and nothing is claimed; success refreshes the table."""
        try:
            action(*args)
        except BankReviewError as error:
            self._show(str(error))
            self.refresh()
            return
        self.refresh()
        if done:
            self._show(done)

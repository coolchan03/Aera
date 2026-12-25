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

from aera import import_table
from aera import bank_file_import, bank_review, list_status
from aera.bank_review import BankReviewError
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
FILE_FILTER = "Bank files (*.xlsx *.xlsm *.csv *.tsv *.txt *.ofx *.qfx *.qif *.pdf)"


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
        for label, handler in (("Sync SimpleFIN...", self._on_sync), ("Import bank file...", self._on_import_file),
                               ("Categorise...", self._on_categorise),
                               ("Match to entry...", self._on_match), ("Post line", self._on_post),
                               ("Reconcile...", self._on_reconcile), ("Loan payment...", self._on_loan_payment),
                               ("Imports...", self._on_imports),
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
        self.refresh()

    # --- state -------------------------------------------------------------
    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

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
            return
        book = self._book()
        self._update_warning(book)
        if book is None:
            self.header.setText("Bank feed: not available. No feed has been synced into this company file.")
            return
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
        """Ask for the SimpleFIN access URL (or read the environment variable), then sync. The URL is held
        only in this call and is never saved to the company file."""
        try:
            if self.workspace is None:
                raise BankReviewError("No company is open. Nothing was synced.")
            access_url = bank_review.access_url_from_environment(os.environ)
            if access_url is None:
                access_url, ok = QInputDialog.getText(self, "Sync SimpleFIN",
                                                      "SimpleFIN access URL (used for this sync only, not saved):",
                                                      QLineEdit.Password)
                if not ok:
                    return
            bank_account_id = self._choose_bank_account()
            since = (date.today() - timedelta(days=90)).isoformat()
            self.do_sync(access_url, bank_account_id, since)
        except BankReviewError as error:
            self._show(str(error))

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
                                                granted_by=ACTOR, adapter=self.sync_adapter)
        except BankReviewError as error:
            self._show(str(error))
            self.refresh()
            return
        self.refresh()
        self._show(f"SimpleFIN sync complete. Fetched {counts['fetched']}, added {counts['added']}, "
                   f"already known {counts['duplicates']}, changed (needs review) {counts['changed_needs_review']}, "
                   f"unmatched now {counts['unmatched']}.")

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

    def _on_post(self):
        try:
            self.do_post(self.selected_provider_id())
        except BankReviewError as error:
            self._show(str(error))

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
            provider_id = self.selected_provider_id()
        except BankReviewError as error:
            self._show(str(error))
            return
        loans = services.list_loans(self.workspace)
        if not loans:
            self._show("No loans are saved. Add one under Assets and loans.")
            return
        labels = [f"{l.loan_id}: {l.name}" for l in loans]
        chosen, ok = QInputDialog.getItem(self, "Loan payment", "Loan:", labels, 0, False)
        if not ok:
            return
        accounts = entry_service.accounts(self.workspace)
        liabilities = [(i, n) for i, n, k in accounts if k == "LIABILITY"]
        expenses = [(i, n) for i, n, k in accounts if k == "EXPENSE"]
        loan_name, ok = QInputDialog.getItem(self, "Loan payment", "Loan account:", [n for _i, n in liabilities], 0,
                                             False)
        if not ok:
            return
        interest_name, ok = QInputDialog.getItem(self, "Loan payment", "Interest account:",
                                                 [n for _i, n in expenses], 0, False)
        if ok:
            self.do_loan_payment(provider_id, loans[labels.index(chosen)].loan_id,
                                 dict((n, i) for i, n in liabilities)[loan_name],
                                 dict((n, i) for i, n in expenses)[interest_name])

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

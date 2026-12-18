"""Banking review: saved feed lines with status, categorise, match to a saved entry, post, and reconcile.

Every write goes through aera.bank_review, which saves through the company file and posts through
CompanyService.post. Refusals are shown in the notice line and nothing is written.
"""
import os
from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import bank_file_import, bank_review
from aera.bank_review import BankReviewError
from aera.bank_file_import import BankFileError, FORMATS
from aera.imports import ColumnMapping
from aera.company_records import load_state
from aera.reconciliation import ReconciliationHistory
from aera.storage import CompanyStore
from aera.ui import entry_service

ACTOR = "aera-desktop-banking"
COLUMNS = ("Date", "Description", "Amount", "Status", "Offset or entry")
FILE_FILTER = "Bank files (*.ofx *.qfx *.qif *.csv)"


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

    def __init__(self, preview, account_label, parent=None):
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
        buttons = QDialogButtonBox()
        buttons.addButton("Import", QDialogButtonBox.AcceptRole).clicked.connect(self.accept)
        buttons.addButton(QDialogButtonBox.Cancel).clicked.connect(self.reject)
        layout.addWidget(buttons)


def _account_label(names, account_id):
    return names.get(account_id, account_id)


class BankingPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet("font-weight: bold; color: #8a1c1c;")
        self.warning.hide()
        self.header = QLabel()
        self.header.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}
        self.sync_adapter = None  # None means the live SimpleFIN adapter; tests inject a local fixture adapter
        row = QHBoxLayout()
        for label, handler in (("Sync SimpleFIN...", self._on_sync), ("Import bank file...", self._on_import_file),
                               ("Categorise...", self._on_categorise),
                               ("Match to entry...", self._on_match), ("Post line", self._on_post),
                               ("Reconcile...", self._on_reconcile)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.warning)
        layout.addWidget(self.header)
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
        for line in book.lines:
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
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()

    def selected_provider_id(self):
        row = self.table.currentRow()
        if row < 0:
            raise BankReviewError("Select a line first. Nothing was changed.")
        return self.table.item(row, 0).data(Qt.UserRole)

    def _show(self, text):
        self.notice.setText(text)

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
            if fmt == "csv":
                mapping = bank_file_import.saved_mapping(self._store(), account)
                if mapping is None:
                    header = bank_file_import.csv_header(data)
                    dialog = ColumnMappingDialog(header, bank_file_import.guess_mapping(header), self)
                    if dialog.exec() != QDialog.Accepted:
                        raise BankFileError("Import cancelled. Nothing was imported.")
                    mapping = dialog.mapping()
            bank_file_import.parse_file(data, fmt, mapping)  # refuses bad rows before the preview
            preview = bank_file_import.inspect_file(data, filename, fmt)
            label = _account_label(self._names(), account)
            preview_dialog = BankFilePreviewDialog(preview, label, self)
            if preview_dialog.exec() != QDialog.Accepted:
                raise BankFileError("Import cancelled. Nothing was imported.")
        except BankFileError as error:
            self._show(str(error))
            return
        except BankReviewError as error:
            self._show(str(error))
            return
        self.do_import_file(data, fmt, account, mapping)

    def do_import_file(self, data, fmt, bank_account_id, mapping=None):
        store = self._store()
        try:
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

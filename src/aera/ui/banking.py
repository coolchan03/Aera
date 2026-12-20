"""Banking review: saved feed lines with status, categorise, match to a saved entry, post, and reconcile.

Every write goes through aera.bank_review, which saves through the company file and posts through
CompanyService.post. Refusals are shown in the notice line and nothing is written.
"""
import os
from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import bank_file_import, bank_review, bank_rules, secret_store
from aera.bank_review import BankReviewError
from aera.bank_file_import import BankFileError, FORMATS
from aera.imports import ColumnMapping
from aera.company_records import load_state
from aera.reconciliation import ReconciliationHistory
from aera.storage import CompanyStore
from aera.ui import entry_service

ACTOR = "aera-desktop-banking"
COLUMNS = ("Date", "Description", "Amount", "Status", "Offset or entry")
FILE_FILTER = "Bank files (*.ofx *.qfx *.qif *.csv *.xlsx *.xlsm *.pdf)"


class ColumnMappingDialog(QDialog):
    """Choose which columns hold the date, amount and payee. Shown only when no matching mapping is saved."""

    def __init__(self, header, guess, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Map statement columns")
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


RULE_COLUMNS = ("Conditions", "Category", "Direction", "Account scope", "Auto-post")
RULE_NOTE = ("Rules are checked top to bottom; the first match wins. Each rule has 1 to 5 conditions on the "
             "description (the only text saved per line) or on the exact amount, joined by All (AND) or Any "
             "(OR). Rules only change unmatched lines. Auto-post is off unless you tick it.")
RULE_FILTER = "CSV files (*.csv)"


class RuleDialog(QDialog):
    """New or edited rule: direction, account scope, All/Any conditions and the category (plus auto-post)."""

    def __init__(self, accounts, rule=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit rule" if rule is not None else "New rule")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.direction = QComboBox()
        for value in bank_rules.DIRECTIONS:
            self.direction.addItem(bank_rules.DIRECTION_LABELS[value], value)
        self.scope = QComboBox()
        self.scope.addItem("All bank accounts", None)
        for acct_id, name, acct_type in accounts:
            if acct_type in ("BANK", "CASH", "CREDIT", "ASSET"):
                self.scope.addItem(f"{name} ({acct_id})", acct_id)
        self.match = QComboBox()
        for value in bank_rules.MATCHES:
            self.match.addItem(bank_rules.MATCH_LABELS[value], value)
        form.addRow("Direction", self.direction)
        form.addRow("Account scope", self.scope)
        form.addRow("Conditions match", self.match)
        layout.addLayout(form)
        self.conditions = QTableWidget(0, 3)
        self.conditions.setHorizontalHeaderLabels(["Field", "Operator", "Value"])
        self.conditions.horizontalHeader().setStretchLastSection(True)
        self.conditions.verticalHeader().setVisible(False)
        layout.addWidget(self.conditions)
        row = QHBoxLayout()
        self.add_condition_button = QPushButton("Add condition")
        self.remove_condition_button = QPushButton("Remove condition")
        self.add_condition_button.clicked.connect(lambda: self.add_condition())
        self.remove_condition_button.clicked.connect(self._remove_condition)
        row.addWidget(self.add_condition_button)
        row.addWidget(self.remove_condition_button)
        row.addStretch(1)
        layout.addLayout(row)
        form2 = QFormLayout()
        self.category = QComboBox()
        for acct_id, name, _type in accounts:
            self.category.addItem(f"{name} ({acct_id})", acct_id)
        self.auto_post = QCheckBox("Post automatically (categorise and post matching lines)")
        form2.addRow("Category account", self.category)
        form2.addRow("", self.auto_post)
        layout.addLayout(form2)
        if rule is not None:
            self.direction.setCurrentIndex(max(self.direction.findData(rule.direction), 0))
            self.scope.setCurrentIndex(max(self.scope.findData(rule.scope_account_id), 0))
            self.match.setCurrentIndex(max(self.match.findData(rule.match), 0))
            for condition in rule.conditions:
                self.add_condition(condition.field, condition.operator, condition.value)
            self.category.setCurrentIndex(max(self.category.findData(rule.category_account_id), 0))
            self.auto_post.setChecked(rule.auto_post)
        else:
            self.add_condition()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def add_condition(self, field="description", operator="contains", value=""):
        """Append one condition row (field combo, operator combo, value text)."""
        row = self.conditions.rowCount()
        self.conditions.insertRow(row)
        field_box = QComboBox()
        for name in bank_rules.FIELDS:
            field_box.addItem(bank_rules.FIELD_LABELS[name], name)
        field_box.setCurrentIndex(max(field_box.findData(field), 0))
        op_box = QComboBox()
        for name in bank_rules.OPERATORS:
            op_box.addItem(bank_rules.OPERATOR_LABELS[name], name)
        op_box.setCurrentIndex(max(op_box.findData(operator), 0))
        self.conditions.setCellWidget(row, 0, field_box)
        self.conditions.setCellWidget(row, 1, op_box)
        self.conditions.setCellWidget(row, 2, QLineEdit(value))

    def _remove_condition(self):
        row = self.conditions.currentRow()
        if row >= 0:
            self.conditions.removeRow(row)

    def values(self):
        conditions = []
        for row in range(self.conditions.rowCount()):
            field_box = self.conditions.cellWidget(row, 0)
            op_box = self.conditions.cellWidget(row, 1)
            value_edit = self.conditions.cellWidget(row, 2)
            value = value_edit.text().strip() if value_edit is not None else ""
            if not value:
                continue  # an empty row is not a condition
            conditions.append((field_box.currentData(), op_box.currentData(), value))
        return {"conditions": conditions, "category_account_id": self.category.currentData(),
                "direction": self.direction.currentData(), "scope_account_id": self.scope.currentData(),
                "match": self.match.currentData(), "auto_post": self.auto_post.isChecked()}


class RulesDialog(QDialog):
    """Saved rules in priority order with add, edit, remove, move and CSV export/import."""

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self.setWindowTitle("Categorisation rules")
        layout = QVBoxLayout(self)
        note = QLabel(RULE_NOTE)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, len(RULE_COLUMNS))
        self.table.setHorizontalHeaderLabels(list(RULE_COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        layout.addWidget(self.table)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        row = QHBoxLayout()
        for label, handler in (("Add rule...", self._on_add), ("Edit rule...", self._on_edit),
                               ("Remove rule", self._on_remove), ("Move up", lambda: self._move(-1)),
                               ("Move down", lambda: self._move(1)), ("Export rules...", self._on_export),
                               ("Import rules...", self._on_import)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self):
        self.table.setRowCount(0)
        names = self.page._names()
        try:
            rules = self.page.list_rules()
        except bank_rules.BankRuleError as error:
            self.notice.setText(str(error))
            return
        for rule in rules:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (rule.describe(), _account_label(names, rule.category_account_id),
                      bank_rules.DIRECTION_LABELS[rule.direction],
                      "All bank accounts" if rule.scope_account_id is None else _account_label(names, rule.scope_account_id),
                      "yes" if rule.auto_post else "no")
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, rule.rule_id)
                self.table.setItem(row, column, item)
        if not rules:
            self.notice.setText("No rules saved. Add a rule to categorise unmatched lines.")

    def selected_rule(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        rule_id = self.table.item(row, 0).data(Qt.UserRole)
        return next((r for r in self.page.list_rules() if r.rule_id == rule_id), None)

    def _accounts(self):
        accounts = entry_service.accounts(self.page.workspace)
        if not accounts:
            self.notice.setText("No accounts to choose from: this company has no account list yet. "
                                "Nothing was saved.")
        return accounts

    def _on_add(self):
        accounts = self._accounts()
        if not accounts:
            return
        dialog = RuleDialog(accounts, None, self)
        if dialog.exec() != QDialog.Accepted:
            return
        rule = self.page.do_save_rule(**dialog.values())
        self.refresh()
        self.notice.setText("Rule saved. Use Apply rules to categorise unmatched lines." if rule
                            else self.page.notice.text())

    def _on_edit(self):
        rule = self.selected_rule()
        if rule is None:
            self.notice.setText("Select a rule first. Nothing was changed.")
            return
        accounts = self._accounts()
        if not accounts:
            return
        dialog = RuleDialog(accounts, rule, self)
        if dialog.exec() != QDialog.Accepted:
            return
        saved = self.page.do_save_rule(rule_id=rule.rule_id, **dialog.values())
        self.refresh()
        self.notice.setText("Rule updated. Use Apply rules to categorise unmatched lines." if saved
                            else self.page.notice.text())

    def _on_remove(self):
        rule = self.selected_rule()
        if rule is None:
            self.notice.setText("Select a rule first. Nothing was removed.")
            return
        removed = self.page.do_remove_rule(rule.rule_id)
        self.refresh()
        self.notice.setText("Rule removed. Lines it categorised keep their category." if removed
                            else self.page.notice.text())

    def _move(self, offset):
        rule = self.selected_rule()
        if rule is None:
            self.notice.setText("Select a rule first. Nothing was moved.")
            return
        if self.page.do_move_rule(rule.rule_id, offset) is None:
            self.notice.setText(self.page.notice.text())
            return
        self.refresh()
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.UserRole) == rule.rule_id:
                self.table.selectRow(row)
                break
        self.notice.setText("Rule moved. The first matching rule still wins.")

    def _on_export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export rules", "aera-rules.csv", RULE_FILTER)
        if path:
            self.page.do_export_rules(path)
            self.notice.setText(self.page.notice.text())

    def _on_import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import rules", "", RULE_FILTER)
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            self.notice.setText(f"Rules not imported: could not read the file: {error}.")
            return
        self.page.do_import_rules(text)
        self.refresh()
        self.notice.setText(self.page.notice.text())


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
        for label, handler in (("Sync SimpleFIN...", self._on_sync), ("Forget saved SimpleFIN token", self._on_forget_token),
                               ("Import bank file...", self._on_import_file),
                               ("Paste from clipboard...", self._on_paste_clipboard),
                               ("Categorise...", self._on_categorise),
                               ("Rules...", self._on_rules), ("Apply rules", self._on_apply_rules),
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
        """Use the environment variable, else a saved protected token (Windows DPAPI), else ask for the
        access URL. A new URL is offered for protected saving only after a successful sync. The URL is
        never written to the company file."""
        try:
            if self.workspace is None:
                raise BankReviewError("No company is open. Nothing was synced.")
            entered = False
            access_url = bank_review.access_url_from_environment(os.environ)
            if access_url is None:
                try:
                    access_url = secret_store.load_secret(self.window.config_folder)
                except secret_store.SecretStoreError as error:
                    raise BankReviewError(f"Saved SimpleFIN token is not usable: {error} Nothing was synced.") from None
            if access_url is None:
                access_url, ok = QInputDialog.getText(self, "Sync SimpleFIN",
                                                      "SimpleFIN access URL (not saved to the company file):",
                                                      QLineEdit.Password)
                if not ok:
                    return
                entered = True
            bank_account_id = self._choose_bank_account()
            since = (date.today() - timedelta(days=90)).isoformat()
            if self.do_sync(access_url, bank_account_id, since) and entered and secret_store.supported():
                answer = QMessageBox.question(
                    self, "Remember SimpleFIN access URL",
                    "Save this access URL on this computer, protected by Windows for your user account? "
                    "It is stored outside the company file.")
                if answer == QMessageBox.Yes:
                    try:
                        secret_store.save_secret(self.window.config_folder, secret_store.SECRET_NAME, access_url)
                        self._show(self.notice.text() + " Access URL saved on this computer (protected).")
                    except secret_store.SecretStoreError as error:
                        self._show(self.notice.text() + f" Access URL not saved: {error}")
        except (BankReviewError, secret_store.SecretStoreError) as error:
            self._show(str(error))

    def _on_forget_token(self):
        """Remove the saved protected SimpleFIN token from this computer. Nothing in the company file changes."""
        try:
            removed = secret_store.clear_secret(self.window.config_folder)
        except secret_store.SecretStoreError as error:
            self._show(str(error))
            return
        if not secret_store.supported() and not removed:
            self._show("No saved SimpleFIN token on this computer. Protected token storage is Windows only; "
                       "use AERA_SIMPLEFIN_ACCESS_URL here.")
        elif removed:
            self._show("Saved SimpleFIN token removed from this computer. The company file was not changed.")
        else:
            self._show("No saved SimpleFIN token on this computer.")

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

    # --- file import (OFX/QFX, QIF, CSV, Excel, PDF, clipboard) -------------
    def _on_paste_clipboard(self):
        """Import tab-separated or comma-separated table text from the clipboard, or OFX/QIF text."""
        try:
            if self.workspace is None:
                raise BankFileError("No company is open. Nothing was imported.")
            text = QApplication.clipboard().text()
            if not text or not text.strip():
                raise BankFileError("The clipboard is empty. Copy the statement rows first. Nothing was imported.")
            stripped = text.lstrip()
            data = text.encode("utf-8")
            if stripped.startswith("OFXHEADER:") or "<OFX>" in text:
                self.import_bytes(data, "clipboard.ofx", fmt="ofx")
            elif stripped.startswith("!Type:"):
                self.import_bytes(data, "clipboard.qif", fmt="qif")
            else:
                self.import_bytes(data, "clipboard.txt", fmt="clipboard")
        except (BankFileError, BankReviewError) as error:
            self._show(str(error))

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
            if fmt in bank_file_import.MAPPED_FORMATS:
                header = bank_file_import.table_header(data, fmt)
                saved = bank_file_import.saved_mapping(self._store(), account)
                if saved is not None and all(col in header for col in saved.fields.values()):
                    mapping = saved
                else:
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
            if fmt in bank_file_import.MAPPED_FORMATS:
                bank_file_import.save_mapping(store, bank_account_id, mapping)
        except (BankFileError, BankReviewError) as error:
            self._show(str(error))
            self.refresh()
            return None
        self.refresh()
        extra = self._auto_apply_rules()
        if extra:
            self.refresh()
        self._show(f"File import complete. Fetched {counts['fetched']}, added {counts['added']}, "
                   f"already known {counts['duplicates']}, changed (needs review) {counts['changed_needs_review']}, "
                   f"unmatched now {counts['unmatched']}." + extra)

    def do_sync(self, access_url, bank_account_id, since):
        try:
            counts = bank_review.sync_simplefin(self._store(), access_url=access_url,
                                                bank_account_id=bank_account_id, since=since,
                                                granted_by=ACTOR, adapter=self.sync_adapter)
        except BankReviewError as error:
            self._show(str(error))
            self.refresh()
            return False
        self.refresh()
        extra = self._auto_apply_rules()
        if extra:
            self.refresh()
        self._show(f"SimpleFIN sync complete. Fetched {counts['fetched']}, added {counts['added']}, "
                   f"already known {counts['duplicates']}, changed (needs review) {counts['changed_needs_review']}, "
                   f"unmatched now {counts['unmatched']}." + extra)
        return True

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

    # --- categorisation rules -----------------------------------------------
    def list_rules(self):
        if self.workspace is None:
            return ()
        return bank_review.list_rules(self._store())

    def do_save_rule(self, conditions, category_account_id, direction="any", scope_account_id=None, match="all",
                     auto_post=False, rule_id=None):
        """Save one rule. Returns the rule, or None when refused (the notice then gives the reason)."""
        try:
            if self.workspace is None:
                raise bank_rules.BankRuleError("No company is open. Nothing was saved.")
            rule = bank_rules.make_rule(conditions=conditions, category_account_id=category_account_id,
                                        direction=direction, scope_account_id=scope_account_id, match=match,
                                        auto_post=auto_post, rule_id=rule_id)
            known = {acct_id for acct_id, _n, _t in entry_service.accounts(self.workspace)}
            if rule.category_account_id not in known:
                raise bank_rules.BankRuleError("Choose a category account from the chart of accounts. "
                                               "Nothing was saved.")
            if rule.scope_account_id is not None and rule.scope_account_id not in known:
                raise bank_rules.BankRuleError("Rule account scope is not in the chart of accounts. "
                                               "Nothing was saved.")
            bank_review.save_bank_rule(self._store(), rule)
        except (bank_rules.BankRuleError, BankReviewError) as error:
            self._show(str(error))
            return None
        self._show("Rule saved. Use Apply rules to categorise unmatched lines." if rule_id is None
                   else "Rule updated. Use Apply rules to categorise unmatched lines.")
        return rule

    def do_remove_rule(self, rule_id):
        try:
            if self.workspace is None:
                raise bank_rules.BankRuleError("No company is open. Nothing was removed.")
            bank_review.remove_bank_rule(self._store(), rule_id)
        except (bank_rules.BankRuleError, BankReviewError) as error:
            self._show(str(error))
            return False
        self._show("Rule removed. Lines it categorised keep their category.")
        return True

    def do_move_rule(self, rule_id, offset):
        """Move a rule up (-1) or down (+1) in priority order. Returns the saved rules, or None."""
        try:
            if self.workspace is None:
                raise bank_rules.BankRuleError("No company is open. Nothing was moved.")
            rules = bank_review.move_bank_rule(self._store(), rule_id, offset)
        except (bank_rules.BankRuleError, BankReviewError) as error:
            self._show(str(error))
            return None
        self._show("Rule order saved. The first matching rule wins.")
        return rules

    def do_export_rules(self, path):
        """Write the saved rules to a CSV file. Returns the path, or None when refused."""
        try:
            if self.workspace is None:
                raise bank_rules.BankRuleError("No company is open. Nothing was exported.")
            text = bank_review.export_bank_rules_csv(self._store())
            Path(path).write_text(text, encoding="utf-8")
        except (bank_rules.BankRuleError, BankReviewError, OSError) as error:
            self._show(f"Rules not exported: {error}")
            return None
        self._show(f"Rules exported to {Path(path).name} ({len(self.list_rules())} rule(s)).")
        return path

    def do_import_rules(self, text):
        """Add rules from CSV text. One bad row adds nothing. Returns the number added, or None."""
        try:
            if self.workspace is None:
                raise bank_rules.BankRuleError("No company is open. Nothing was imported.")
            added = bank_review.import_bank_rules_csv(self._store(), text)
        except (bank_rules.BankRuleError, BankReviewError) as error:
            self._show(str(error))
            return None
        self._show(f"Rules imported: {added} rule(s) added. Use Apply rules to categorise unmatched lines.")
        return added

    def _rule_notice(self, result):
        text = (f"Rules: {result['categorised']} line(s) categorised by {result['rules']} rule(s). "
                f"{result['unmatched']} line(s) remain unmatched.")
        if result["auto_posted"]:
            text += f" {result['auto_posted']} posted automatically by auto-post rules."
        if result["unposted"]:
            reason = result["errors"][0] if result["errors"] else "posting was refused"
            text += f" {result['unposted']} auto-post line(s) were not posted: {reason}"
        return text

    def do_apply_rules(self):
        """Categorise unmatched lines with the saved rules; auto-post rules also post. Returns counts or None."""
        try:
            if self.workspace is None:
                raise BankReviewError("No company is open. Nothing was changed.")
            known = {acct_id for acct_id, _n, _t in entry_service.accounts(self.workspace)}
            result = bank_review.apply_rules(self._store(), known, service=self.workspace.service, actor=ACTOR)
        except (bank_rules.BankRuleError, BankReviewError) as error:
            self._show(str(error))
            self.refresh()
            return None
        self.refresh()
        self._show(self._rule_notice(result))
        return result

    def _on_rules(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was changed.")
            return
        window = self.window
        dialog = RulesDialog(self, window)
        dialog.exec()
        self.refresh()

    def _on_apply_rules(self):
        self.do_apply_rules()

    def _auto_apply_rules(self):
        """Run the saved rules after a sync or file import. Returns text to add to the notice, or empty."""
        ws = self.workspace
        if ws is None:
            return ""
        known = {acct_id for acct_id, _n, _t in entry_service.accounts(ws)}
        try:
            result = bank_review.apply_rules(self._store(), known, service=ws.service, actor=ACTOR)
        except (bank_rules.BankRuleError, BankReviewError) as error:
            return f" Rules were not applied: {error}"
        extra = ""
        if result["categorised"]:
            extra += f" Rules categorised {result['categorised']} line(s)."
        if result["auto_posted"]:
            extra += f" {result['auto_posted']} posted automatically by auto-post rules."
        if result["unposted"]:
            reason = result["errors"][0] if result["errors"] else "posting was refused"
            extra += f" {result['unposted']} auto-post line(s) were not posted: {reason}"
        return extra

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

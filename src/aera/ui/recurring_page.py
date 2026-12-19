"""Recurring transactions screen: memorized templates that post one occurrence through the posting boundary.

Widgets call aera.recurring. Every post goes through aera.postings.post_and_record (CompanyService.post),
so a refusal saves and posts nothing and the notice says why. The demo company works through its labelled
test engine and stays marked [DEMO].
"""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import recurring
from aera.recurring import RecurringError
from aera.storage import CompanyStore
from aera.ui import entry_service

ACTOR = "aera-desktop-recurring"
COLUMNS = ("Name", "Next date", "Frequency", "Status", "Last entered", "Lines")
STATUS_NOTE = ("Memorized templates post one occurrence at a time through the posting boundary. "
               "Entering the same date twice adds nothing.")


class RecurringTemplateDialog(QDialog):
    """New or edited template: name, description, frequency, next date and balanced lines."""

    def __init__(self, accounts, template=None, parent=None):
        super().__init__(parent)
        self._account_list = list(accounts)
        self.setWindowTitle("Edit recurring template" if template is not None else "New recurring template")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.description = QLineEdit()
        self.frequency = QComboBox()
        for value in recurring.FREQUENCIES:
            self.frequency.addItem(recurring.FREQUENCY_LABELS[value], value)
        self.next_date = QLineEdit()
        self.next_date.setPlaceholderText("YYYY-MM-DD")
        form.addRow("Name", self.name)
        form.addRow("Description", self.description)
        form.addRow("Frequency", self.frequency)
        form.addRow("Next date", self.next_date)
        layout.addLayout(form)
        self.lines = QTableWidget(0, 2)
        self.lines.setHorizontalHeaderLabels(["Account", "Amount (+ debit, - credit)"])
        self.lines.horizontalHeader().setStretchLastSection(True)
        self.lines.verticalHeader().setVisible(False)
        layout.addWidget(self.lines)
        row = QHBoxLayout()
        add = QPushButton("Add line")
        remove = QPushButton("Remove line")
        add.clicked.connect(lambda: self.add_line())
        remove.clicked.connect(self._remove_line)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        layout.addLayout(row)
        self.error = QLabel()
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if template is not None:
            self.name.setText(template["name"])
            self.description.setText(template["description"])
            self.frequency.setCurrentIndex(max(self.frequency.findData(template["frequency"]), 0))
            self.next_date.setText(template["next_date"])
            for account_id, amount in template["lines"]:
                self.add_line(account_id, amount)
        else:
            self.next_date.setText("")
            self.add_line()
            self.add_line()

    def add_line(self, account_id=None, amount=""):
        row = self.lines.rowCount()
        self.lines.insertRow(row)
        combo = QComboBox()
        for acct_id, name, _type in self._accounts:
            combo.addItem(name, acct_id)
        if account_id is not None:
            combo.setCurrentIndex(max(combo.findData(account_id), 0))
        self.lines.setCellWidget(row, 0, combo)
        self.lines.setCellWidget(row, 1, QLineEdit(amount))

    def _remove_line(self):
        row = self.lines.currentRow()
        if row >= 0:
            self.lines.removeRow(row)

    def lines_value(self):
        out = []
        for row in range(self.lines.rowCount()):
            account_id = self.lines.cellWidget(row, 0).currentData()
            text = self.lines.cellWidget(row, 1).text().strip()
            if not text:
                continue
            out.append([account_id, text])
        return out

    def values(self):
        return {"name": self.name.text(), "description": self.description.text(),
                "frequency": self.frequency.currentData(), "next_date": self.next_date.text().strip(),
                "lines": self.lines_value()}

    @property
    def _accounts(self):
        return self._account_list


class RecurringPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.header = QLabel()
        self.header.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}
        row = QHBoxLayout()
        for label, handler in (("New...", self._on_new), ("Edit...", self._on_edit),
                               ("Pause/Resume", self._on_toggle_pause), ("Enter now", self._on_enter),
                               ("Delete", self._on_delete)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.header)
        layout.addWidget(QLabel(STATUS_NOTE))
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    # --- state -------------------------------------------------------------
    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _names(self):
        if self.workspace is None:
            return {}
        return entry_service.account_names(self.workspace)

    def _templates(self):
        try:
            return recurring.list_templates(self._store())
        except RecurringError as error:
            self.notice.setText(str(error))
            return []

    def refresh(self):
        self.table.setRowCount(0)
        ws = self.workspace
        if ws is None:
            self.header.setText("No company is open.")
            return
        templates = self._templates()
        names = self._names()
        demo = "[DEMO] " if ws.demo else ""
        due = len(recurring.due_templates(self._store(), date.today().isoformat()))
        self.header.setText(f"{demo}Recurring templates: {len(templates)}. Due by today: {due}.")
        for template in templates:
            row = self.table.rowCount()
            self.table.insertRow(row)
            lines = "; ".join(f"{names.get(account, account)} {amount}" for account, amount in template["lines"])
            values = (template["name"], template["next_date"],
                      recurring.FREQUENCY_LABELS[template["frequency"]],
                      "Paused" if template["paused"] else "Active",
                      template["last_entered"] or "-", lines)
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, template["template_id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()

    def selected_template_id(self):
        row = self.table.currentRow()
        if row < 0:
            raise RecurringError("Select a template first. Nothing was changed.")
        return self.table.item(row, 0).data(Qt.UserRole)

    def _show(self, text):
        self.notice.setText(text)

    # --- actions (dialogs only choose values; do_* do the work) ----------
    def _accounts(self):
        if self.workspace is None:
            return []
        return entry_service.accounts(self.workspace)

    def do_create(self, fields):
        try:
            if self.workspace is None:
                raise RecurringError("No company is open. Nothing was saved.")
            template = recurring.create_template(self._store(), fields)
        except RecurringError as error:
            self._show(f"Not saved: {error}")
            return None
        self.refresh()
        self._show("Template saved. Use Enter now to post one occurrence.")
        return template

    def do_update(self, template_id, fields):
        try:
            if self.workspace is None:
                raise RecurringError("No company is open. Nothing was saved.")
            template = recurring.update_template(self._store(), template_id, fields)
        except RecurringError as error:
            self._show(f"Not saved: {error}")
            return None
        self.refresh()
        self._show("Template updated.")
        return template

    def do_delete(self, template_id):
        try:
            if self.workspace is None:
                raise RecurringError("No company is open. Nothing was deleted.")
            recurring.delete_template(self._store(), template_id)
        except RecurringError as error:
            self._show(f"Not deleted: {error}")
            return False
        self.refresh()
        self._show("Template deleted. Postings already made stay in the ledger.")
        return True

    def do_pause(self, template_id, paused):
        try:
            if self.workspace is None:
                raise RecurringError("No company is open. Nothing was changed.")
            template = recurring.set_paused(self._store(), template_id, paused)
        except RecurringError as error:
            self._show(f"Not changed: {error}")
            return None
        self.refresh()
        self._show("Template paused. Nothing will be posted until it is resumed." if paused
                   else "Template resumed.")
        return template

    def do_enter(self, template_id, posted_on=None):
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was posted.")
            return None
        try:
            result = recurring.enter_now(self._store(), ws.service, template_id, posted_on=posted_on, actor=ACTOR)
        except RecurringError as error:
            self._show(str(error))
            self.refresh()
            return None
        self.refresh()
        if result["replayed"]:
            self._show(f"Already posted for {result['posted_on']}. Nothing new was posted. "
                       f"Next date: {result['next_date']}.")
        else:
            self._show(f"Posted {result['posted_on']}. Next date: {result['next_date']}. "
                       f"Generation {result['receipt'].generation}.")
        return result

    def _on_new(self):
        accounts = self._accounts()
        if not accounts:
            self._show("No accounts to choose from: this company has no account list yet. Nothing was saved.")
            return
        dialog = RecurringTemplateDialog(accounts, None, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self.do_create(dialog.values())

    def _on_edit(self):
        try:
            template_id = self.selected_template_id()
        except RecurringError as error:
            self._show(str(error))
            return
        accounts = self._accounts()
        if not accounts:
            self._show("No accounts to choose from: this company has no account list yet. Nothing was saved.")
            return
        template = next((t for t in self._templates() if t["template_id"] == template_id), None)
        if template is None:
            self._show("That template no longer exists. Nothing was changed.")
            return
        dialog = RecurringTemplateDialog(accounts, template, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self.do_update(template_id, dialog.values())

    def _on_toggle_pause(self):
        try:
            template_id = self.selected_template_id()
        except RecurringError as error:
            self._show(str(error))
            return
        template = next((t for t in self._templates() if t["template_id"] == template_id), None)
        if template is None:
            self._show("That template no longer exists. Nothing was changed.")
            return
        self.do_pause(template_id, not template["paused"])

    def _on_enter(self):
        try:
            template_id = self.selected_template_id()
        except RecurringError as error:
            self._show(str(error))
            return
        self.do_enter(template_id)

    def _on_delete(self):
        try:
            template_id = self.selected_template_id()
        except RecurringError as error:
            self._show(str(error))
            return
        self.do_delete(template_id)

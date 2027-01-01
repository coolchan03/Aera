"""Transaction register for one account: saved rows with running balance, filters, sorting, and a bottom
row for a new entry. Rules live in aera.ui.entries; posting goes through aera.ui.entry_service."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.ui import entry_service, recovery, services
from aera.ui.entries import (EntryError, difference, money, parse_amount, parse_signed, register_view,
                             require_balanced)
from aera.ui.account_picker import AccountPicker
from aera.ui.journal import open_journal

COLUMNS = ("Date", "No.", "Description", "Transfer", "Deposit", "Withdrawal", "Balance")
SORT_KEYS = ("date", None, "description", "transfer", "deposit", "withdrawal", "balance")
NOT_AVAILABLE = "not available"
HIDEABLE = ("No.", "Transfer", "Balance")  # date, description and amounts always stay on screen
_AMOUNTS = ("Deposit", "Withdrawal", "Balance")


def column_order(saved):
    """Every column once: saved names first, then any the saved order does not mention."""
    known = [name for name in dict.fromkeys(saved) if name in COLUMNS]
    return tuple(known + [name for name in COLUMNS if name not in known])


class ColumnDialog(QDialog):
    """Show, hide and reorder register columns without a mouse."""

    def __init__(self, layout_choice, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Register columns")
        order, hidden = layout_choice
        self.list = QListWidget()
        self._fill(order, hidden)
        up = QPushButton("Move up")
        up.clicked.connect(lambda: self._move_current(-1))
        down = QPushButton("Move down")
        down.clicked.connect(lambda: self._move_current(1))
        default = QPushButton("Reset to default")
        default.clicked.connect(self.reset)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        moves = QHBoxLayout()
        for button in (up, down, default):
            button.setAutoDefault(False)
            moves.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Tick the columns to show, top to bottom is left to right."))
        layout.addWidget(self.list)
        layout.addLayout(moves)
        layout.addWidget(buttons)

    def _fill(self, order, hidden):
        self.list.clear()
        for name in order:
            item = QListWidgetItem(name)
            if name in HIDEABLE:
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked if name in hidden else Qt.Checked)
            else:
                item.setText(f"{name} (always shown)")
                item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            item.setData(Qt.UserRole, name)
            self.list.addItem(item)
        self.list.setCurrentRow(0)

    def _row(self, name):
        return next(r for r in range(self.list.count()) if self.list.item(r).data(Qt.UserRole) == name)

    def set_visible(self, name, visible):
        if name in HIDEABLE:
            self.list.item(self._row(name)).setCheckState(Qt.Checked if visible else Qt.Unchecked)

    def move(self, name, offset):
        row = self._row(name)
        target = max(0, min(self.list.count() - 1, row + offset))
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)

    def _move_current(self, offset):
        item = self.list.currentItem()
        if item is not None:
            self.move(item.data(Qt.UserRole), offset)

    def reset(self):
        self._fill(COLUMNS, ())

    def choice(self):
        """(order, hidden) as column titles."""
        items = [self.list.item(r) for r in range(self.list.count())]
        order = tuple(i.data(Qt.UserRole) for i in items)
        hidden = tuple(i.data(Qt.UserRole) for i in items
                       if i.data(Qt.UserRole) in HIDEABLE and i.checkState() == Qt.Unchecked)
        return order, hidden


class SplitDialog(QDialog):
    """Lines across several accounts. Refuses to accept while the lines do not balance."""

    def __init__(self, accounts, first_account_id, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Split this entry")
        self._accounts = accounts
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Account", "Amount (+ in, - out)", "Memo"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.difference = QLabel()
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Use these lines")
        self.buttons.button(QDialogButtonBox.Cancel).setDefault(True)
        add = QPushButton("Add line")
        add.clicked.connect(lambda: self.add_line())
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        self.table.itemChanged.connect(lambda _item: self.update_total())
        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addWidget(add)
        layout.addWidget(self.difference)
        layout.addWidget(self.error)
        layout.addWidget(self.buttons)
        self.add_line(first_account_id)
        self.add_line()
        self.update_total()

    def add_line(self, account_id=None):
        row = self.table.rowCount()
        self.table.insertRow(row)
        combo = QComboBox()
        for acct_id, name, _type in self._accounts:
            combo.addItem(name, acct_id)
        if account_id is not None:
            index = combo.findData(account_id)
            combo.setCurrentIndex(max(index, 0))
        self.table.setCellWidget(row, 0, combo)
        combo.currentIndexChanged.connect(lambda _i: self.update_total())
        self.table.setItem(row, 1, QTableWidgetItem(""))
        self.table.setItem(row, 2, QTableWidgetItem(""))

    def lines(self):
        """(account_id, Decimal, memo) for each line; raises EntryError naming the bad line."""
        out = []
        for row in range(self.table.rowCount()):
            account_id = self.table.cellWidget(row, 0).currentData()
            text = self.table.item(row, 1).text()
            if not text.strip():
                continue
            try:
                value = parse_signed(text)
            except EntryError as error:
                raise EntryError(f"Line {row + 1}: {error}") from error
            out.append((account_id, value, self.table.item(row, 2).text()))
        return out

    def update_total(self):
        try:
            left = difference([(a, v) for a, v, _m in self.lines()])
        except EntryError:
            self.difference.setText("Difference: not available (fix the line amounts)")
            return
        self.difference.setText(f"Difference: {money(left)}" + ("  (balanced)" if left == 0 else ""))

    def _accept(self):
        try:
            lines = self.lines()
            require_balanced([(a, v) for a, v, _m in lines])
        except EntryError as error:
            self.error.setText(str(error))
            return
        self.accept()


class PostingChangeDialog(QDialog):
    """Edit or delete of one posted entry. The reason is required; the dialog does not accept without one."""

    def __init__(self, title, *, description=None, posted_on=None, summary=None, warning_lines=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        if summary:
            layout.addWidget(QLabel(summary))
        # Saved bank lines that point to this posting. Shown before the change; the change needs an explicit tick.
        self.warning = None
        self.confirm = None
        if warning_lines:
            self.warning = QLabel(bank_line_warning(warning_lines))
            self.warning.setWordWrap(True)
            self.warning.setObjectName("bankLineWarning")
            layout.addWidget(self.warning)
            self.confirm = QCheckBox("I have read the bank lines above and confirm this change")
            layout.addWidget(self.confirm)
        self.description = None
        self.posted_on = None
        if description is not None:
            layout.addWidget(QLabel("Description"))
            self.description = QLineEdit(description)
            layout.addWidget(self.description)
        if posted_on is not None:
            layout.addWidget(QLabel("Date (YYYY-MM-DD)"))
            self.posted_on = QLineEdit(posted_on)
            layout.addWidget(self.posted_on)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Reason for this change (required)")
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Save change")
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(QLabel("Reason"))
        layout.addWidget(self.reason)
        layout.addWidget(self.error)
        layout.addWidget(self.buttons)

    def values(self):
        return {"description": None if self.description is None else self.description.text(),
                "posted_on": None if self.posted_on is None else self.posted_on.text(),
                "reason": self.reason.text().strip()}

    def _accept(self):
        if not self.reason.text().strip():
            self.error.setText("A reason is required. Nothing was changed.")
            return
        if self.confirm is not None and not self.confirm.isChecked():
            self.error.setText("Confirm the bank lines above before saving. Nothing was changed.")
            return
        self.accept()


def bank_line_warning(lines):
    """Plain text naming each saved bank line that points to the posting. Amounts are exact decimal text."""
    rows = [f"  {line['provider_id']}  {line['date']}  {line['amount']}  {line['description']}" for line in lines]
    return ("This entry is the posting for these saved bank lines:\n" + "\n".join(rows) + "\n"
            "The bank lines stay in the feed. Reconciliation will list this change and show the effect on the "
            "beginning balance.")


class TagKindsDialog(QDialog):
    """The kinds of tag a company added to job, project, class, department, location and fund."""

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Kinds of tag")
        self.name = QLineEdit()
        self.name.setAccessibleName("Name of the kind of tag")
        self.name.setPlaceholderText("For example Truck")
        self.list = QListWidget()
        self.list.setAccessibleName("Kinds of tag you added")
        self.message = QLabel()
        self.message.setWordWrap(True)
        actions = QHBoxLayout()
        for text, action in (("Add", self.add), ("Rename selected", self.rename),
                             ("Stop using or use again", self.toggle)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, a=action: self._try(a))
            actions.addWidget(button)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        intro = QLabel("Job, project, class, department, location and fund are always there. Kinds you add here get "
                       "their own profit and loss report. Entries keep their tags when you rename a kind or stop using it.")
        intro.setWordWrap(True)
        layout = QVBoxLayout(self)
        for widget in (intro, QLabel("Name"), self.name):
            layout.addWidget(widget)
        layout.addLayout(actions)
        for widget in (self.list, self.message, close):
            layout.addWidget(widget)
        self.resize(480, 380)
        self._fill()

    def _fill(self):
        row = self.list.currentRow()
        self.list.clear()
        for identity, name, active in services.own_tag_kinds(self.workspace):
            item = QListWidgetItem(name if active else f"{name} (not in use)")
            item.setData(Qt.UserRole, (identity, active))
            self.list.addItem(item)
        self.list.setCurrentRow(min(max(row, 0), self.list.count() - 1))

    def _try(self, action):
        try:
            self.message.setText(action())
        except (ValueError, PermissionError) as error:
            self.message.setText(str(error))
            return
        self._fill()

    def _selected(self):
        item = self.list.currentItem()
        if item is None:
            raise ValueError("Select a kind of tag first.")
        return item.data(Qt.UserRole)

    def add(self):
        services.add_tag_kind(self.workspace, self.name.text())
        self.name.clear()
        return "Added."

    def rename(self):
        services.change_tag_kind(self.workspace, self._selected()[0], name=self.name.text())
        self.name.clear()
        return "Renamed."

    def toggle(self):
        identity, active = self._selected()
        services.change_tag_kind(self.workspace, identity, active=not active)
        return "No longer in use." if active else "In use again."


class RegisterPage(QWidget):
    def __init__(self, window, account_id=None):
        super().__init__()
        self.window = window
        self._sort = "date"
        self._descending = False
        self._split_lines = None
        self._applying_layout = False
        self._build()
        if account_id is not None:
            self.select_account(account_id)
        self.refresh()

    # --- layout -------------------------------------------------------
    def _build(self):
        self.account = QComboBox()
        self.account.setMinimumWidth(220)
        self.account.currentIndexChanged.connect(lambda _i: self.refresh())
        self.date_from = QLineEdit()
        self.date_from.setMinimumWidth(116)
        self.date_from.setPlaceholderText("YYYY-MM-DD")
        self.date_from.setToolTip("Show entries on or after this date")
        self.date_to = QLineEdit()
        self.date_to.setMinimumWidth(116)
        self.date_to.setPlaceholderText("YYYY-MM-DD")
        self.date_to.setToolTip("Show entries on or before this date")
        self.search = QLineEdit()
        self.search.setMinimumWidth(200)
        self.search.setPlaceholderText("Search description")
        self.search.setToolTip("Search description or transfer")
        for widget in (self.date_from, self.date_to, self.search):
            widget.textChanged.connect(lambda _t: self.refresh())
        clear = QPushButton("Clear filters")
        clear.clicked.connect(self._clear_filters)
        journal = QPushButton("Journal entry...")
        journal.clicked.connect(lambda: open_journal(self.window))
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.forward = QLabel()

        self.edit_button = QPushButton("Edit...")
        self.edit_button.setToolTip("Edit the description or date of the selected posted entry")
        self.edit_button.clicked.connect(self._on_edit)
        self.delete_button = QPushButton("Delete...")
        self.delete_button.setToolTip("Delete the selected posted entry (a reason is required)")
        self.delete_button.clicked.connect(self._on_delete)
        self.void_button = QPushButton("Void...")
        self.void_button.setToolTip("Void the selected entry with a reversing entry; the original is kept")
        self.void_button.clicked.connect(self._on_void)
        self.tags_button = QPushButton("Job and fund...")
        self.tags_button.setToolTip("Set the job, class, department, location or fund of the selected entry, or of its single lines")
        self.tags_button.clicked.connect(lambda _checked=False: self._on_tags())
        self.tag_kinds_button = QPushButton("Kinds of tag...")
        self.tag_kinds_button.setToolTip("Add your own kind of tag, such as Truck, or rename or stop using one you added")
        self.tag_kinds_button.clicked.connect(lambda _checked=False: self._on_tag_kinds())
        self._rows = ()

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().sectionClicked.connect(self._sort_by)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        for index, name in enumerate(COLUMNS):
            side = Qt.AlignRight if name in _AMOUNTS else Qt.AlignLeft
            self.table.horizontalHeaderItem(index).setTextAlignment(side | Qt.AlignVCenter)
        self.table.horizontalHeader().setSectionsMovable(True)
        self.table.horizontalHeader().sectionMoved.connect(self._header_moved)
        self.table.horizontalHeader().sectionResized.connect(self._header_resized)
        columns = QPushButton("Columns...")
        columns.clicked.connect(self._choose_columns)

        self.entry_date = QLineEdit(date.today().isoformat())
        self.entry_date.setToolTip("Date of the new entry, YYYY-MM-DD")
        self.entry_description = QLineEdit()
        self.entry_description.setPlaceholderText("Description")
        self.entry_transfer = AccountPicker(self.window)
        self.entry_deposit = QLineEdit()
        self.entry_deposit.setPlaceholderText("Deposit")
        self.entry_withdrawal = QLineEdit()
        self.entry_withdrawal.setPlaceholderText("Withdrawal")
        self.split_button = QPushButton("Split...")
        self.split_button.clicked.connect(self._open_split)
        self.post_button = QPushButton("Enter")
        self.post_button.clicked.connect(self._post_row)
        for field in (self.entry_description, self.entry_deposit, self.entry_withdrawal):
            field.returnPressed.connect(self._post_row)
        for field in (self.entry_date, self.entry_description, self.entry_deposit, self.entry_withdrawal):
            field.textChanged.connect(lambda _t: self._autosave())
        self.entry_transfer.currentIndexChanged.connect(lambda _i: self._autosave())
        self.row_error = QLabel()
        self.row_error.setWordWrap(True)

        filters = QHBoxLayout()
        filters.addWidget(QLabel("Account"))
        filters.addWidget(self.account, 1)
        filters.addWidget(QLabel("Find"))
        filters.addWidget(self.search, 2)
        filters.addWidget(clear)
        filters.addWidget(journal)
        dates = QHBoxLayout()
        dates.addWidget(QLabel("From"))
        dates.addWidget(self.date_from)
        dates.addWidget(QLabel("To"))
        dates.addWidget(self.date_to)
        dates.addStretch(1)
        dates.addWidget(columns)
        entry = QHBoxLayout()
        for widget in (self.entry_date, self.entry_description, self.entry_transfer, self.entry_deposit,
                       self.entry_withdrawal, self.split_button, self.post_button):
            entry.addWidget(widget)

        layout = QVBoxLayout(self)
        layout.addWidget(self.notice)
        layout.addLayout(filters)
        layout.addLayout(dates)
        layout.addWidget(self.forward)
        row_actions = QHBoxLayout()
        row_actions.addWidget(self.edit_button)
        row_actions.addWidget(self.delete_button)
        row_actions.addWidget(self.void_button)
        row_actions.addWidget(self.tags_button)
        row_actions.addWidget(self.tag_kinds_button)
        row_actions.addStretch(1)
        layout.addLayout(row_actions)
        layout.addWidget(self.table, 1)
        layout.addLayout(entry)
        layout.addWidget(self.row_error)

    # --- column layout ------------------------------------------------
    def column_layout(self):
        settings = self.window.settings
        return column_order(settings.register_order), tuple(
            n for n in settings.register_hidden if n in HIDEABLE)

    def _apply_column_layout(self):
        order, hidden = self.column_layout()
        header = self.table.horizontalHeader()
        self._applying_layout = True
        for position, name in enumerate(order):
            header.moveSection(header.visualIndex(COLUMNS.index(name)), position)
        for index, name in enumerate(COLUMNS):
            self.table.setColumnHidden(index, name in hidden)
        self._applying_layout = False
        self._apply_column_widths()

    def _saved_widths(self):
        out = {}
        for entry in self.window.settings.register_widths:
            name, _, pixels = entry.partition("=")
            if name in COLUMNS and pixels.isdigit() and 20 <= int(pixels) <= 2000:
                out[name] = int(pixels)
        return out

    def _apply_column_widths(self):
        """Saved widths where the user chose one; otherwise wide enough for the text. Description stretches."""
        saved = self._saved_widths()
        self._applying_layout = True
        for index, name in enumerate(COLUMNS):
            if name == "Description":
                continue
            if name in saved:
                self.table.setColumnWidth(index, saved[name])
            else:
                self.table.resizeColumnToContents(index)
        self._applying_layout = False

    def _header_resized(self, index, _old, new):
        # A hidden column reports size 0 and the stretched one resizes by itself; neither is a user choice.
        if self._applying_layout or COLUMNS[index] == "Description" or new < 20:
            return
        widths = dict(self._saved_widths())
        widths[COLUMNS[index]] = new
        self.window.apply_settings(replace(
            self.window.settings, register_widths=tuple(f"{n}={w}" for n, w in sorted(widths.items()))))

    def apply_column_choice(self, order, hidden):
        self.window.apply_settings(replace(self.window.settings, register_order=tuple(order),
                                           register_hidden=tuple(hidden)))
        self._apply_column_layout()

    def _header_moved(self, *_args):
        if self._applying_layout:
            return
        header = self.table.horizontalHeader()
        order = tuple(COLUMNS[header.logicalIndex(position)] for position in range(header.count()))
        self.apply_column_choice(order, self.column_layout()[1])

    def _choose_columns(self):
        dialog = ColumnDialog(self.column_layout(), self)
        if dialog.exec() == QDialog.Accepted:
            self.apply_column_choice(*dialog.choice())

    def select_account(self, account_id):
        index = self.account.findData(account_id)
        if index >= 0:
            self.account.setCurrentIndex(index)

    # --- data ---------------------------------------------------------
    def _accounts(self):
        return entry_service.accounts(self.window.workspace)

    def refresh(self):
        self._apply_column_layout()
        ws = self.window.workspace
        accounts = self._accounts()
        current = self.account.currentData()
        self.account.blockSignals(True)
        self.account.clear()
        for acct_id, name, _type in entry_service.accounts(ws, every=True):
            self.account.addItem(name, acct_id)
        if current is not None and self.account.findData(current) >= 0:
            self.account.setCurrentIndex(self.account.findData(current))
        self.account.blockSignals(False)
        self.entry_transfer.blockSignals(True)
        self.entry_transfer.fill()
        for index in range(self.entry_transfer.count()):
            if self.entry_transfer.itemData(index) != self.account.currentData():
                self.entry_transfer.setCurrentIndex(index)
                break
        self.entry_transfer.blockSignals(False)
        demo = " [DEMO]" if ws is not None and ws.demo else ""
        if ws is None:
            self.notice.setText("No company is open. Open a company or load the demo company.")
            self._set_enabled(False)
            self.table.setRowCount(0)
            return
        if not accounts:
            self.notice.setText(f"Accounts{demo}: not available. A company file has no account list in the "
                                "screens yet, so no register can be shown and nothing can be posted here.")
            self._set_enabled(False)
            self.table.setRowCount(0)
            self.forward.setText("")
            return
        self.notice.setText(f"Register{demo}" + ("" if ws.service else
                                                 "  (posting needs the native engine: not configured)"))
        self._set_enabled(True)
        account_id = self.account.currentData()
        if account_id is None:
            self.table.setRowCount(0)
            return
        try:
            view = register_view(entry_service.saved_postings(ws), account_id,
                                 entry_service.account_names(ws), date_from=self.date_from.text().strip(),
                                 date_to=self.date_to.text().strip(), text=self.search.text(),
                                 sort=self._sort, descending=self._descending)
        except EntryError as error:
            self.row_error.setText(str(error))
            return
        self._fill(view)

    def _fill(self, view):
        self._rows = view.rows
        self.table.setRowCount(len(view.rows))
        self.forward.setText(f"Balance brought forward: {money(view.brought_forward)}"
                             if self.date_from.text().strip() else "")
        for row, item in enumerate(view.rows):
            cells = (item.posted_on, NOT_AVAILABLE, item.description, item.transfer,
                     "" if item.deposit is None else money(item.deposit),
                     "" if item.withdrawal is None else money(item.withdrawal), money(item.balance))
            for col, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if col >= 4:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(row, col, cell)
        self._apply_column_widths()

    def _set_enabled(self, enabled):
        for widget in (self.entry_date, self.entry_description, self.entry_transfer, self.entry_deposit,
                       self.entry_withdrawal, self.split_button, self.post_button):
            widget.setEnabled(enabled)

    # --- actions ------------------------------------------------------
    def _selected_entry(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._rows):
            return None
        return self._rows[row]

    def _on_edit(self):
        self.row_error.setText("")
        ws = self.window.workspace
        try:
            entry_service.check_change_allowed(ws)
        except entry_service.PostingRefused as error:
            self.row_error.setText(str(error))
            return
        item = self._selected_entry()
        if item is None:
            self.row_error.setText("Select a posted entry first. Nothing was changed.")
            return
        try:
            lines = entry_service.bank_lines_for_posting(ws, item.command_id)
        except entry_service.PostingRefused as error:
            self.row_error.setText(str(error))
            return
        dialog = PostingChangeDialog("Edit posted entry", description=item.description, posted_on=item.posted_on,
                                     warning_lines=lines, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.values()
        try:
            entry_service.edit_posting(ws, item.command_id, description=values["description"],
                                       posted_on=values["posted_on"], reason=values["reason"])
        except entry_service.PostingRefused as error:
            self.row_error.setText(str(error))
            return
        self._after_change("Entry changed. The change and its reason are in the audit history.")

    def _on_tags(self, values=None):
        """Set the job, project, class and fund of the selected entry and of its lines; values skips the form (tests)."""
        from aera.ui.report_view import posting_tags
        self.row_error.setText("")
        ws = self.window.workspace
        kinds = services.tag_kinds(ws)
        item = self._selected_entry()
        if item is None:
            self.row_error.setText("Select a posted entry first. Nothing was changed.")
            return
        by_line = []  # (position, tags) of the lines that were changed
        if values is None:
            current = next((posting_tags(p) for p in services.tagged_postings(ws)
                            if p["command_id"] == item.command_id), {})
            dialog = QDialog(self)
            dialog.setWindowTitle("Job, department and fund")
            form = QFormLayout(dialog)
            edits = {}
            for word, name in kinds:
                edits[word] = QLineEdit(current.get(word, ""))
                edits[word].setAccessibleName(name)
                form.addRow(name, edits[word])
            lines = services.taggable_lines(ws, item.command_id)
            table = None
            if len(lines) > 1:  # with one line, the entry's own tags say it all
                note = QLabel("Fill in a line below only where it differs from the whole entry.")
                note.setWordWrap(True)
                form.addRow(note)
                headers = ["Account", "Amount", *(name for _word, name in kinds)]
                table = QTableWidget(len(lines), len(headers))
                table.setAccessibleName("Single lines of this entry")
                table.setHorizontalHeaderLabels(headers)
                for row, (_line, account, amount, tags) in enumerate(lines):
                    for column, text in enumerate([account, amount, *(tags.get(word, "") for word, _name in kinds)]):
                        cell = QTableWidgetItem(text)
                        if column < 2:
                            cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                        if column == 1:
                            cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                        table.setItem(row, column, cell)
                table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
                for column in (0, 1):
                    table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
                table.setMinimumSize(920, 180)
                form.addRow(table)
            buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            form.addRow(buttons)
            if dialog.exec() != QDialog.Accepted:
                return
            values = {word: edit.text().strip() for word, edit in edits.items()}
            for row, (line, _account, _amount, tags) in enumerate(lines if table is not None else []):
                typed = {word: table.item(row, 2 + n).text().strip() for n, (word, _name) in enumerate(kinds)}
                if typed != {word: tags.get(word, "") for word, _name in kinds}:
                    by_line.append((line, typed))
        try:
            services.set_entry_tags(ws, item.command_id, **values)
            for line, typed in by_line:
                services.set_entry_tags(ws, item.command_id, line=line, **typed)
        except ValueError as error:
            self.row_error.setText(str(error))
            return
        self.notice.setText("Saved. Job costs, funds and the reports by job, project, class, department, location and fund use it.")

    def _on_tag_kinds(self):
        """Add, rename or stop using the kinds of tag the company added."""
        self.row_error.setText("")
        if self.window.workspace is None:
            self.row_error.setText("No company is open.")
            return
        TagKindsDialog(self.window.workspace, self).exec()

    def _on_delete(self):
        self.row_error.setText("")
        ws = self.window.workspace
        try:
            entry_service.check_change_allowed(ws)
        except entry_service.PostingRefused as error:
            self.row_error.setText(str(error))
            return
        item = self._selected_entry()
        if item is None:
            self.row_error.setText("Select a posted entry first. Nothing was changed.")
            return
        try:
            lines = entry_service.bank_lines_for_posting(ws, item.command_id)
        except entry_service.PostingRefused as error:
            self.row_error.setText(str(error))
            return
        dialog = PostingChangeDialog("Delete posted entry", parent=self, warning_lines=lines,
                                     summary=f"Delete {item.posted_on} {item.description}? "
                                             "The entry is removed from the ledger and the reason is kept in the audit "
                                             "history.")
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            entry_service.delete_posting(ws, item.command_id, reason=dialog.values()["reason"])
        except entry_service.PostingRefused as error:
            self.row_error.setText(str(error))
            return
        self._after_change("Entry deleted. The reason is in the audit history.")

    def _on_void(self):
        self.row_error.setText("")
        item = self._selected_entry()
        if item is None:
            self.row_error.setText("Select a posted entry first. Nothing was changed.")
            return
        reason, ok = QInputDialog.getText(self, "Void entry", f"Void {item.posted_on} {item.description}? Reason:")
        if ok:
            self.do_void(item.command_id, reason)

    def do_void(self, command_id, reason):
        try:
            services.void_posting(self.window.workspace, command_id, date.today().isoformat(), reason)
        except (entry_service.PostingRefused, ValueError, PermissionError) as error:
            self.row_error.setText(str(error))
            return
        self._after_change("Voided with a reversing entry dated today. The original is kept.")

    def _after_change(self, text):
        self.refresh()
        self.row_error.setText(text)

    def _sort_by(self, column):
        key = SORT_KEYS[column]
        if key is None:
            return
        if self._sort == key:
            self._descending = not self._descending
        else:
            self._sort, self._descending = key, False
        self.refresh()

    def _clear_filters(self):
        for widget in (self.date_from, self.date_to, self.search):
            widget.blockSignals(True)
            widget.clear()
            widget.blockSignals(False)
        self.refresh()

    def _post_row(self):
        account_id = self.account.currentData()
        self.row_error.setText("")
        ws = self.window.workspace
        try:
            if self.entry_transfer.account_id() is None:
                raise EntryError("Choose a transfer account.")
            deposit = parse_amount(self.entry_deposit.text()) if self.entry_deposit.text().strip() else None
            withdrawal = (parse_amount(self.entry_withdrawal.text())
                          if self.entry_withdrawal.text().strip() else None)
            if self._split_lines is not None:
                command = entry_service.new_split_command(
                    ws, self.entry_date.text(), self.entry_description.text(), self._split_lines)
            else:
                command = entry_service.new_register_command(
                    ws, account_id, self.entry_transfer.account_id(),
                    self.entry_date.text(), self.entry_description.text(), deposit, withdrawal)
            before = entry_service.generation(ws)
            entry_service.post_command(ws, command)
        except EntryError as error:
            self.row_error.setText(str(error))
            return
        notice = "Saved."
        try:
            recovery.after_post(ws.path, before, cleared_kind="register")
        except recovery.AutosaveConflict as error:
            notice = f"Saved to the company file. The autosave was not updated: {error}"
        self._split_lines = None
        for field in (self.entry_description, self.entry_deposit, self.entry_withdrawal):
            field.blockSignals(True)
            field.clear()
            field.blockSignals(False)
        self.refresh()
        self.row_error.setText(notice)
        self.entry_description.setFocus()

    # --- unsaved drafts (crash recovery) --------------------------
    def draft(self):
        """Unsaved entry as plain data, or None when the entry row is blank."""
        description = self.entry_description.text()
        deposit = self.entry_deposit.text()
        withdrawal = self.entry_withdrawal.text()
        if not (description.strip() or deposit.strip() or withdrawal.strip() or self._split_lines):
            return None
        split = None
        if self._split_lines is not None:
            split = [[acct, str(value), memo] for acct, value, memo in self._split_lines]
        return {"account_id": self.account.currentData(), "date": self.entry_date.text(),
                "description": description, "transfer_id": self.entry_transfer.account_id(),
                "deposit": deposit, "withdrawal": withdrawal, "split": split}

    def load_draft(self, draft):
        if draft.get("account_id") is not None:
            self.select_account(draft["account_id"])
        for field, key in ((self.entry_date, "date"), (self.entry_description, "description"),
                           (self.entry_deposit, "deposit"), (self.entry_withdrawal, "withdrawal")):
            field.blockSignals(True)
            field.setText(draft.get(key) or "")
            field.blockSignals(False)
        index = self.entry_transfer.findData(draft.get("transfer_id"))
        self.entry_transfer.setCurrentIndex(max(index, 0))
        if draft.get("split"):
            self._split_lines = [(acct, Decimal(value), memo) for acct, value, memo in draft["split"]]
        self.row_error.setText("Restored unsaved entry. Check it, then press Enter to post.")
        self._autosave()

    def _autosave(self):
        ws = self.window.workspace
        if ws is None:
            return
        try:
            draft = self.draft()
            if draft is None:
                recovery.clear_draft(ws.path, "register")
            else:
                recovery.save_draft(ws.path, "register", draft)
        except recovery.AutosaveConflict as error:
            self.row_error.setText(str(error))

    def _open_split(self):
        account_id = self.account.currentData()
        if account_id is None:
            return
        dialog = SplitDialog(self._accounts(), account_id, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._split_lines = dialog.lines()
        self.row_error.setText(f"{len(self._split_lines)} split lines attached; press Enter to post.")

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()


def open_register(window, account_id=None):
    """Open (or reuse) the register tab for one account."""
    for index in range(window.tabs.count()):
        page = window.tabs.widget(index)
        if isinstance(page, RegisterPage) and account_id in (None, page.account.currentData()):
            window.tabs.setCurrentIndex(index)
            return page
    page = RegisterPage(window, account_id)
    page.setObjectName("transactions")
    window.tabs.addTab(page, "Register")
    window.tabs.setCurrentWidget(page)
    return page

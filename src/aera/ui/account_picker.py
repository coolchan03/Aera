"""One account chooser for every entry form: type to search, and add a new account without leaving the form.
Inactive and group accounts are never listed."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QCompleter

from aera.ui import entry_service

NEW = "+ Add new account..."


class AccountPicker(QComboBox):
    def __init__(self, window, placeholder="Choose an account"):
        super().__init__()
        self.window_ref = window
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setFocusPolicy(Qt.StrongFocus)
        self.lineEdit().setPlaceholderText(placeholder)
        self.completer().setCompletionMode(QCompleter.PopupCompletion)
        self.completer().setFilterMode(Qt.MatchContains)
        self.completer().setCaseSensitivity(Qt.CaseInsensitive)
        self.setMinimumContentsLength(18)
        self.activated.connect(self._picked)
        self.lineEdit().editingFinished.connect(self._settle)
        self._last = -1

    def wheelEvent(self, event):
        # Scrolling a table must not change the account under the pointer.
        self.view().isVisible() and super().wheelEvent(event) or event.ignore()

    def fill(self, selected=None, *, exclude=()):
        """List the accounts that can be chosen. An unknown or inactive selection leaves the box empty."""
        blocked = self.blockSignals(True)
        self.clear()
        for identity, name, _kind in entry_service.accounts(self.window_ref.workspace):
            if identity not in exclude:
                self.addItem(name, identity)
        self.addItem(NEW, NEW)
        self._last = self.findData(selected) if selected else -1
        self.setCurrentIndex(self._last)
        self.blockSignals(blocked)

    def account_id(self):
        value = self.currentData()
        return None if value == NEW else value

    def _settle(self):
        """Typed text that names no account goes back to the last choice, so text and choice never differ."""
        index = self.findText(self.currentText().strip(), Qt.MatchFixedString)
        if index < 0 or self.itemData(index) == NEW:
            self.setCurrentIndex(self._last)
            if self._last < 0:
                self.clearEditText()
        elif index != self.currentIndex():
            self.setCurrentIndex(index)
            self._last = index

    def _picked(self, index):
        if self.itemData(index) != NEW:
            self._last = index
            return
        from aera.ui.shell import add_account
        created = add_account(self.window_ref, self)
        if created is None:
            self.setCurrentIndex(self._last)
            return
        self.fill()
        self._last = self.findData(created)
        self.setCurrentIndex(self._last)
        self.activated.emit(self._last)

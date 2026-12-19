"""Attachments screen: source documents saved inside the company file per transaction.

The page lists saved postings with their attachments. Add reads a file and stores its bytes in the
company file's "attachments" record group; save-as and remove work on the verified saved bytes.
The demo company stores attachments in its own demo file and stays labelled [DEMO].
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from aera.attachments import AttachmentError
from aera.ui import services

STATUS = ("Attachments are saved inside this company file. Each file is checked by SHA-256 when it is "
          "read. No file is uploaded or linked.")
COLUMNS = ("Date", "Description", "Transaction id", "Attachments")
NONE = "none"


class AttachmentsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Documents: attachments per transaction</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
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
        for label, handler in (("Add attachment...", self._on_add),
                               ("Save attachment as...", self._on_save),
                               ("Remove attachment", self._on_remove)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
        row = QHBoxLayout()
        for button in self.buttons.values():
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self._attachments = {}
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        self.table.setRowCount(0)
        self._attachments = {}
        if ws is None:
            self.notice.setText("No company is open. Open or create a company to see its transactions.")
            return
        prefix = "[DEMO] " if ws.demo else ""
        self.status.setText(prefix + STATUS)
        postings = services.read_postings_for(ws)
        try:
            self._attachments = services.list_attachments(ws)
        except AttachmentError as error:
            self.notice.setText(f"Attachments not available: {error}")
            self._attachments = {}
        self.notice.setText("" if postings else "No saved transactions yet.")
        for posting in postings:
            index = self.table.rowCount()
            self.table.insertRow(index)
            entries = self._attachments.get(posting["command_id"], ())
            names = ", ".join(f"{e['file_name']} ({e['size']} bytes)" for e in entries) or NONE
            values = (posting["posted_on"], posting["description"], posting["command_id"], names)
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.UserRole, posting["command_id"])
                self.table.setItem(index, column, item)
        self.table.resizeColumnsToContents()

    def _selected_transaction(self):
        row = self.table.currentRow()
        if row < 0:
            raise AttachmentError("Select a transaction first. Nothing was changed.")
        return self.table.item(row, 0).data(Qt.UserRole)

    def _pick_attachment(self, transaction_id):
        entries = self._attachments.get(transaction_id, ())
        if not entries:
            raise AttachmentError("This transaction has no attachments. Nothing was changed.")
        labels = [f"{e['file_name']} ({e['size']} bytes, {e['attachment_id'][:8]})" for e in entries]
        picked, ok = QInputDialog.getItem(self, "Attachments", "Attachment:", labels, 0, False)
        if not ok:
            return None
        return entries[labels.index(picked)]["attachment_id"]

    def do_add(self, transaction_id, file_name, data):
        """Save bytes as an attachment on a transaction. Refusals are shown and nothing is saved."""
        try:
            metadata = services.add_attachment(self.window.workspace, transaction_id, file_name, data)
        except (AttachmentError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Attachment not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Attachment saved in the company file: {metadata['file_name']} "
                            f"({metadata['size']} bytes, SHA-256 {metadata['sha256'][:12]}...).")
        return metadata

    def do_save(self, transaction_id, attachment_id, destination):
        """Write the verified bytes of one attachment to destination."""
        try:
            data = services.attachment_data(self.window.workspace, transaction_id, attachment_id)
            Path(destination).write_bytes(data)
        except (AttachmentError, OSError, ValueError) as error:
            self.notice.setText(f"Attachment not saved to a file: {error}")
            return False
        self.notice.setText(f"Attachment written to {destination} ({len(data)} bytes, SHA-256 checked).")
        return True

    def do_remove(self, transaction_id, attachment_id):
        """Remove one attachment from the company file."""
        try:
            metadata = services.remove_attachment(self.window.workspace, transaction_id, attachment_id)
        except (AttachmentError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Attachment not removed: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Attachment removed: {metadata['file_name']}.")
        return metadata

    def _on_add(self):
        try:
            ws = self.window.workspace
            if ws is None:
                raise AttachmentError("No company is open. Nothing was saved.")
            transaction_id = self._selected_transaction()
            path, _ = QFileDialog.getOpenFileName(self, "Add attachment", "", "All files (*)")
            if not path:
                return
            try:
                data = Path(path).read_bytes()
            except OSError as error:
                raise AttachmentError(f"Could not read the file: {error}. Nothing was saved.") from None
            self.do_add(transaction_id, Path(path).name, data)
        except AttachmentError as error:
            self.notice.setText(str(error))

    def _on_save(self):
        try:
            transaction_id = self._selected_transaction()
            attachment_id = self._pick_attachment(transaction_id)
            if attachment_id is None:
                return
            entry = next(e for e in self._attachments[transaction_id] if e["attachment_id"] == attachment_id)
            destination, _ = QFileDialog.getSaveFileName(self, "Save attachment as", entry["file_name"],
                                                         "All files (*)")
            if not destination:
                return
            self.do_save(transaction_id, attachment_id, destination)
        except AttachmentError as error:
            self.notice.setText(str(error))

    def _on_remove(self):
        try:
            transaction_id = self._selected_transaction()
            attachment_id = self._pick_attachment(transaction_id)
            if attachment_id is None:
                return
            entry = next(e for e in self._attachments[transaction_id] if e["attachment_id"] == attachment_id)
            answer = QMessageBox.question(self, "Remove attachment",
                                          f"Remove {entry['file_name']} from the company file?")
            if answer != QMessageBox.Yes:
                return
            self.do_remove(transaction_id, attachment_id)
        except AttachmentError as error:
            self.notice.setText(str(error))

"""Attachments screen: source documents per transaction, saved in the company file.

Each attachment's bytes, SHA-256 and size are kept in the records group "attachments". Reading
re-verifies the hash. Files are never picked up automatically; the user chooses each file.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from aera.ui import services

STATUS = "Attachments are saved in the company file (records group \"attachments\"). Content hashes are verified on read."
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
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        buttons = QHBoxLayout()
        for label, handler in (("Add attachment...", self.add_attachment),
                               ("Save attachment...", self.save_attachment),
                               ("Delete attachment", self.delete_attachment),
                               ("Statement pages...", self.open_statement_pages),
                               ("Read receipt...", self.read_receipt_requested)):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, h=handler: h())
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _selected_posting(self):
        row = self.table.currentRow()
        if row < 0 or self.workspace is None:
            return None
        return self._postings[row] if row < len(self._postings) else None

    def refresh(self):
        ws = self.workspace
        self.table.setRowCount(0)
        self._postings = []
        if ws is None:
            self.notice.setText("No company is open. Open or create a company to see its transactions.")
            return
        prefix = "[DEMO] " if ws.demo else ""
        postings = services.read_postings_for(ws)
        self._postings = postings
        self.status.setText(prefix + STATUS)
        self.notice.setText("" if postings else "No saved transactions yet.")
        attachments = services.list_attachments(ws)
        counts = {}
        for item in attachments:
            counts[item["transaction_id"]] = counts.get(item["transaction_id"], 0) + 1
        for posting in postings:
            index = self.table.rowCount()
            self.table.insertRow(index)
            count = counts.get(posting["command_id"], 0)
            values = (posting["posted_on"], posting["description"], posting["command_id"],
                      f"{count} attached" if count else NONE)
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()

    def add_attachment(self):
        if self.workspace is None:
            QMessageBox.information(self, "Attachments", "No company is open.")
            return
        posting = self._selected_posting()
        if posting is None:
            QMessageBox.information(self, "Attachments", "Select a transaction row first.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose attachment")
        if not path:
            return
        from pathlib import Path
        file_path = Path(path)
        try:
            services.add_attachment(self.workspace, posting["command_id"], file_path.name,
                                    file_path.read_bytes(), added_by="aera-desktop-ui")
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Attachments", str(error))
            return
        self.refresh()

    def statement_sources(self):
        """Saved statement lines and attachments that can be opened in the statement page viewer.

        A line from an imported PDF statement names its kept statement file and the page it came from. Other saved
        PDF or picture attachments are listed at page 1.
        """
        ws = self.workspace
        if ws is None:
            return []
        from aera.bank_review import read_book
        from aera.storage import CompanyStore
        attachments = {item["attachment_id"]: item for item in services.list_attachments(ws)}
        imports = services.list_bank_imports(ws) or []
        book = read_book(CompanyStore(ws.path))
        lines = {} if book is None else {line.provider_id: line for line in book.lines}
        sources = []
        for record in imports:
            if not isinstance(record, dict) or record.get("format") != "pdf":
                continue
            kept = [attachments[a["attachment_id"]] for a in attachments.values()
                    if a.get("transaction_id") == f"bank-import:{record.get('import_id', '')}"]
            found_for_import = 0
            for provider_id in record.get("provider_ids") or ():
                line = lines.get(provider_id)
                if line is None:
                    continue
                try:
                    source = services.bank_line_source(ws, provider_id) or {}
                except (ValueError, OSError):
                    source = {}
                kept_item = attachments.get(source.get("attachment_id", ""))
                if kept_item is None:
                    continue
                page = int(source.get("page") or 1)
                sources.append({
                    "label": (f"Statement line: {line.date} | {line.description} | {format(line.amount, 'f')} | "
                              f"page {page} | {line.status}"),
                    "attachment_id": kept_item["attachment_id"], "file_name": kept_item["file_name"],
                    "page": page, "provider_id": line.provider_id,
                    "line": {"date": line.date, "description": line.description,
                             "amount": format(line.amount, "f")}})
                found_for_import += 1
            if not found_for_import:
                for kept_item in kept:
                    sources.append({
                        "label": f"Statement: {kept_item['file_name']} | page 1",
                        "attachment_id": kept_item["attachment_id"], "file_name": kept_item["file_name"],
                        "page": 1, "provider_id": "", "line": None})
        for attachment in attachments.values():
            if str(attachment.get("transaction_id", "")).startswith("bank-import:"):
                continue
            name = str(attachment.get("file_name", ""))
            if not name.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")):
                continue
            sources.append({
                "label": f"Attachment: {name} ({attachment.get('transaction_id', '')})",
                "attachment_id": attachment["attachment_id"], "file_name": name, "page": 1,
                "provider_id": "", "line": None})
        return sources

    def open_statement_pages(self):
        """Choose a saved statement line or attachment and open its page. Review only: nothing is posted."""
        if self.workspace is None:
            QMessageBox.information(self, "Statement pages", "No company is open.")
            return None
        sources = self.statement_sources()
        if not sources:
            self.notice.setText("No statement pages are saved yet. Import a PDF statement on the Bank review page, "
                                "or attach a PDF or picture to a transaction.")
            return None
        labels = [source["label"] for source in sources]
        chosen, ok = QInputDialog.getItem(self, "Open a statement page", "Statement line or attachment:", labels,
                                          0, False)
        if not ok:
            return None
        source = sources[labels.index(chosen)] if chosen in labels else None
        if source is None:
            return None
        return self.open_statement_source(source)

    def open_statement_source(self, source):
        """Open one entry from statement_sources() in the viewer dialog. Raises nothing for a bad file; it shows
        the reason in the viewer instead."""
        try:
            record, data = services.read_attachment(self.workspace, source["attachment_id"])
        except (ValueError, OSError) as error:
            self.notice.setText(f"Not opened: {error}")
            return None
        from aera.ui.statement_viewer import StatementViewerDialog
        dialog = StatementViewerDialog(self, data=data, file_name=record["file_name"], page=source.get("page", 1),
                                       provider_id=source.get("provider_id", ""), line=source.get("line"))
        self.last_statement_dialog = dialog
        self.notice.setText(f"Opened {record['file_name']}, page {source.get('page', 1)}. This window does not post.")
        dialog.exec()
        return dialog

    def read_receipt_requested(self, path=None):
        """Read a receipt picture or PDF and show the proposed vendor, date and total. Nothing is saved."""
        from pathlib import Path
        from aera.ocr import OcrError
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Read receipt", "",
                                                  "Receipts (*.png *.jpg *.jpeg *.tif *.tiff *.pdf);;All files (*)")
            if not path:
                return None
        try:
            fields = services.read_receipt(Path(path).read_bytes(), Path(path).name)
        except (OcrError, OSError) as error:
            self.notice.setText(str(error))
            return None
        self.notice.setText(f"Vendor: {fields['vendor'] or 'not found'}. Date: {fields['date'] or 'not found'}. "
                            f"Total: {fields['total'] or 'not found'}. How sure: {fields['confidence']:.0%}. "
                            + " ".join(fields["notes"]) + " Check each field before you use it.")
        return fields

    def save_attachment(self):
        if self.workspace is None:
            QMessageBox.information(self, "Attachments", "No company is open.")
            return
        posting = self._selected_posting()
        if posting is None:
            QMessageBox.information(self, "Attachments", "Select a transaction row first.")
            return
        items = services.list_attachments(self.workspace, posting["command_id"])
        if not items:
            QMessageBox.information(self, "Attachments", "This transaction has no attachments.")
            return
        labels = [f"{a['attachment_id']}: {a['file_name']}" for a in items]
        chosen, ok = QInputDialog.getItem(self, "Save attachment", "Attachment:", labels, 0, False)
        if not ok:
            return
        attachment_id = chosen.split(":", 1)[0].strip()
        try:
            record, data = services.read_attachment(self.workspace, attachment_id)
        except ValueError as error:
            QMessageBox.warning(self, "Attachments", str(error))
            return
        target, _ = QFileDialog.getSaveFileName(self, "Save attachment as", record["file_name"])
        if not target:
            return
        from pathlib import Path
        Path(target).write_bytes(data)
        self.notice.setText(f"Saved {record['file_name']} ({record['size']} bytes).")

    def delete_attachment(self):
        if self.workspace is None:
            QMessageBox.information(self, "Attachments", "No company is open.")
            return
        posting = self._selected_posting()
        if posting is None:
            QMessageBox.information(self, "Attachments", "Select a transaction row first.")
            return
        items = services.list_attachments(self.workspace, posting["command_id"])
        if not items:
            QMessageBox.information(self, "Attachments", "This transaction has no attachments.")
            return
        labels = [f"{a['attachment_id']}: {a['file_name']}" for a in items]
        chosen, ok = QInputDialog.getItem(self, "Delete attachment", "Attachment:", labels, 0, False)
        if not ok:
            return
        try:
            services.delete_attachment(self.workspace, chosen.split(":", 1)[0].strip())
        except ValueError as error:
            QMessageBox.warning(self, "Attachments", str(error))
            return
        self.refresh()

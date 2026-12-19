"""Export and import data screen: IIF export, and customer/vendor list CSV export and import.

IIF text comes from aera.iif_export (saved chart, parties and postings). CSV list files come from
aera.list_transfer and are validated before any save. The demo company works in its own file and
stays labelled [DEMO].
"""
from pathlib import Path

from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget)

from aera import iif_export, list_transfer
from aera.iif_export import TransferError
from aera.list_transfer import TransferError as ListTransferError
from aera.storage import CompanyStore

STATUS = ("Exports are written from the company file; imports add new customer or vendor records and "
          "refuse duplicates. Nothing is uploaded.")
FILTERS = {"customers": "CSV files (*.csv)", "vendors": "CSV files (*.csv)"}
CSV_FILTER = "CSV files (*.csv)"
IIF_FILTER = "IIF files (*.iif)"


class DataTransferPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("Export and import data")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}
        row = QHBoxLayout()
        for label, handler in (("Export IIF...", self._on_export_iif),
                               ("Export customers CSV...", lambda: self._on_export_csv("customers")),
                               ("Export vendors CSV...", lambda: self._on_export_csv("vendors")),
                               ("Import customers CSV...", lambda: self._on_import_csv("customers")),
                               ("Import vendors CSV...", lambda: self._on_import_csv("vendors"))):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def _store(self):
        return CompanyStore(self.window.workspace.path)

    def refresh(self):
        ws = self.window.workspace
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Open a company or load the demo company.")
            for button in self.buttons.values():
                button.setEnabled(False)
            return
        for button in self.buttons.values():
            button.setEnabled(True)
        prefix = "[DEMO] " if ws.demo else ""
        self.status.setText(prefix + STATUS)

    def _require_company(self, message):
        if self.window.workspace is None:
            self.notice.setText(message)
            return False
        return True

    def do_export_iif(self, path):
        if not self._require_company("No company is open. Nothing was exported."):
            return None
        try:
            iif_export.write_iif(self._store(), path)
        except (TransferError, OSError) as error:
            self.notice.setText(f"IIF not exported: {error}")
            return None
        self.notice.setText(f"Exported IIF to {Path(path).name}.")
        return Path(path)

    def do_export_csv(self, kind, path):
        if kind not in FILTERS:
            self.notice.setText("Kind must be customers or vendors. Nothing was exported.")
            return None
        if not self._require_company("No company is open. Nothing was exported."):
            return None
        try:
            text = (list_transfer.customers_csv(self._store()) if kind == "customers"
                    else list_transfer.vendors_csv(self._store()))
            Path(path).write_text(text, encoding="utf-8", newline="\n")
        except (ListTransferError, OSError) as error:
            self.notice.setText(f"List not exported: {error}")
            return None
        self.notice.setText(f"Exported {kind} to {Path(path).name}.")
        return Path(path)

    def do_import_csv(self, kind, text):
        if kind not in FILTERS:
            self.notice.setText("Kind must be customers or vendors. Nothing was imported.")
            return None
        if not self._require_company("No company is open. Nothing was imported."):
            return None
        try:
            saved = list_transfer.import_parties_csv(self._store(), text, expected_kind=kind)
        except (ListTransferError, TransferError) as error:
            self.notice.setText(f"List not imported: {error}")
            return None
        self.notice.setText(f"Imported {len(saved)} {kind} record(s).")
        return saved

    # --- button handlers (dialogs only) -----------------------------------
    def _on_export_iif(self):
        if not self._require_company("No company is open. Nothing was exported."):
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export IIF", "aera-export.iif", IIF_FILTER)
        if path:
            self.do_export_iif(path)

    def _on_export_csv(self, kind):
        if not self._require_company("No company is open. Nothing was exported."):
            return
        path, _ = QFileDialog.getSaveFileName(self, f"Export {kind} CSV", f"aera-{kind}.csv", CSV_FILTER)
        if path:
            self.do_export_csv(kind, path)

    def _on_import_csv(self, kind):
        if not self._require_company("No company is open. Nothing was imported."):
            return
        path, _ = QFileDialog.getOpenFileName(self, f"Import {kind} CSV", "", CSV_FILTER)
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            self.notice.setText(f"List not imported: could not read the file: {error}")
            return
        self.do_import_csv(kind, text)

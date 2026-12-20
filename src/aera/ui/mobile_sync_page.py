"""Mobile sync screen: export a sync file for the Aera Mobile app and import the edited file.

The widget only lays out controls and shows notices. All reading, merging and posting is done by
aera.mobile_sync, which posts through the same service calls as the desktop screens.
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import mobile_sync
from aera.company_records import load_state
from aera.mobile_sync import MobileSyncConflict, MobileSyncError
from aera.storage import CompanyStore

STATUS = ("Sync with Aera Mobile: export a sync file, open it on the phone, then import the edited file. "
          "If both sides change the same transaction, the import is refused and nothing changes.")
COLUMNS = ("Transaction", "Date", "Description", "Splits")


class MobileSyncPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Mobile sync</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.export_button = QPushButton("Export sync file...")
        self.export_button.clicked.connect(self._on_export)
        self.import_button = QPushButton("Import sync file...")
        self.import_button.clicked.connect(self._on_import)
        row = QHBoxLayout()
        row.addWidget(self.export_button)
        row.addWidget(self.import_button)
        row.addStretch(1)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.summary)
        layout.addLayout(row)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _names(self):
        chart = load_state(self._store()).get("chart") or {}
        return {a["account_id"]: a["name"] for a in chart.get("accounts", [])}

    def refresh(self):
        self.table.setRowCount(0)
        self.summary.setText("")
        ws = self.workspace
        if ws is None:
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        store = self._store()
        try:
            status = mobile_sync.sync_status(store)
            snapshot = mobile_sync.build_snapshot(store, ws.service)
        except MobileSyncError as error:
            self.summary.setText(("[DEMO] " if ws.demo else "") + "Sync data is not available.")
            self.notice.setText(str(error))
            return
        names = self._names()
        lines = [f"Transactions: {len(snapshot['transactions'])}. Accounts: {len(snapshot['accounts'])}. "
                 f"Invoices: {len(snapshot['invoices'])}. Bills: {len(snapshot['bills'])}. "
                 f"Pay runs: {len(snapshot['payroll'])}."]
        if status["revisions"]:
            lines.append(f"Saved exports: {len(status['revisions'])} (latest revision {status['revisions'][-1]}).")
        last = status["last_import"]
        if last is None:
            lines.append("Last import: none yet.")
        elif last.get("ok"):
            lines.append(f"Last import: {last.get('at', '')} (base {last.get('base_revision', '')}): "
                         f"posted {last.get('posted', 0)}, updated {last.get('updated', 0)}, "
                         f"deleted {last.get('deleted', 0)}, already applied {last.get('skipped', 0)}.")
        else:
            lines.append(f"Last import failed: {last.get('at', '')}: {last.get('error', '')}")
        self.summary.setText(("[DEMO] " if ws.demo else "") + "\n".join(lines))
        for txn in snapshot["transactions"]:
            index = self.table.rowCount()
            self.table.insertRow(index)
            split_text = "; ".join(
                f"{names.get(s['account_id']) or s['account_id']} {s['amount']}" for s in txn["splits"])
            for column, value in enumerate((txn["id"], txn["date"], txn["description"], split_text)):
                self.table.setItem(index, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()

    def do_export(self, path):
        """Write a sync file to path. Returns the pack on success, or None with a notice."""
        ws = self.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was exported.")
            return None
        try:
            pack = mobile_sync.export_pack(self._store(), service=ws.service)
            text = mobile_sync.pack_to_json(pack)
            target = Path(path)
            target.write_text(text, encoding="utf-8")
        except (MobileSyncError, OSError) as error:
            self.notice.setText(f"Sync file not exported: {error}")
            return None
        self.notice.setText(
            f"Sync file exported ({len(pack['transactions'])} transaction(s), revision {pack['revision']}). "
            "Open it in Aera Mobile, then import the file the app saves.")
        self.refresh()
        return pack

    def do_import(self, path):
        """Import the edited sync file at path. Returns the summary, or None with a notice."""
        ws = self.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was imported.")
            return None
        if ws.demo:
            self.notice.setText("[DEMO] Demo companies cannot import mobile changes. Nothing was changed.")
            return None
        try:
            text = Path(path).read_text(encoding="utf-8")
            result = mobile_sync.import_pack(self._store(), text, service=ws.service)
        except MobileSyncConflict as error:
            self.notice.setText(str(error))
            self.refresh()
            return None
        except (MobileSyncError, OSError, UnicodeError) as error:
            self.notice.setText(f"Sync file not imported: {error}")
            return None
        parts = [f"posted {len(result['posted'])}", f"updated {len(result['updated'])}",
                 f"deleted {len(result['deleted'])}"]
        if result["skipped"]:
            parts.append(f"already applied {len(result['skipped'])}")
        if result["kept_desktop"]:
            parts.append(f"desktop changes kept {len(result['kept_desktop'])}")
        self.notice.setText("Sync file imported: " + ", ".join(parts) + ". Changes are in the audit history.")
        self.refresh()
        return result

    def _on_export(self):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was exported.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export mobile sync file", "aera-mobile-sync.json",
                                                    "Sync file (*.json)")
        if path:
            self.do_export(path)

    def _on_import(self):
        if self.workspace is None:
            self.notice.setText("No company is open. Nothing was imported.")
            return
        path, _filter = QFileDialog.getOpenFileName(self, "Import mobile sync file", "",
                                                    "Sync file (*.json)")
        if path:
            self.do_import(path)

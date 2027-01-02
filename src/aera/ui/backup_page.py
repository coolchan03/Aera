"""Backup and restore screen: create a verified backup of the open company, list backups, and restore
one to a new file. Restores never overwrite: an existing destination is refused. Work is done by
aera.ui.services over aera.backup; this widget only lays out the controls and the notice.
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.backup import BackupError
from aera.ui import services

COLUMNS = ("Created (UTC)", "Verified", "Company revision", "Backup folder", "Problem")
NO_COMPANY = "No company is open. Open or create a company before backing up."
NO_BACKUPS = "No backups yet. Create one to start the list."


class BackupPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Backup and restore</h2>")
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.live_note = QLabel()
        self.live_note.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.backup_button = QPushButton("Create backup now")
        self.backup_button.clicked.connect(self.create_backup)
        self.restore_button = QPushButton("Restore selected to new file...")
        self.restore_button.clicked.connect(self.restore_selected)
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        self.closed_button = QPushButton("Back up while Aera is closed...")
        self.closed_button.clicked.connect(lambda _c=False: self.closed_requested())
        actions = QHBoxLayout()
        actions.addWidget(self.backup_button)
        actions.addWidget(self.restore_button)
        actions.addWidget(self.closed_button)
        actions.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.live_note)
        layout.addLayout(actions)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def closed_requested(self, turn_on=None, hour=2, run=None):
        """Add or take off this company from the daily job that backs up while Aera is closed. turn_on, hour and
        run are given by tests instead of the question and the system scheduler."""
        import subprocess
        from aera import backup_task, encryption
        from aera.backup_schedule import read_schedule
        from aera.storage import CompanyStore
        workspace = self.window.workspace
        if workspace is None:
            self.notice.setText("No company is open.")
            return None
        path = str(workspace.path)
        on = path in [str(p) for p in backup_task.listed(self.window.config_folder)]
        if turn_on is None:
            from PySide6.QtWidgets import QInputDialog, QMessageBox
            if on:
                turn_on = QMessageBox.question(self, "Backups while Aera is closed",
                                               "This company is backed up while Aera is closed. Stop that?") \
                    != QMessageBox.Yes
            else:
                hour, ok = QInputDialog.getInt(self, "Backups while Aera is closed",
                                               "Check each day at this hour (0 to 23) whether a backup is due:", 2, 0, 23)
                if not ok:
                    return None
                turn_on = True
        try:
            if turn_on:
                if not (read_schedule(CompanyStore(workspace.path)) or {}).get("external_folder"):
                    raise backup_task.TaskError("Save a backup schedule with an outside folder first.")
                if encryption.is_encrypted(workspace.path):
                    raise backup_task.TaskError("This company has a password, so it can only be backed up while "
                                                "Aera is open.")
                backup_task.install(self.window.config_folder, path, hour, run=run or subprocess.run)
                self.notice.setText(f"Each day at {hour:02d}:00 the computer checks whether this company's backup "
                                    "is due and takes it, even when Aera is closed.")
            else:
                backup_task.remove(self.window.config_folder, path, run=run or subprocess.run)
                self.notice.setText("This company is no longer backed up while Aera is closed.")
        except (backup_task.TaskError, OSError) as error:
            self.notice.setText(str(error))
            return None
        return turn_on

    def _root(self):
        return services.backup_root(self.window.config_folder)

    def refresh(self):
        ws = self.window.workspace
        self.backup_button.setEnabled(ws is not None)
        if ws is None:
            self.status.setText(NO_COMPANY)
            self.live_note.setText("")
        else:
            prefix = "[DEMO] " if ws.demo else ""
            self.status.setText(f"{prefix}Live file: {ws.path}. Backups are kept under {self._root()}.")
            self.live_note.setText("Restore writes a new file. It never replaces the live company file.")
        self.table.setRowCount(0)
        entries = services.list_backups(self._root())
        if not entries and ws is not None:
            self.notice.setText(NO_BACKUPS)
        for entry in entries:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = (entry["created_at"], "yes" if entry["verified"] else "NO",
                      "" if entry["generation"] is None else entry["generation"],
                      entry["folder"], entry["error"])
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.UserRole, entry["folder"])
                self.table.setItem(index, column, item)
        self.table.resizeColumnsToContents()

    def _selected_folder(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.table.item(rows[0].row(), 0).data(Qt.UserRole)

    def create_backup(self):
        try:
            result = services.create_backup(self.window.workspace, self._root())
        except (BackupError, OSError, ValueError) as error:
            self.notice.setText(f"Backup not created: {error}")
            return
        self.notice.setText(f"Backup created and verified: {result['folder']}")
        self.refresh()

    def restore_selected(self):
        folder = self._selected_folder()
        if folder is None:
            self.notice.setText("Select a backup in the list first.")
            return
        ws = self.window.workspace
        start = str(Path(ws.path).parent if ws is not None else self.window.config_folder)
        destination, _ = QFileDialog.getSaveFileName(self, "Restore backup to a new file", start,
                                                     "Aera company (*.aera)")
        if not destination:
            return
        try:
            result = services.restore_backup_to(folder, destination)
        except (BackupError, OSError, ValueError) as error:
            self.notice.setText(f"Not restored: {error}")
            return
        self.notice.setText(f"Restored to a new file: {result['path']} (revision {result['generation']}). "
                            "Open it from File > Open company to check it.")

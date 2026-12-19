"""Backup and restore screen: create a verified backup of the open company, list backups, and restore
one to a new file. Restores never overwrite: an existing destination is refused. Work is done by
aera.ui.services over aera.backup; this widget only lays out the controls and the notice.
"""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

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
        self.auto_backup = QCheckBox("Back up automatically when a real company is opened")
        self.auto_backup.setChecked(self.window.settings.auto_backup)
        self.backup_keep = QSpinBox()
        self.backup_keep.setRange(1, 100)
        self.backup_keep.setValue(self.window.settings.backup_keep)
        self.backup_folder = QLineEdit(self.window.settings.backup_folder)
        self.backup_folder.setPlaceholderText("Empty: backups folder beside the app settings")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.choose_backup_folder)
        self.save_settings_button = QPushButton("Save backup settings")
        self.save_settings_button.clicked.connect(self.save_backup_settings)
        self.notice = QLabel()
        self.notice.setWordWrap(True)

        actions = QHBoxLayout()
        actions.addWidget(self.backup_button)
        actions.addWidget(self.restore_button)
        actions.addStretch(1)
        settings_row = QHBoxLayout()
        settings_row.addWidget(QLabel("Keep last"))
        settings_row.addWidget(self.backup_keep)
        settings_row.addWidget(QLabel("backups in"))
        settings_row.addWidget(self.backup_folder)
        settings_row.addWidget(browse)
        settings_row.addWidget(self.save_settings_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.live_note)
        layout.addLayout(actions)
        layout.addWidget(self.auto_backup)
        layout.addLayout(settings_row)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def _root(self):
        return services.backup_root(self.window.config_folder, self.window.settings.backup_folder)

    def choose_backup_folder(self):
        start = self.backup_folder.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Backup folder", start)
        if chosen:
            self.backup_folder.setText(chosen)

    def save_backup_settings(self):
        folder = self.backup_folder.text().strip()
        if folder and not Path(folder).is_dir():
            self.notice.setText("Backup folder does not exist. Backup settings were not saved.")
            return False
        try:
            updated = replace(self.window.settings, auto_backup=self.auto_backup.isChecked(),
                              backup_keep=self.backup_keep.value(), backup_folder=folder)
        except ValueError as error:
            self.notice.setText(f"Backup settings were not saved: {error}")
            return False
        self.window._save(updated)
        self.refresh()
        self.notice.setText("Backup settings saved.")
        return True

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
            result = services.create_backup(self.window.workspace, self._root(),
                                            keep=self.window.settings.backup_keep)
        except (BackupError, OSError, ValueError) as error:
            self.notice.setText(f"Backup not created: {error}")
            return
        pruned = len(result.get("pruned", ()))
        self.notice.setText(f"Backup created and verified: {result['folder']}" +
                            (f" Old backups removed by rotation: {pruned}." if pruned else ""))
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

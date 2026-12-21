"""Settings screen: theme, accent colour, default company folder and the recent-companies list.

Values are validated by the Settings model and saved to the user config folder by the window.
Nothing here touches a company file.
"""
from dataclasses import replace
from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QVBoxLayout, QWidget)

from aera.ui.settings import SettingsError


class SettingsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        current = window.settings
        self._accent = current.accent
        self._recent = list(current.recent_companies)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Settings</h2>"))
        layout.addWidget(QLabel("Stored in the user settings folder. Company files are not changed."))

        self.theme = QComboBox()
        for label, value in (("System", "system"), ("Light", "light"), ("Dark", "dark")):
            self.theme.addItem(label, value)
        self.theme.setCurrentIndex(max(self.theme.findData(current.theme), 0))
        layout.addWidget(QLabel("Theme"))
        layout.addWidget(self.theme)

        self.accent_button = QPushButton()
        self.accent_button.clicked.connect(self.choose_accent)
        self._show_accent()
        layout.addWidget(QLabel("Accent colour"))
        layout.addWidget(self.accent_button)

        self.folder = QLineEdit(current.default_folder)
        self.folder.setPlaceholderText("Home folder when empty")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.choose_folder)
        row = QHBoxLayout()
        row.addWidget(self.folder)
        row.addWidget(browse)
        layout.addWidget(QLabel("Default company folder"))
        layout.addLayout(row)

        self.recent = QListWidget()
        self.recent.addItems(self._recent)
        clear = QPushButton("Clear recent companies")
        clear.clicked.connect(self.clear_recent)
        layout.addWidget(QLabel("Recent companies"))
        layout.addWidget(self.recent)
        layout.addWidget(clear)

        save = QPushButton("Save settings")
        save.setProperty("primary", True)
        save.clicked.connect(self.save)
        layout.addWidget(save)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        layout.addStretch(1)

    def _show_accent(self):
        self.accent_button.setText(f"Accent: {self._accent}")

    def choose_accent(self):
        colour = QColorDialog.getColor(QColor(self._accent), self, "Accent colour")
        if colour.isValid():
            self._accent = colour.name()
            self._show_accent()

    def choose_folder(self):
        start = self.folder.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Default company folder", start)
        if chosen:
            self.folder.setText(chosen)

    def clear_recent(self):
        self._recent = []
        self.recent.clear()

    def save(self):
        folder = self.folder.text().strip()
        if folder and not Path(folder).is_dir():
            self.notice.setText("Default company folder does not exist. Settings were not saved.")
            return
        try:
            updated = replace(self.window.settings, theme=self.theme.currentData(), accent=self._accent,
                              default_folder=folder, recent_companies=tuple(self._recent))
        except SettingsError as error:
            self.notice.setText(f"Settings were not saved: {error}")
            return
        self.window.apply_settings(updated)
        self.notice.setText("Settings saved.")

"""Settings screen: grouped preferences for this computer, plus company-file security orientation.

Machine-local preferences (appearance, default folder, recent companies) are validated by the Settings
model and saved to the user config folder by the window. Nothing here changes a company file: roles,
passwords and encryption belong to the company and are managed on the Company page.
"""
from dataclasses import replace
from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QVBoxLayout, QWidget)

from aera import __version__, encryption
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
        layout.addWidget(QLabel("Preferences are stored on this computer. Company files are not changed here."))

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter settings (for example: theme, folder, encryption)")
        self.filter.setClearButtonEnabled(True)
        self.filter.setAccessibleName("Filter settings")
        self.filter.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter)

        # Appearance is saved on this computer.
        self.appearance_box = QGroupBox("Appearance (this computer)")
        appearance = QVBoxLayout(self.appearance_box)
        self.theme = QComboBox()
        for label, value in (("System", "system"), ("Light", "light"), ("Dark", "dark")):
            self.theme.addItem(label, value)
        self.theme.setCurrentIndex(max(self.theme.findData(current.theme), 0))
        self.theme.setAccessibleName("Theme")
        appearance.addWidget(QLabel("Theme"))
        appearance.addWidget(self.theme)
        self.accent_button = QPushButton()
        self.accent_button.setAccessibleName("Accent colour")
        self.accent_button.clicked.connect(self.choose_accent)
        self._show_accent()
        appearance.addWidget(QLabel("Accent colour"))
        appearance.addWidget(self.accent_button)
        layout.addWidget(self.appearance_box)

        # Folder and recent companies are saved on this computer.
        self.files_box = QGroupBox("Files and folders (this computer)")
        files = QVBoxLayout(self.files_box)
        self.folder = QLineEdit(current.default_folder)
        self.folder.setPlaceholderText("Home folder when empty")
        self.folder.setAccessibleName("Default company folder")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.choose_folder)
        row = QHBoxLayout()
        row.addWidget(self.folder)
        row.addWidget(browse)
        files.addWidget(QLabel("Default company folder"))
        files.addLayout(row)
        self.recent = QListWidget()
        self.recent.addItems(self._recent)
        self.recent.setAccessibleName("Recent companies")
        clear = QPushButton("Clear recent companies")
        clear.clicked.connect(self.clear_recent)
        files.addWidget(QLabel("Recent companies"))
        files.addWidget(self.recent)
        files.addWidget(clear)
        layout.addWidget(self.files_box)

        # Security and access are company-file settings; this panel only reports them.
        self.security_box = QGroupBox("Company, security and access (company file)")
        security_layout = QVBoxLayout(self.security_box)
        self.security_state = QLabel()
        self.security_state.setWordWrap(True)
        self.security_state.setAccessibleName("Company file security state")
        security_layout.addWidget(self.security_state)
        info = QLabel("User roles, passwords and company-file encryption belong to the open company. "
                      "Use the Company page to change them; settings here never change a company file.")
        info.setWordWrap(True)
        info.setObjectName("version-scope-notice")
        security_layout.addWidget(info)
        open_company = QPushButton("Open company page")
        open_company.clicked.connect(lambda _c=False: self.window.open_page("company"))
        security_layout.addWidget(open_company, 0)
        layout.addWidget(self.security_box)

        # About and diagnostics.
        self.about_box = QGroupBox("About and diagnostics")
        about = QVBoxLayout(self.about_box)
        config = Path(window.config_folder) / "settings.json" if hasattr(window, "config_folder") else None
        self.about = QLabel(f"Aera {__version__}. " +
                            (f"Preferences file: {config}" if config else "Preferences are stored in the user settings folder."))
        self.about.setWordWrap(True)
        self.about.setObjectName("version-scope-notice")
        about.addWidget(self.about)
        layout.addWidget(self.about_box)

        actions = QHBoxLayout()
        save = QPushButton("Save settings")
        save.setProperty("primary", True)
        save.clicked.connect(self.save)
        actions.addWidget(save)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setAccessibleName("Settings status")
        layout.addWidget(self.notice)
        layout.addStretch(1)

        self._groups = (
            (self.appearance_box, "appearance theme light dark accent colour"),
            (self.files_box, "files folders default company folder recent companies browse clear"),
            (self.security_box, "company security access encryption role roles password users plaintext"),
            (self.about_box, "about diagnostics version preferences settings file help"),
        )
        self.refresh()

    def refresh(self):
        ws = getattr(self.window, "workspace", None)
        if ws is None:
            self.security_state.setText("No company is open. Open a company to see its file encryption state.")
            return
        try:
            locked = encryption.is_encrypted(ws.path)
            state = "Encrypted (company password set)" if locked else "Plaintext on disk (not encrypted)"
            self.security_state.setText(f"{ws.name}: {state}. Roles and passwords are checked by the company service.")
        except Exception as error:
            self.security_state.setText(f"Company file security state is not available: {error}")

    def _apply_filter(self, text=None):
        needle = (self.filter.text() if text is None else text).strip().lower()
        for box, keywords in self._groups:
            box.setVisible(not needle or needle in (box.title() + " " + keywords).lower())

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

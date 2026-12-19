"""Settings screen: theme, accent colour, default company folder and the recent-companies list.

Values are validated by the Settings model and saved to the user config folder by the window.
Nothing here touches a company file.
"""
from dataclasses import replace
from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout, QWidget)

from aera import email_send
from aera.email_send import EmailError, EmailSettings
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
        self.theme.addItems(["light", "dark"])
        self.theme.setCurrentText(current.theme)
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

        email_box = QGroupBox("Email (SMTP)")
        email_form = QFormLayout(email_box)
        email = EmailSettings()
        try:
            email = email_send.load_email_settings(window.config_folder)
        except EmailError:
            pass  # a damaged email file is reported when email settings are saved
        self.email_host = QLineEdit(email.host)
        self.email_host.setPlaceholderText("e.g. smtp.example.com")
        self.email_port = QLineEdit(str(email.port))
        self.email_security = QComboBox()
        self.email_security.addItems(list(email_send.SECURITY))
        self.email_security.setCurrentText(email.security)
        self.email_username = QLineEdit(email.username)
        self.email_sender = QLineEdit(email.sender)
        self.email_sender.setPlaceholderText("sender address, e.g. billing@example.com")
        self.email_password = QLineEdit()
        self.email_password.setEchoMode(QLineEdit.Password)
        self.email_password.setPlaceholderText("left blank keeps the saved password; Windows only, else use "
                                               "AERA_SMTP_PASSWORD")
        email_form.addRow("SMTP host", self.email_host)
        email_form.addRow("Port", self.email_port)
        email_form.addRow("Security", self.email_security)
        email_form.addRow("Username", self.email_username)
        email_form.addRow("From address", self.email_sender)
        email_form.addRow("Password", self.email_password)
        self.email_notice = QLabel()
        self.email_notice.setWordWrap(True)
        layout.addWidget(email_box)
        layout.addWidget(self.email_notice)

        save = QPushButton("Save settings")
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
            updated = replace(self.window.settings, theme=self.theme.currentText(), accent=self._accent,
                              default_folder=folder, recent_companies=tuple(self._recent))
        except SettingsError as error:
            self.notice.setText(f"Settings were not saved: {error}")
            return
        self.window.apply_settings(updated)
        email_note = self._save_email()
        self.notice.setText("Settings saved." + (f" {email_note}" if email_note else ""))

    def _save_email(self):
        """Save the SMTP settings when any email field is filled. Never stores the password in email.json."""
        host = self.email_host.text().strip()
        username = self.email_username.text().strip()
        sender = self.email_sender.text().strip()
        password = self.email_password.text()
        if not (host or username or sender or password):
            self.email_notice.setText("")
            return ""
        try:
            port_text = self.email_port.text().strip()
            try:
                port = int(port_text)
            except ValueError:
                raise EmailError("SMTP port must be a whole number from 1 to 65535.") from None
            settings = EmailSettings(host=host, port=port, security=self.email_security.currentText(),
                                     username=username, sender=sender)
            email_send.save_email_settings(self.window.config_folder, settings)
        except EmailError as error:
            self.email_notice.setText(f"Email settings were not saved: {error}")
            return f"Email settings were not saved: {error}"
        note = "Email settings saved."
        if password:
            try:
                email_send.save_password(self.window.config_folder, password)
            except EmailError as error:
                self.email_notice.setText(f"Email settings saved. Password not saved: {error}")
                return f"Email settings saved. Password not saved: {error}"
            self.email_password.clear()
            note += " Password saved on this computer (protected)."
        self.email_notice.setText(note)
        return note

"""AI assistant: choose a model provider, ask for something, review and approve each proposed action.

The AI only proposes. Nothing changes until a person approves a row. Aera stays complete with no AI.
An API key entered here is stored in the separate owner-only credential file through aera.llm_client;
it never goes into the company file and is never shown again.
"""
import json
from urllib.parse import urlparse

from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from aera.llm_client import make_json_llm, provider_config
from aera.ui import ai_actions, services
from aera.ui.inventory_page import add_row, editable_table


PROVIDERS = (("Automatic (choose from the address)", "auto"),
             ("Ollama (local)", "ollama"),
             ("OpenAI-compatible gateway (Atlas, LM Studio, OpenRouter, OpenAI)", "openai"))


class AIPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.provider = QComboBox()
        for label, value in PROVIDERS:
            self.provider.addItem(label, value)
        self.provider.setAccessibleName("AI provider")
        self.url, self.model = QLineEdit(), QLineEdit()
        self.url.setAccessibleName("Model server address")
        self.model.setAccessibleName("Model name")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setAccessibleName("API key for the model server")
        self.api_key.setPlaceholderText("Leave blank to keep a saved key")
        self.key_status = QLabel()
        self.key_status.setWordWrap(True)
        self.key_status.setAccessibleName("API key storage status")
        self.request = QLineEdit()
        self.request.setAccessibleName("What you want done")
        self.request.setPlaceholderText("For example: categorise the new bank lines")
        self.table = editable_table(("Proposed action", "Why", "From", "Status"), "AI proposals")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setAccessibleName("AI assistant message")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>AI assistant</h2>"))
        note = QLabel("The AI only proposes. Nothing changes until you approve a row. A server on another "
                      "computer receives your account, customer, vendor and unmatched bank line names. "
                      "API keys are kept outside the company file.")
        note.setWordWrap(True)
        layout.addWidget(note)
        server = QHBoxLayout()
        caption = QLabel("Provider")
        caption.setBuddy(self.provider)
        server.addWidget(caption)
        server.addWidget(self.provider, 1)
        layout.addLayout(server)
        server = QHBoxLayout()
        for text, widget in (("Server", self.url), ("Model", self.model)):
            caption = QLabel(text)
            caption.setBuddy(widget)
            server.addWidget(caption)
            server.addWidget(widget)
        self._button(server, "Check server", self.check_server)
        layout.addLayout(server)
        key_row = QHBoxLayout()
        caption = QLabel("API key")
        caption.setBuddy(self.api_key)
        key_row.addWidget(caption)
        key_row.addWidget(self.api_key, 1)
        self._button(key_row, "Forget saved key", self.forget_key)
        layout.addLayout(key_row)
        layout.addWidget(self.key_status)
        asking = QHBoxLayout()
        asking.addWidget(self.request)
        self._button(asking, "Ask", self.ask)
        layout.addLayout(asking)
        layout.addWidget(self.table)
        actions = QHBoxLayout()
        self._button(actions, "Approve selected", self.approve_selected)
        self._button(actions, "Reject selected", self.reject_selected)
        self._button(actions, "Paste proposals...", self.paste_requested)
        actions.addStretch(1)
        layout.addLayout(actions)
        layout.addWidget(self.notice)
        self.refresh()

    def _button(self, layout, text, action):
        button = QPushButton(text)
        button.clicked.connect(lambda _c=False: action())
        layout.addWidget(button)

    def refresh(self):
        self.table.setRowCount(0)
        self._ids = []
        workspace = self.window.workspace
        if workspace is None:
            self.key_status.setText("")
            self.notice.setText("No company is open.")
            return
        try:
            saved = services.ai_settings(workspace)
        except Exception:
            saved = {}
        self.provider.setCurrentIndex(max(self.provider.findData(saved.get("provider", "auto")), 0))
        self.url.setText(saved.get("url", "http://127.0.0.1:11434"))
        self.model.setText(saved.get("model", "llama3.2"))
        self.api_key.clear()
        self._show_key_status(workspace, self.url.text().strip())
        for row in reversed(ai_actions.proposals(workspace)):
            self._ids.append(row["id"])
            status = row["status"] + (f": {row['result']}" if row["result"] else "")
            add_row(self.table, (ai_actions.describe(row["action"], row["params"]), row["reason"],
                                 row["source"], status))

    def _show_key_status(self, workspace, url):
        if not url:
            self.key_status.setText("No server address yet.")
            return
        try:
            status = services.ai_credential_status(workspace, url)
        except (ValueError, PermissionError) as error:
            self.key_status.setText(f"API key status not available: {error}")
            return
        if status.get("error"):
            self.key_status.setText(f"API key not usable: {status['error']}")
        elif status.get("stored"):
            self.key_status.setText(f"A key is stored for {status.get('host', 'this server')} outside the "
                                    "company file. Leave the key box blank to keep it.")
        else:
            self.key_status.setText("No saved API key for this server. Local Ollama usually needs none.")

    def _values(self):
        url = self.url.text().strip()
        model = self.model.text().strip()
        provider = self.provider.currentData() or "auto"
        if urlparse(url).scheme not in ("http", "https") or not url:
            raise ValueError("Enter an http or https server address.")
        if not model:
            raise ValueError("Enter the model name.")
        return url, model, provider

    def _store_settings(self, url, model, provider):
        key = self.api_key.text().strip()
        if key:
            services.save_ai_settings(self.window.workspace, url, model, provider=provider, api_key=key)
            self.api_key.clear()
        else:
            services.save_ai_settings(self.window.workspace, url, model, provider=provider)
        self._show_key_status(self.window.workspace, url)

    def forget_key(self):
        """Remove the saved API key for this server. The company file is unchanged."""
        workspace = self.window.workspace
        url = self.url.text().strip()
        if workspace is None or not url:
            self.key_status.setText("Enter the server address first.")
            return False
        try:
            removed = services.delete_ai_api_key(workspace, url)
        except (ValueError, PermissionError) as error:
            self.key_status.setText(f"Key not removed: {error}")
            return False
        self.api_key.clear()
        self._show_key_status(workspace, url)
        self.key_status.setText(("Saved key removed from the separate credential file." if removed
                                 else "There was no saved key for this server.") +
                                " The company file was not changed.")
        return bool(removed)

    def check_server(self, opener=None):
        """Say whether the model server answers and has the chosen model, then keep the settings.

        A key typed here is saved only in the separate owner-only credential file. It is never placed in
        the company file or in the notice text.
        """
        workspace = self.window.workspace
        try:
            url, model, provider = self._values()
            if workspace is not None:
                self._store_settings(url, model, provider)
            self.notice.setText(services.check_ai_server(
                workspace, url, model, provider, opener=opener) if workspace is not None else
                services.check_ai_server(None, url, model, provider, opener=opener))
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))

    def ask(self, llm=None):
        workspace = self.window.workspace
        if workspace is None:
            return
        try:
            url, model, provider = self._values()
            self._store_settings(url, model, provider)
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        if llm is None:
            try:
                config = provider_config(services.ai_settings(workspace))
                llm = make_json_llm(config, timeout=60)
            except Exception as error:
                self.notice.setText(str(error))
                return
        try:
            saved, dropped = ai_actions.ask(workspace, self.request.text(), llm)
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.refresh()
        self.notice.setText(f"{len(saved)} proposal(s) to review."
                            + (f" {dropped} invalid one(s) were discarded." if dropped else ""))

    def _decide(self, decide):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows:
            self.notice.setText("Select a proposal first.")
            return
        messages = []
        for identity in [self._ids[r] for r in rows]:
            try:
                row = decide(self.window.workspace, identity)
                messages.append(row["result"] or row["status"])
            except (ValueError, PermissionError) as error:
                messages.append(str(error))
        self.refresh()
        self.notice.setText(" ".join(messages))

    def approve_selected(self):
        self._decide(ai_actions.approve)

    def reject_selected(self):
        self._decide(ai_actions.reject)

    def paste(self, text):
        try:
            data = json.loads(text)
            ai_actions.submit(self.window.workspace, data.get("items") if isinstance(data, dict) else data,
                              "pasted")
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not added: {error}")
            return
        self.refresh()

    def paste_requested(self):
        text, ok = QInputDialog.getMultiLineText(self, "Paste proposals", "JSON from an AI:")
        if ok:
            self.paste(text)

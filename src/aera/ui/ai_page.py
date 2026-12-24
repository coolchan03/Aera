"""AI assistant: ask for something, review each proposed action, approve or reject it."""
import json
from urllib.parse import urlparse

from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from aera.company_records import load_state, update_group
from aera.ollama_client import make_categorizer_llm
from aera.storage import CompanyStore
from aera.ui import ai_actions
from aera.ui.inventory_page import add_row, editable_table


class AIPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.url, self.model = QLineEdit(), QLineEdit()
        self.url.setAccessibleName("Local model server address")
        self.model.setAccessibleName("Model name")
        self.request = QLineEdit()
        self.request.setAccessibleName("What you want done")
        self.request.setPlaceholderText("For example: categorise the new bank lines")
        self.table = editable_table(("Proposed action", "Why", "From", "Status"), "AI proposals")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>AI assistant</h2>"))
        note = QLabel("The AI only proposes. Nothing changes until you approve a row. With a server on "
                      "another computer, your account and customer names are sent to it.")
        note.setWordWrap(True)
        layout.addWidget(note)
        server = QHBoxLayout()
        for text, widget in (("Server", self.url), ("Model", self.model)):
            caption = QLabel(text)
            caption.setBuddy(widget)
            server.addWidget(caption)
            server.addWidget(widget)
        self._button(server, "Check server", self.check_server)
        layout.addLayout(server)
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
            self.notice.setText("No company is open.")
            return
        saved = load_state(CompanyStore(workspace.path)).get("ai_settings") or {}
        self.url.setText(saved.get("url", "http://127.0.0.1:11434"))
        self.model.setText(saved.get("model", "llama3.2"))
        for row in reversed(ai_actions.proposals(workspace)):
            self._ids.append(row["id"])
            status = row["status"] + (f": {row['result']}" if row["result"] else "")
            add_row(self.table, (ai_actions.describe(row["action"], row["params"]), row["reason"],
                                 row["source"], status))

    def check_server(self, opener=None):
        """Say whether the model server answers and has the chosen model, and keep the settings."""
        from aera.ollama_client import check_setup
        url, model = self.url.text().strip(), self.model.text().strip()
        if urlparse(url).scheme not in ("http", "https") or not model:
            self.notice.setText("Enter an http or https server address and a model name.")
            return
        try:
            self.notice.setText(check_setup(url, model, opener=opener))
        except ValueError as error:
            self.notice.setText(str(error))
            return
        workspace = self.window.workspace
        if workspace is not None:
            data = {"url": url, "model": model}
            update_group(CompanyStore(workspace.path), "ai_settings", dict, lambda _c: (data, data))

    def ask(self, llm=None):
        workspace = self.window.workspace
        if workspace is None:
            return
        url, model = self.url.text().strip(), self.model.text().strip()
        if urlparse(url).scheme not in ("http", "https") or not model:
            self.notice.setText("Enter an http or https server address and a model name.")
            return
        data = {"url": url, "model": model}
        update_group(CompanyStore(workspace.path), "ai_settings", dict, lambda _c: (data, data))
        try:
            saved, dropped = ai_actions.ask(workspace, self.request.text(),
                                            llm or make_categorizer_llm(base_url=url, model=model, timeout=60))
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

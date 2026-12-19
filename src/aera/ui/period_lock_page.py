"""Period lock screen: view and move forward the calendar lock date of the company file.

Uses CompanyStore.close_period, which writes an audit event and refuses to move backward.
Reopening a locked period is not available in this version.
"""
from datetime import date

from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from aera.storage import CompanyStore

STATUS = ("The lock date stops postings on or before that date. It only moves forward; "
          "reopening a locked period is not available in this version. Each lock writes an audit event.")


class PeriodLockPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Period lock</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.current = QLabel()
        self.current.setWordWrap(True)
        self.lock_date = QLineEdit()
        self.lock_date.setPlaceholderText("YYYY-MM-DD")
        self.actor = QLineEdit()
        self.actor.setPlaceholderText("your name (saved in the audit event)")
        self.confirm = QCheckBox("I understand postings on or before this date will be refused")
        form = QFormLayout()
        form.addRow("Lock through", self.lock_date)
        form.addRow("Locked by", self.actor)
        form.addRow("", self.confirm)
        self.lock_button = QPushButton("Lock period")
        self.lock_button.clicked.connect(self._on_lock)
        row = QHBoxLayout()
        row.addWidget(self.lock_button)
        row.addStretch(1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.current)
        layout.addLayout(form)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        if ws is None:
            self.current.setText("No company is open. Load a company or the demo company.")
            return
        prefix = "[DEMO] " if ws.demo else ""
        try:
            snapshot = CompanyStore(ws.path).read()
        except Exception as error:  # unreadable company file is reported, not raised to the screen
            self.current.setText(f"{prefix}Lock date not available: {error}")
            return
        if snapshot.closed_through is None:
            self.current.setText(f"{prefix}No lock date set. All dates are open.")
        else:
            self.current.setText(f"{prefix}Locked through {snapshot.closed_through.isoformat()}. "
                                 "Postings on or before this date are refused.")

    def do_lock(self, closed_through, actor, confirm=False):
        """Lock the company through an ISO date. Returns True when the lock was saved."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was locked.")
            return False
        if not confirm:
            self.notice.setText("Tick the confirmation box first. Nothing was locked.")
            return False
        who = str(actor or "").strip()
        if not who:
            self.notice.setText("Type who is locking the period. Nothing was locked.")
            return False
        text = str(closed_through or "").strip()
        try:
            day = date.fromisoformat(text)
        except ValueError:
            self.notice.setText("Use a date in YYYY-MM-DD form. Nothing was locked.")
            return False
        store = CompanyStore(ws.path)
        try:
            snapshot = store.read()
            if snapshot.closed_through is not None and day < snapshot.closed_through:
                self.notice.setText("The lock date cannot move backward. "
                                    "Reopening requires a separate approved workflow. Nothing was locked.")
                return False
            if snapshot.closed_through == day:
                self.notice.setText(f"The period is already locked through {day.isoformat()}. Nothing changed.")
                return False
            store.close_period(day, actor=who, expected_generation=snapshot.generation)
        except ValueError as error:
            self.notice.setText(f"Not locked: {error}")
            self.refresh()
            return False
        self.refresh()
        self.notice.setText(f"Locked through {day.isoformat()} by {who}. Postings on or before that date are refused.")
        return True

    def _on_lock(self):
        self.do_lock(self.lock_date.text(), self.actor.text(), self.confirm.isChecked())

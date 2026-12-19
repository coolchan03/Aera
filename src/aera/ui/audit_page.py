"""Audit log screen: saved company audit events and the hash-chained audit entries.

Read-only: aera.audit_view reads and verifies the saved records. Nothing on this page writes to the
company file. The demo company stays labelled [DEMO].
"""
from pathlib import Path

from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera.audit_view import AuditViewError, audit_csv, audit_summary
from aera.storage import CompanyStore
from aera import report_footnotes

EVENT_COLUMNS = ("When", "Action", "Actor", "Generation", "Details")
CHAIN_COLUMNS = ("Sequence", "When", "Action", "Actor", "Details")
STATUS = ("Audit events are recorded by this company file. The hash-chained audit entries are verified "
          "when shown; an unverifiable chain is reported, never hidden.")


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return table


def _fill(table, rows):
    table.setRowCount(0)
    for values in rows:
        index = table.rowCount()
        table.insertRow(index)
        for column, value in enumerate(values):
            table.setItem(index, column, QTableWidgetItem(str(value)))
    table.resizeColumnsToContents()


class AuditPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.summary = None
        self.heading = QLabel("<h2>Audit log</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.chain_status = QLabel()
        self.chain_status.setWordWrap(True)
        self.events_table = _table(EVENT_COLUMNS)
        self.chain_table = _table(CHAIN_COLUMNS)
        self.buttons = {}
        row = QHBoxLayout()
        for label, handler in (("Refresh", self.refresh), ("Export CSV...", self._on_export)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.chain_status)
        layout.addWidget(QLabel("Audit events"))
        layout.addWidget(self.events_table)
        layout.addWidget(QLabel("Chained audit entries (edits and deletes of posted transactions)"))
        layout.addWidget(self.chain_table)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        self.summary = None
        if ws is None:
            self.status.setText(STATUS)
            self.chain_status.setText("No company is open.")
            _fill(self.events_table, [])
            _fill(self.chain_table, [])
            self.chain_table.hide()
            self.notice.setText("No company is open. Open a company to see its audit log.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        summary = audit_summary(CompanyStore(ws.path))
        self.summary = summary
        _fill(self.events_table,
              [(e["when"], e["action"], e["actor"], "" if e["generation"] is None else e["generation"],
                e["details"]) for e in summary["events"]])
        _fill(self.chain_table,
              [(e["sequence"], e["when"], e["action"], e["actor"], e["details"]) for e in summary["chain"]])
        self.chain_table.setVisible(bool(summary["chain"]))
        if summary["chain_problem"]:
            self.chain_status.setText(f"Chain not available: {summary['chain_problem']}")
        else:
            self.chain_status.setText(f"Chain verified: {summary['chain_count']} entries.")
        if summary["chain_problem"] and summary["events_problem"]:
            self.notice.setText(f"Audit events not available: {summary['events_problem']}")
        elif summary["events_problem"]:
            self.notice.setText(f"Audit events not available: {summary['events_problem']}")
        elif not summary["events"] and not summary["chain"]:
            self.notice.setText("No audit entries yet.")
        else:
            self.notice.setText("")

    def _on_export(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Export audit log", "audit-log.csv", "CSV (*.csv)")
        if path:
            self.do_export(path)

    def do_export(self, path):
        """Write the event rows to a CSV file. Returns the path, or None with the notice set."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was exported.")
            return None
        try:
            summary = audit_summary(CompanyStore(ws.path))
            notes = report_footnotes.notes_for_store(CompanyStore(ws.path))
            Path(path).write_text(
                report_footnotes.append_csv_footnotes(audit_csv(summary["events"]), notes), encoding="utf-8")
        except (AuditViewError, OSError, UnicodeError) as error:
            self.notice.setText(f"Audit log not exported: {error}")
            return None
        self.notice.setText(f"Audit log exported to {Path(path).name} ({len(summary['events'])} event(s)).")
        return path

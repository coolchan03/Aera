"""Jobs and projects screen: records saved inside the company file.

Jobs and cost entries are saved in the records group "jobs". Summaries and margins come from
aera.job_store with exact decimals. Nothing here posts to the ledger and no tax rule is applied.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import job_store
from aera.job_store import JobStoreError, job_summary
from aera.storage import CompanyStore

JOB_COLUMNS = ("Name", "Customer", "Status", "Start", "End", "Contract", "Costs", "Margin")
COST_COLUMNS = ("Date", "Category", "Description", "Amount", "Billable", "Invoiced")
STATUS = ("Jobs and projects are saved inside this company file. Nothing is posted to the ledger.")


class JobDialog(QDialog):
    """Inputs for one saved job."""

    def __init__(self, record=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit job" if record is not None else "Add job")
        form = QFormLayout(self)
        self.name = QLineEdit()
        self.customer = QLineEdit()
        self.status = QComboBox()
        self.status.addItems(list(job_store.STATUSES))
        self.start = QLineEdit()
        self.start.setPlaceholderText("YYYY-MM-DD")
        self.end = QLineEdit()
        self.end.setPlaceholderText("YYYY-MM-DD (optional)")
        self.contract = QLineEdit("0.00")
        self.note = QLineEdit()
        for label, widget in (("Name", self.name), ("Customer", self.customer), ("Status", self.status),
                              ("Start date", self.start), ("End date", self.end),
                              ("Contract amount", self.contract), ("Note", self.note)):
            form.addRow(label, widget)
        if record is not None:
            self.name.setText(record["name"])
            self.customer.setText(record["customer"])
            self.status.setCurrentIndex(max(self.status.findText(record["status"]), 0))
            self.start.setText(record["start_date"])
            self.end.setText(record["end_date"])
            self.contract.setText(format(record["contract_amount"], "f"))
            self.note.setText(record["note"])
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"name": self.name.text(), "customer": self.customer.text(),
                "status": self.status.currentText(), "start_date": self.start.text().strip(),
                "end_date": self.end.text().strip(), "contract_amount": self.contract.text(),
                "note": self.note.text()}


class CostDialog(QDialog):
    """Inputs for one saved cost entry."""

    def __init__(self, record=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit cost" if record is not None else "Add cost")
        form = QFormLayout(self)
        self.date = QLineEdit()
        self.date.setPlaceholderText("YYYY-MM-DD")
        self.category = QLineEdit()
        self.amount = QLineEdit()
        self.description = QLineEdit()
        self.billable = QCheckBox("Billable to the customer")
        self.invoiced = QCheckBox("Already invoiced")
        for label, widget in (("Date", self.date), ("Category", self.category), ("Amount", self.amount),
                              ("Description", self.description), ("", self.billable), ("", self.invoiced)):
            form.addRow(label, widget)
        if record is not None:
            self.date.setText(record["date"])
            self.category.setText(record["category"])
            self.amount.setText(format(record["amount"], "f"))
            self.description.setText(record["description"])
            self.billable.setChecked(record["billable"])
            self.invoiced.setChecked(record["invoiced"])
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"date": self.date.text().strip(), "category": self.category.text(), "amount": self.amount.text(),
                "description": self.description.text(), "billable": self.billable.isChecked(),
                "invoiced": self.invoiced.isChecked()}


class JobsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.heading = QLabel("<h2>Jobs and projects</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(JOB_COLUMNS))
        self.table.setHorizontalHeaderLabels(list(JOB_COLUMNS))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        job_row = QHBoxLayout()
        for label, handler in (("Add job...", self._on_add_job), ("Edit job...", self._on_edit_job),
                               ("Close / reopen job", self._on_toggle_status), ("Remove job...", self._on_remove_job)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            job_row.addWidget(button)
        job_row.addStretch(1)
        self.costs = QTableWidget(0, len(COST_COLUMNS))
        self.costs.setHorizontalHeaderLabels(list(COST_COLUMNS))
        self.costs.horizontalHeader().setStretchLastSection(True)
        self.costs.verticalHeader().setVisible(False)
        self.costs.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.costs.setSelectionMode(QAbstractItemView.SingleSelection)
        self.costs.setEditTriggers(QAbstractItemView.NoEditTriggers)
        cost_row = QHBoxLayout()
        for label, handler in (("Add cost...", self._on_add_cost), ("Mark invoiced / not invoiced", self._on_toggle_invoiced),
                               ("Remove cost...", self._on_remove_cost)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            cost_row.addWidget(button)
        cost_row.addStretch(1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(self.table)
        layout.addLayout(job_row)
        layout.addWidget(QLabel("Cost entries for the selected job"))
        layout.addWidget(self.costs)
        layout.addLayout(cost_row)
        layout.addWidget(self.summary)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self._jobs = ()
        self._selected = None
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def refresh(self):
        self.table.setRowCount(0)
        self.costs.setRowCount(0)
        self.summary.setText("")
        ws = self.workspace
        if ws is None:
            self._jobs = ()
            self._selected = None
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Load a company or the demo company.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            jobs = job_store.list_jobs(self._store())
        except JobStoreError as error:
            self._jobs = ()
            self._selected = None
            self.notice.setText(str(error))
            return
        self._jobs = jobs
        keep = self._selected if any(job["job_id"] == self._selected for job in jobs) else None
        for job in jobs:
            try:
                summary = job_summary(self._store(), job["job_id"])
            except JobStoreError as error:
                self.notice.setText(str(error))
                return
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (job["name"], job["customer"], job["status"], job["start_date"], job["end_date"],
                      format(job["contract_amount"], "f"), format(summary["total_cost"], "f"),
                      format(summary["margin"], "f"))
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, job["job_id"])
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        if keep is None and jobs:
            keep = jobs[0]["job_id"]
        if keep is None:
            self._selected = None
            if not jobs:
                self.notice.setText("No jobs saved yet.")
        else:
            self.do_select_job(keep)

    def _find(self, job_id):
        return next((job for job in self._jobs if job["job_id"] == job_id), None)

    def selected_job_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def do_select_job(self, job_id):
        """Show the cost entries and summary for one saved job."""
        job = self._find(job_id)
        if job is None:
            self.notice.setText("Select a job in the table first.")
            return None
        self._selected = job_id
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == job_id:
                self.table.selectRow(row)
                break
        self.costs.setRowCount(0)
        try:
            summary = job_summary(self._store(), job_id)
            entries = job_store.list_costs(self._store(), job_id)
        except JobStoreError as error:
            self.notice.setText(str(error))
            return None
        for cost in entries:
            row = self.costs.rowCount()
            self.costs.insertRow(row)
            values = (cost["date"], cost["category"], cost["description"], format(cost["amount"], "f"),
                      "yes" if cost["billable"] else "no", "yes" if cost["invoiced"] else "no")
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, cost["cost_id"])
                self.costs.setItem(row, column, item)
        self.costs.resizeColumnsToContents()
        categories = ", ".join(f"{name}: {format(amount, 'f')}" for name, amount in summary["by_category"].items())
        self.summary.setText(
            f"Contract: {format(summary['contract_amount'], 'f')} | Costs: {format(summary['total_cost'], 'f')} | "
            f"Margin: {format(summary['margin'], 'f')} | Billable: {format(summary['billable_total'], 'f')} | "
            f"Billable not invoiced: {format(summary['uninvoiced_billable_total'], 'f')} | "
            f"By category: {categories or 'none'}")
        return summary

    def selected_cost_id(self):
        row = self.costs.currentRow()
        if row < 0:
            return None
        item = self.costs.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def _show(self, text):
        self.notice.setText(text)

    def do_add_job(self, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            job = job_store.add_job(self._store(), fields)
        except JobStoreError as error:
            self._show(str(error))
            return None
        self._selected = job["job_id"]
        self.refresh()
        self.do_select_job(job["job_id"])
        self._show(f"Job {job['name']!r} saved. Nothing was posted.")
        return job

    def do_update_job(self, job_id, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            job = job_store.update_job(self._store(), job_id, fields)
        except JobStoreError as error:
            self._show(str(error))
            return None
        self._selected = job_id
        self.refresh()
        self.do_select_job(job_id)
        self._show(f"Job {job['name']!r} updated. Nothing was posted.")
        return job

    def do_set_status(self, job_id, status):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            job = job_store.set_job_status(self._store(), job_id, status)
        except JobStoreError as error:
            self._show(str(error))
            return None
        self._selected = job_id
        self.refresh()
        self.do_select_job(job_id)
        self._show(f"Job {job['name']!r} is now {status}. Nothing was posted.")
        return job

    def do_remove_job(self, job_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        try:
            job_store.remove_job(self._store(), job_id)
        except JobStoreError as error:
            self._show(str(error))
            return False
        if self._selected == job_id:
            self._selected = None
        self.refresh()
        self._show("Job removed. Nothing was posted.")
        return True

    def do_add_cost(self, fields):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        data = dict(fields)
        if not data.get("job_id"):
            if self._selected is None:
                self._show("Select a job in the table first.")
                return None
            data["job_id"] = self._selected
        try:
            cost = job_store.add_cost(self._store(), data)
        except JobStoreError as error:
            self._show(str(error))
            return None
        self._selected = cost["job_id"]
        self.refresh()
        self.do_select_job(cost["job_id"])
        self._show(f"Cost entry {cost['category']!r} saved. Nothing was posted.")
        return cost

    def do_mark_invoiced(self, cost_id, invoiced=True):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            cost = job_store.mark_cost_invoiced(self._store(), cost_id, invoiced)
        except JobStoreError as error:
            self._show(str(error))
            return None
        self.refresh()
        self.do_select_job(cost["job_id"])
        self._show("Cost entry updated. Nothing was posted.")
        return cost

    def do_remove_cost(self, cost_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was removed.")
            return False
        job_id = self._selected
        try:
            job_store.remove_cost(self._store(), cost_id)
        except JobStoreError as error:
            self._show(str(error))
            return False
        self._selected = job_id
        self.refresh()
        if job_id is not None:
            self.do_select_job(job_id)
        self._show("Cost entry removed. Nothing was posted.")
        return True

    def _on_add_job(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        dialog = JobDialog(None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_job(dialog.values())

    def _on_edit_job(self):
        job_id = self.selected_job_id()
        job = self._find(job_id) if job_id else None
        if job is None:
            self._show("Select a job in the table first.")
            return
        dialog = JobDialog(job, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_update_job(job_id, dialog.values())

    def _on_toggle_status(self):
        job_id = self.selected_job_id()
        job = self._find(job_id) if job_id else None
        if job is None:
            self._show("Select a job in the table first.")
            return
        self.do_set_status(job_id, "closed" if job["status"] == "open" else "open")

    def _on_remove_job(self):
        job_id = self.selected_job_id()
        if job_id is None:
            self._show("Select a job in the table first.")
            return
        self.do_remove_job(job_id)

    def _on_add_cost(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        if self._selected is None:
            self._show("Select a job in the table first.")
            return
        dialog = CostDialog(None, self)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            values["job_id"] = self._selected
            self.do_add_cost(values)

    def _on_toggle_invoiced(self):
        cost_id = self.selected_cost_id()
        if cost_id is None:
            self._show("Select a cost entry in the table first.")
            return
        try:
            entries = job_store.list_costs(self._store(), self._selected)
        except JobStoreError as error:
            self._show(str(error))
            return
        cost = next((item for item in entries if item["cost_id"] == cost_id), None)
        if cost is None:
            self._show("Select a cost entry in the table first.")
            return
        self.do_mark_invoiced(cost_id, not cost["invoiced"])

    def _on_remove_cost(self):
        cost_id = self.selected_cost_id()
        if cost_id is None:
            self._show("Select a cost entry in the table first.")
            return
        self.do_remove_cost(cost_id)

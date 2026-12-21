"""Assets and loans screen: registers saved inside the company file.

Assets and loans are saved as inputs in the company file's records groups "assets" and "loans".
Schedules come from aera.depreciation (straight-line book depreciation) and aera.loans (monthly
amortization), using exact decimals. Posting is opt-in: buttons post due depreciation years or
loan payment periods through the common posting boundary when the record has its posting accounts
set and a ledger engine is available. Records with no posted entries can be edited; an asset can
be marked disposed (record only, full 12-month depreciation years, nothing posted). No tax
depreciation is calculated.
"""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import asset_loan_store
from aera.asset_loan_store import AssetStoreError
from aera.storage import CompanyStore
from aera.ui import entry_service, services

ASSET_COLUMNS = ("Asset", "In service", "Cost basis", "Business basis", "Use %", "Depreciable", "Year 1",
                 "Posted years", "Disposed")
LOAN_COLUMNS = ("Loan", "Start", "Principal", "Annual rate %", "Months", "Monthly payment", "Total interest",
                "Posted periods")
SCHEDULE_COLUMNS = ("Year or period", "Amount or payment", "Interest or accumulated", "Net book value or balance",
                    "Posted")
STATUS = ("Assets and loans are saved inside this company file. Schedules use straight-line book "
          "depreciation and monthly loan amortization. Posting is opt-in: set the posting accounts on the "
          "asset or loan, then use the post buttons. Without a ledger engine nothing is posted. Records "
          "with no posted entries can be edited; asset disposal is a record only and nothing is posted. "
          "No tax depreciation is calculated.")
ACCOUNT_FIELDS = (
    ("asset_account_id", "Asset cost account (posting)"),
    ("accumulated_account_id", "Accumulated depreciation account (posting)"),
    ("expense_account_id", "Depreciation expense account (posting)"),
)
LOAN_ACCOUNT_FIELDS = (
    ("loan_account_id", "Loan liability account (posting)"),
    ("interest_account_id", "Interest expense account (posting)"),
    ("payment_account_id", "Payment account (posting)"),
    ("fee_account_id", "Fee expense account (posting)"),
    ("escrow_account_id", "Escrow asset account (posting)"),
)


def _fill_accounts(combo, accounts, selected=""):
    combo.addItem("(not set)", "")
    for acct_id, name, _type in accounts:
        combo.addItem(f"{name} ({acct_id})", acct_id)
    if selected:
        index = combo.findData(selected)
        if index < 0:
            combo.addItem(f"{selected} (current)", selected)
            index = combo.findData(selected)
        combo.setCurrentIndex(index)


class AssetDialog(QDialog):
    """Inputs for one saved fixed asset, with optional posting accounts. Pass record to edit."""

    def __init__(self, accounts=(), parent=None, record=None):
        super().__init__(parent)
        self.setWindowTitle("Edit fixed asset" if record is not None else "New fixed asset")
        form = QFormLayout(self)
        self.account_combos = {}
        for key, _label in ACCOUNT_FIELDS:
            combo = QComboBox()
            _fill_accounts(combo, accounts)
            self.account_combos[key] = combo
            setattr(self, key, combo)
        self.description = QLineEdit()
        self.acquisition = QLineEdit()
        self.acquisition.setPlaceholderText("YYYY-MM-DD")
        self.placed = QLineEdit()
        self.placed.setPlaceholderText("YYYY-MM-DD (empty uses the acquisition date)")
        self.cost = QLineEdit()
        self.salvage = QLineEdit("0.00")
        self.years = QSpinBox()
        self.years.setRange(0, 100)
        self.years.setValue(5)
        self.depreciable = QCheckBox("Depreciable")
        self.depreciable.setChecked(True)
        self.reason = QLineEdit("Book depreciation under the company policy")
        self.business_use = QLineEdit("100")
        for label, widget in (("Description", self.description), ("Acquisition date", self.acquisition),
                              ("Placed in service", self.placed), ("Cost", self.cost),
                              ("Salvage value", self.salvage), ("Useful life (years)", self.years),
                              ("", self.depreciable), ("Depreciable reason", self.reason),
                              ("Business use %", self.business_use)):
            form.addRow(label, widget)
        for key, label in ACCOUNT_FIELDS:
            form.addRow(label, self.account_combos[key])
        if record is not None:
            self.description.setText(str(record.get("description", "")))
            self.acquisition.setText(str(record.get("acquisition_date", "")))
            self.placed.setText(str(record.get("placed_in_service", "")))
            self.cost.setText(str(record.get("cost", "")))
            self.salvage.setText(str(record.get("salvage", "0.00")))
            self.depreciable.setChecked(bool(record.get("depreciable", True)))
            self.years.setValue(int(record.get("useful_life_years", 0) or 0))
            self.reason.setText(str(record.get("depreciable_reason", "")))
            self.business_use.setText(str(record.get("business_use_pct", "100")))
            for key, _label in ACCOUNT_FIELDS:
                combo = self.account_combos[key]
                index = combo.findData(record.get(key, ""))
                if index >= 0:
                    combo.setCurrentIndex(index)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"description": self.description.text(), "acquisition_date": self.acquisition.text().strip(),
                "placed_in_service": self.placed.text().strip() or self.acquisition.text().strip(),
                "cost": self.cost.text(), "salvage": self.salvage.text(),
                "useful_life_years": self.years.value() if self.depreciable.isChecked() else 0,
                "depreciable": self.depreciable.isChecked(), "depreciable_reason": self.reason.text(),
                "business_use_pct": self.business_use.text(),
                **{key: self.account_combos[key].currentData() or "" for key, _label in ACCOUNT_FIELDS}}


class LoanDialog(QDialog):
    """Inputs for one saved loan, with optional posting accounts. Pass record to edit."""

    def __init__(self, accounts=(), parent=None, record=None):
        super().__init__(parent)
        self.setWindowTitle("Edit loan" if record is not None else "New loan")
        form = QFormLayout(self)
        self.account_combos = {}
        for key, _label in LOAN_ACCOUNT_FIELDS:
            combo = QComboBox()
            _fill_accounts(combo, accounts)
            self.account_combos[key] = combo
            setattr(self, key, combo)
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. Vehicle loan")
        self.principal = QLineEdit()
        self.rate = QLineEdit()
        self.periods = QSpinBox()
        self.periods.setRange(1, 600)
        self.periods.setValue(60)
        self.start = QLineEdit()
        self.start.setPlaceholderText("YYYY-MM-DD (optional)")
        for label, widget in (("Loan name", self.name), ("Principal", self.principal),
                              ("Annual rate %", self.rate), ("Months", self.periods),
                              ("Start date", self.start)):
            form.addRow(label, widget)
        for key, label in LOAN_ACCOUNT_FIELDS:
            form.addRow(label, self.account_combos[key])
        if record is not None:
            self.name.setText(str(record.get("name", "")))
            self.principal.setText(str(record.get("principal", "")))
            self.rate.setText(str(record.get("annual_rate", "")))
            self.periods.setValue(int(record.get("periods", 0) or 1))
            self.start.setText(str(record.get("start_date", "")))
            for key, _label in LOAN_ACCOUNT_FIELDS:
                combo = self.account_combos[key]
                index = combo.findData(record.get(key, ""))
                if index >= 0:
                    combo.setCurrentIndex(index)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"name": self.name.text(), "principal": self.principal.text(), "annual_rate": self.rate.text(),
                "periods": self.periods.value(), "start_date": self.start.text().strip(),
                **{key: self.account_combos[key].currentData() or "" for key, _label in LOAN_ACCOUNT_FIELDS}}


class DisposeAssetDialog(QDialog):
    """Disposal date, proceeds and note for one asset. Records only; nothing is posted."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dispose asset")
        form = QFormLayout(self)
        self.disposal_date = QLineEdit(date.today().isoformat())
        self.disposal_date.setPlaceholderText("YYYY-MM-DD")
        self.proceeds = QLineEdit("0.00")
        self.note = QLineEdit()
        form.addRow("Disposal date", self.disposal_date)
        form.addRow("Proceeds", self.proceeds)
        form.addRow("Note (optional)", self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"disposal_date": self.disposal_date.text().strip(), "proceeds": self.proceeds.text(),
                "note": self.note.text()}


class LoanStatementDialog(QDialog):
    """Paste or load a lender statement CSV for the selected loan."""

    def __init__(self, parent=None, loan=None):
        super().__init__(parent)
        self.setWindowTitle("Import loan statement CSV")
        form = QFormLayout(self)
        self.source = QLineEdit()
        self.source.setPlaceholderText("Required statement source, e.g. lender name and date")
        self.csv = QPlainTextEdit()
        self.csv.setPlaceholderText("period,interest,principal,payment,closing_balance,fees,escrow,source\n"
                                    "1,500.00,1000.00,1500.00,19000.00,0,0,January statement")
        self.csv.setMinimumHeight(140)
        browse = QPushButton("Load CSV file...")
        browse.clicked.connect(self._on_browse)
        form.addRow("Source", self.source)
        form.addRow("Statement CSV", self.csv)
        form.addRow(browse)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _on_browse(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Open lender statement CSV", "",
                                                    "CSV files (*.csv);;All files (*)")
        if path:
            try:
                with open(path, "r", encoding="utf-8-sig") as handle:
                    self.csv.setPlainText(handle.read())
            except OSError as error:
                self.source.setText(f"Could not read file: {error}")

    def values(self):
        return {"source": self.source.text(), "csv_text": self.csv.toPlainText()}


class LoanImportSplitDialog(QDialog):
    """Choose a period, split mode, source and approval for one imported loan payment."""

    def __init__(self, parent=None, loan=None):
        super().__init__(parent)
        self.setWindowTitle("Post loan import split")
        form = QFormLayout(self)
        periods = int(loan.get("periods", 1)) if loan else 1
        self.period = QSpinBox()
        self.period.setRange(1, max(1, periods))
        self.mode = QComboBox()
        for mode in ("manual", "suggested", "automatic"):
            self.mode.addItem(mode, mode)
        self.source = QLineEdit()
        self.source.setPlaceholderText("Required import source")
        self.fees = QLineEdit("0.00")
        self.escrow = QLineEdit("0.00")
        self.manual_interest = QLineEdit()
        self.manual_principal = QLineEdit()
        self.approved = QCheckBox("I approve this suggested or automatic split")
        self.approver = QLineEdit()
        self.approver.setPlaceholderText("Named approver for suggested or automatic mode")
        for label, widget in (("Payment period", self.period), ("Split mode", self.mode),
                              ("Source", self.source), ("Fees", self.fees), ("Escrow", self.escrow),
                              ("Manual interest (manual mode)", self.manual_interest),
                              ("Manual principal (manual mode)", self.manual_principal),
                              ("", self.approved), ("Approved by", self.approver)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"period": self.period.value(), "mode": self.mode.currentData(),
                "source": self.source.text(), "fees": self.fees.text(), "escrow": self.escrow.text(),
                "manual_interest": self.manual_interest.text(),
                "manual_principal": self.manual_principal.text(),
                "approved": self.approved.isChecked(), "approved_by": self.approver.text()}


class AssetsLoansPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.assets = []
        self.loans = []
        self.heading = QLabel("<h2>Assets and loans</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.asset_table = QTableWidget(0, len(ASSET_COLUMNS))
        self.asset_table.setHorizontalHeaderLabels(list(ASSET_COLUMNS))
        self.asset_table.horizontalHeader().setStretchLastSection(True)
        self.asset_table.verticalHeader().setVisible(False)
        self.asset_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.asset_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.asset_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.loan_table = QTableWidget(0, len(LOAN_COLUMNS))
        self.loan_table.setHorizontalHeaderLabels(list(LOAN_COLUMNS))
        self.loan_table.horizontalHeader().setStretchLastSection(True)
        self.loan_table.verticalHeader().setVisible(False)
        self.loan_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.loan_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.loan_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.schedule_label = QLabel("Select an asset or loan to see its schedule.")
        self.schedule = QTableWidget(0, len(SCHEDULE_COLUMNS))
        self.schedule.setHorizontalHeaderLabels(list(SCHEDULE_COLUMNS))
        self.schedule.horizontalHeader().setStretchLastSection(True)
        self.schedule.verticalHeader().setVisible(False)
        self.schedule.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.asset_table.itemSelectionChanged.connect(self._show_asset_schedule)
        self.loan_table.itemSelectionChanged.connect(self._show_loan_schedule)
        self.buttons = {}
        self.depreciation_year = QLineEdit()
        self.depreciation_year.setPlaceholderText("through year, e.g. 1")
        self.loan_period = QLineEdit()
        self.loan_period.setPlaceholderText("through period, e.g. 1")
        asset_row = QHBoxLayout()
        for label, handler in (("Add asset...", self._on_add_asset), ("Edit asset...", self._on_edit_asset),
                               ("Dispose asset...", self._on_dispose_asset), ("Remove asset", self._on_remove_asset),
                               ("Post depreciation...", self._on_post_depreciation)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            asset_row.addWidget(button)
        asset_row.addWidget(QLabel("Through year"))
        asset_row.addWidget(self.depreciation_year)
        asset_row.addStretch(1)
        loan_row = QHBoxLayout()
        for label, handler in (("Add loan...", self._on_add_loan), ("Edit loan...", self._on_edit_loan),
                               ("Remove loan", self._on_remove_loan),
                               ("Import statement...", self._on_import_statement),
                               ("Post import split...", self._on_post_import_split),
                               ("Post loan payments...", self._on_post_loan_payments)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            loan_row.addWidget(button)
        loan_row.addWidget(QLabel("Through period"))
        loan_row.addWidget(self.loan_period)
        loan_row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(QLabel("Fixed assets"))
        layout.addLayout(asset_row)
        layout.addWidget(self.asset_table)
        layout.addWidget(QLabel("Loans"))
        layout.addLayout(loan_row)
        layout.addWidget(self.loan_table)
        layout.addWidget(self.schedule_label)
        layout.addWidget(self.schedule)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        ws = self.window.workspace
        self.asset_table.setRowCount(0)
        self.loan_table.setRowCount(0)
        self.schedule.setRowCount(0)
        self.assets, self.loans = [], []
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Open or create a company to see its assets and loans.")
            return
        prefix = "[DEMO] " if ws.demo else ""
        self.status.setText(prefix + STATUS)
        errors = []
        try:
            self.assets = services.list_assets(ws)
        except AssetStoreError as error:
            errors.append(f"assets: {error}")
        try:
            self.loans = services.list_loans(ws)
        except AssetStoreError as error:
            errors.append(f"loans: {error}")
        for asset in self.assets:
            row = self.asset_table.rowCount()
            self.asset_table.insertRow(row)
            year_one = asset["schedule"][0]["amount"] if asset["schedule"] else "0.00"
            disposal = asset.get("disposal", {})
            values = (asset["description"], asset["placed_in_service"], asset["cost_basis"],
                      asset["business_basis"], asset["business_use_pct"],
                      "yes" if asset["depreciable"] else "no", year_one,
                      ", ".join(str(y) for y in asset["posted_years"]),
                      disposal.get("disposal_date", "") if disposal.get("disposed") else "")
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.UserRole, asset["asset_id"])
                self.asset_table.setItem(row, column, item)
        for loan in self.loans:
            row = self.loan_table.rowCount()
            self.loan_table.insertRow(row)
            values = (loan["name"], loan["start_date"] or "-", loan["principal"], loan["annual_rate"],
                      loan["periods"], loan["monthly_payment"], loan["total_interest"],
                      ", ".join(str(p) for p in loan["posted_periods"]))
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.UserRole, loan["loan_id"])
                self.loan_table.setItem(row, column, item)
        self.asset_table.resizeColumnsToContents()
        self.loan_table.resizeColumnsToContents()
        self.schedule_label.setText("Select an asset or loan to see its schedule.")
        self.notice.setText(" ".join(errors) if errors else
                            ("" if self.assets or self.loans else "No fixed assets or loans saved yet."))

    def _selected_asset(self):
        row = self.asset_table.currentRow()
        if row < 0:
            raise AssetStoreError("Select an asset first. Nothing was changed.")
        asset_id = self.asset_table.item(row, 0).data(Qt.UserRole)
        return next(a for a in self.assets if a["asset_id"] == asset_id)

    def _selected_loan(self):
        row = self.loan_table.currentRow()
        if row < 0:
            raise AssetStoreError("Select a loan first. Nothing was changed.")
        loan_id = self.loan_table.item(row, 0).data(Qt.UserRole)
        return next(l for l in self.loans if l["loan_id"] == loan_id)

    def _show_asset_schedule(self):
        try:
            asset = self._selected_asset()
        except AssetStoreError:
            return
        disposal = asset.get("disposal", {})
        suffix = (f" (disposed {disposal['disposal_date']}, gain/loss {disposal['gain_loss']})"
                  if disposal.get("disposed") else "")
        self.schedule_label.setText(f"Straight-line book depreciation: {asset['description']}{suffix}")
        self.schedule.setRowCount(0)
        posted = set(asset["posted_years"])
        for entry in asset["schedule"]:
            row = self.schedule.rowCount()
            self.schedule.insertRow(row)
            for column, value in enumerate((f"Year {entry['year']}", entry["amount"],
                                            entry["accumulated"], entry["net_book_value"],
                                            "yes" if entry["year"] in posted else "")):
                self.schedule.setItem(row, column, QTableWidgetItem(str(value)))
        self.schedule.resizeColumnsToContents()

    def _show_loan_schedule(self):
        try:
            loan = self._selected_loan()
        except AssetStoreError:
            return
        self.schedule_label.setText(f"Monthly amortization: {loan['name']}")
        self.schedule.setRowCount(0)
        posted = set(loan["posted_periods"])
        for entry in loan["schedule"]:
            row = self.schedule.rowCount()
            self.schedule.insertRow(row)
            for column, value in enumerate((entry["period"], entry["payment"], entry["interest"],
                                            entry["closing_balance"],
                                            "yes" if entry["period"] in posted else "")):
                self.schedule.setItem(row, column, QTableWidgetItem(str(value)))
        self.schedule.resizeColumnsToContents()

    def do_add_asset(self, fields):
        try:
            asset = services.add_asset(self.window.workspace, fields)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Asset not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Asset saved in the company file: {asset['description']} "
                            f"(cost basis {asset['cost_basis']}).")
        return asset

    def do_add_loan(self, fields):
        try:
            loan = services.add_loan(self.window.workspace, fields)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Loan not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Loan saved in the company file: {loan['name']} "
                            f"(monthly payment {loan['monthly_payment']}).")
        return loan

    def do_remove_asset(self, asset_id):
        try:
            removed = services.remove_asset(self.window.workspace, asset_id)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Asset not removed: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Asset removed: {removed['description']}.")
        return removed

    def do_update_asset(self, asset_id, fields):
        """Edit one saved asset that has no posted entries and is not disposed."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            asset = asset_loan_store.update_asset(CompanyStore(ws.path), asset_id, fields)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Asset not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Asset updated: {asset['description']} (cost basis {asset['cost_basis']}).")
        return asset

    def do_update_loan(self, loan_id, fields):
        """Edit one saved loan that has no posted payments."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            loan = asset_loan_store.update_loan(CompanyStore(ws.path), loan_id, fields)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Loan not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Loan updated: {loan['name']} (monthly payment {loan['monthly_payment']}).")
        return loan

    def do_dispose_asset(self, asset_id, disposal_date, proceeds, note=""):
        """Record the disposal of one asset (record only; nothing is posted). Returns the summary or None."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            summary = asset_loan_store.dispose_asset_record(CompanyStore(ws.path), asset_id,
                                                            disposal_date, proceeds, note)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Asset not disposed: {error}")
            return None
        self.refresh()
        if summary["kind"] == "gain":
            effect = f"gain {summary['gain_loss']:.2f}"
        elif summary["kind"] == "loss":
            effect = f"loss {abs(summary['gain_loss']):.2f}"
        else:
            effect = "no gain or loss"
        self.notice.setText(f"Asset disposed on {summary['disposal_date']}: accumulated "
                            f"{summary['accumulated']:.2f}, {effect}. Nothing was posted.")
        return summary

    def do_remove_loan(self, loan_id):
        try:
            removed = services.remove_loan(self.window.workspace, loan_id)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Loan not removed: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Loan removed: {removed['name']}.")
        return removed

    def _accounts(self):
        try:
            return entry_service.accounts(self.window.workspace)
        except (ValueError, KeyError):
            return []

    def do_post_depreciation(self, asset_id, through_year):
        """Post book depreciation years of one asset up to through_year. Returns the result or None."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was posted.")
            return None
        try:
            year = through_year if type(through_year) is int else int(str(through_year).strip())
        except (TypeError, ValueError):
            self.notice.setText("Through year must be a whole number, e.g. 1. Nothing was posted.")
            return None
        try:
            result = asset_loan_store.post_depreciation(CompanyStore(ws.path), asset_id, year,
                                                        service=ws.service)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Depreciation not posted: {error}")
            return None
        self.refresh()
        if result["posted"]:
            self.notice.setText(f"Posted {result['posted']} journals, total {result['total']:.2f}. "
                                f"{result['already_posted']} were already posted.")
        else:
            self.notice.setText(f"No journals were due to post. {result['already_posted']} were already posted.")
        return result

    def do_post_loan_payments(self, loan_id, through_period):
        """Post loan payment periods up to through_period. Returns the result or None."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was posted.")
            return None
        try:
            period = through_period if type(through_period) is int else int(str(through_period).strip())
        except (TypeError, ValueError):
            self.notice.setText("Through period must be a whole number, e.g. 1. Nothing was posted.")
            return None
        try:
            result = asset_loan_store.post_loan_payments(CompanyStore(ws.path), loan_id, period,
                                                         service=ws.service)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Loan payments not posted: {error}")
            return None
        self.refresh()
        if result["posted"]:
            self.notice.setText(f"Posted {result['posted']} journals, total {result['total']:.2f}. "
                                f"{result['already_posted']} were already posted.")
        else:
            self.notice.setText(f"No journals were due to post. {result['already_posted']} were already posted.")
        return result

    def _on_post_depreciation(self):
        try:
            asset = self._selected_asset()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        self.do_post_depreciation(asset["asset_id"], self.depreciation_year.text())

    def _on_post_loan_payments(self):
        try:
            loan = self._selected_loan()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        self.do_post_loan_payments(loan["loan_id"], self.loan_period.text())

    def _on_import_statement(self):
        try:
            loan = self._selected_loan()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was imported.")
            return
        dialog = LoanStatementDialog(self, loan)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_import_loan_statement(loan["loan_id"], values["csv_text"], values["source"])

    def _on_post_import_split(self):
        try:
            loan = self._selected_loan()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was posted.")
            return
        dialog = LoanImportSplitDialog(self, loan)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            manual = None
            if values["mode"] == "manual":
                if (not values["manual_interest"].strip()
                        or not values["manual_principal"].strip()):
                    self.notice.setText("Manual mode needs interest and principal amounts. "
                                        "Nothing was posted.")
                    return
                manual = (values["manual_interest"], values["manual_principal"],
                          values["fees"], values["escrow"])
            self.do_post_loan_import_split(
                loan["loan_id"], values["period"], values["mode"], values["source"],
                fees=values["fees"], escrow=values["escrow"], manual=manual,
                approved=values["approved"], approved_by=values["approved_by"])

    def do_import_loan_statement(self, loan_id, text, source=""):
        """Import all rows of a lender statement CSV for one loan. Returns the result or None."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was imported.")
            return None
        try:
            result = asset_loan_store.import_loan_statement_csv(
                CompanyStore(ws.path), loan_id, text, source=source)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Statement not imported: {error}")
            return None
        self.refresh()
        matched = sum(1 for check in result.get("checks", []) if check.get("matched"))
        self.notice.setText(f"Imported {result.get('imported', 0)} statement rows. "
                            f"{matched} row(s) match the loan schedule; check differences before "
                            "posting a split.")
        return result

    def do_post_loan_import_split(self, loan_id, period, mode, source, fees="0", escrow="0",
                                  manual=None, approved=False, approved_by=""):
        """Post one loan payment using a manual, suggested or automatic import split."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was posted.")
            return None
        try:
            result = asset_loan_store.post_loan_import_split(
                CompanyStore(ws.path), loan_id, period, mode=mode, source=source,
                fees=fees, escrow=escrow, manual=manual, approved=approved,
                approved_by=approved_by, service=ws.service)
        except (AssetStoreError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Import split not posted: {error}")
            return None
        self.refresh()
        if result.get("already_posted"):
            self.notice.setText(f"Period {period} import split was already posted. Nothing new was posted.")
        else:
            self.notice.setText(f"Posted import split for period {period}, total "
                                f"{result['total']:.2f}, mode {result['plan']['mode']}.")
        return result

    def _on_add_asset(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        dialog = AssetDialog(self._accounts(), self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_asset(dialog.values())

    def _on_edit_asset(self):
        try:
            asset = self._selected_asset()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        dialog = AssetDialog(self._accounts(), self, record=asset)
        if dialog.exec() == QDialog.Accepted:
            self.do_update_asset(asset["asset_id"], dialog.values())

    def _on_dispose_asset(self):
        try:
            asset = self._selected_asset()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        dialog = DisposeAssetDialog(self)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_dispose_asset(asset["asset_id"], values["disposal_date"], values["proceeds"],
                                  values["note"])

    def _on_add_loan(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        dialog = LoanDialog(self._accounts(), self)
        if dialog.exec() == QDialog.Accepted:
            self.do_add_loan(dialog.values())

    def _on_edit_loan(self):
        try:
            loan = self._selected_loan()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        dialog = LoanDialog(self._accounts(), self, record=loan)
        if dialog.exec() == QDialog.Accepted:
            self.do_update_loan(loan["loan_id"], dialog.values())

    def _on_remove_asset(self):
        try:
            asset = self._selected_asset()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        self.do_remove_asset(asset["asset_id"])

    def _on_remove_loan(self):
        try:
            loan = self._selected_loan()
        except AssetStoreError as error:
            self.notice.setText(str(error))
            return
        self.do_remove_loan(loan["loan_id"])

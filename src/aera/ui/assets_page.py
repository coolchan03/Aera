"""Assets and loans screen.

Fixed assets and loan records saved in the company file (record groups "assets" and "loans")
are listed, added, edited and deleted here. Schedules and amortization are computed by aera.assets
and aera.loans; nothing is posted to the ledger from this screen.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera.assets import Asset, AssetError
from aera.loans import FREQUENCIES, LoanError, LoanRecord
from aera.ui import entry_service, services


STATUS = ("Assets and loans saved in the company file are listed below. Records are not posted to a ledger.")


class AssetDialog(QDialog):
    """Create or edit one saved fixed asset."""

    def __init__(self, parent=None, asset=None):
        super().__init__(parent)
        self.setWindowTitle("Edit asset" if asset else "New asset")
        self.fields = {}
        form = QFormLayout(self)
        for key, label, default in (
                ("asset_id", "Asset ID", asset.asset_id if asset else ""),
                ("description", "Description", asset.description if asset else ""),
                ("acquisition_date", "Acquired (YYYY-MM-DD)", asset.acquisition_date if asset else ""),
                ("placed_in_service", "In service (YYYY-MM-DD)", asset.placed_in_service if asset else ""),
                ("cost", "Cost", str(asset.cost) if asset else ""),
                ("business_use_pct", "Business use %", str(asset.business_use_pct) if asset else "100"),
                ("depreciable_reason", "Depreciable reason", asset.depreciable_reason if asset else "")):
            edit = QLineEdit(default)
            self.fields[key] = edit
            form.addRow(label, edit)
        self.depreciable = QCheckBox("Depreciable")
        self.depreciable.setChecked(asset.depreciable if asset else True)
        form.addRow("", self.depreciable)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def asset(self):
        text = {key: edit.text().strip() for key, edit in self.fields.items()}
        try:
            cost = Decimal(text["cost"])
            use = Decimal(text["business_use_pct"])
        except InvalidOperation:
            raise AssetError("Cost and business use % must be numbers.") from None
        return Asset(text["asset_id"], text["description"], text["acquisition_date"],
                     text["placed_in_service"] or text["acquisition_date"], cost, self.depreciable.isChecked(),
                     text["depreciable_reason"], use)


class LoanDialog(QDialog):
    """Create or edit one saved loan record."""

    def __init__(self, parent=None, loan=None):
        super().__init__(parent)
        self.original = loan
        self.setWindowTitle("Edit loan" if loan else "New loan")
        self.fields = {}
        form = QFormLayout(self)
        for key, label, default in (
                ("loan_id", "Loan ID", loan.loan_id if loan else ""),
                ("name", "Name", loan.name if loan else ""),
                ("principal", "Principal", str(loan.principal) if loan else ""),
                ("annual_rate", "Annual rate (0.05 = 5%)", str(loan.annual_rate) if loan else ""),
                ("periods", "Number of payments", str(loan.periods) if loan else "12"),
                ("first_payment", "First payment (YYYY-MM-DD)", loan.first_payment if loan else "")):
            edit = QLineEdit(default)
            self.fields[key] = edit
            form.addRow(label, edit)
        self.every = QComboBox()
        for count, label in FREQUENCIES:
            self.every.addItem(label, count)
        self.every.setCurrentIndex(self.every.findData(loan.payments_per_year if loan else 12))
        form.addRow("Paid", self.every)
        self.day_basis = QComboBox()
        for label, value in (("Per payment period", 0), ("Actual days / 360", 360), ("Actual days / 365", 365)):
            self.day_basis.addItem(label, value)
        self.day_basis.setCurrentIndex(self.day_basis.findData(loan.day_basis if loan else 0))
        form.addRow("Interest", self.day_basis)
        self.start_date = QLineEdit(loan.start_date if loan else "")
        form.addRow("Interest starts (YYYY-MM-DD)", self.start_date)
        self.rate_changes = QLineEdit("; ".join(f"{n} {rate} {source}" for n, rate, source in loan.rate_changes)
                                      if loan else "")
        self.rate_changes.setPlaceholderText("payment number, new rate, source; ...  e.g. 13 0.065 Lender notice")
        self.rate_changes.setAccessibleName("Rate changes")
        form.addRow("Rate changes", self.rate_changes)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def loan(self):
        text = {key: edit.text().strip() for key, edit in self.fields.items()}
        try:
            principal = Decimal(text["principal"])
            rate = Decimal(text["annual_rate"])
            periods = int(text["periods"])
        except (InvalidOperation, ValueError):
            raise LoanError("Principal, rate and periods must be numbers.") from None
        changes = []
        for part in filter(None, (p.strip() for p in self.rate_changes.text().split(";"))):
            pieces = part.split(maxsplit=2)
            try:
                changes.append((int(pieces[0]), Decimal(pieces[1]), pieces[2] if len(pieces) > 2 else ""))
            except (IndexError, ValueError, InvalidOperation):
                raise LoanError(f"Write each rate change as: payment number, new rate, source ({part!r}).") from None
        return LoanRecord(text["loan_id"], text["name"], principal, rate, periods,
                          self.every.currentData(), text["first_payment"], tuple(changes),
                          self.day_basis.currentData(), self.start_date.text().strip())


class LoanScheduleDialog(QDialog):
    """Every payment of one loan. The selected payment can be recorded in the books, once."""

    def __init__(self, workspace, loan, parent=None):
        super().__init__(parent)
        self.workspace, self.loan = workspace, loan
        self.setWindowTitle(f"{loan.name}: payments")
        self.resize(820, 560)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["No.", "Due", "Payment", "Interest", "Principal", "Balance", "Status"])
        self.table.setAccessibleName("Loan payments")
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self._show_due)
        self.paid_on = QLineEdit()
        self.loan_account = self._accounts(("LIABILITY",), "loan")
        self.interest_account = self._accounts(("EXPENSE",), "interest")
        self.paid_from = self._accounts(("BANK", "CASH", "CREDIT"), "")
        bank = next((a for a, _n, k in entry_service.accounts(workspace) if k == "BANK"), "")
        self.paid_from.setCurrentIndex(self.paid_from.findData(bank))
        self.fees, self.escrow = QLineEdit("0"), QLineEdit("0")
        self.fee_account = self._accounts(("EXPENSE",), "fee")
        self.escrow_account = self._accounts(("ASSET",), "escrow")
        form = QFormLayout()
        for label, field in (("Date paid (YYYY-MM-DD)", self.paid_on), ("Loan account", self.loan_account),
                             ("Interest account", self.interest_account), ("Paid from", self.paid_from),
                             ("Fees paid with it", self.fees), ("Fee account", self.fee_account),
                             ("Escrow paid with it", self.escrow), ("Escrow account", self.escrow_account)):
            form.addRow(label, field)
        self.record_button = QPushButton("Record selected payment")
        self.record_button.clicked.connect(self.record)
        self.statement_button = QPushButton("Check against the lender's statement")
        self.statement_button.clicked.connect(self.check_statement)
        self.rule_button = QPushButton("Approve automatic split for bank imports")
        self.rule_button.clicked.connect(self.approve_rule)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.table, 1)
        layout.addLayout(form)
        actions = QHBoxLayout()
        for button in (self.record_button, self.statement_button, self.rule_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        layout.addWidget(self.notice)
        self.refresh()

    def _accounts(self, kinds, word):
        box = QComboBox()
        box.addItem("Choose an account", "")
        for identity, name, kind in entry_service.accounts(self.workspace):
            if kind in kinds:
                box.addItem(name, identity)
        match = next((i for i in range(box.count()) if word and word in box.itemText(i).lower()), 0)
        box.setCurrentIndex(match)
        return box

    def refresh(self):
        self.rows = services.loan_schedule(self.workspace, self.loan.loan_id)
        self.table.setRowCount(len(self.rows))
        for at, row in enumerate(self.rows):
            values = [row["number"], row["due"] or "-"] + [f"{row[k]:,.2f}" for k in (
                "payment", "interest", "principal", "balance")] + ["In the books" if row["posted"] else "Not recorded"]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column in (0, 2, 3, 4, 5):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(at, column, item)
        self.table.resizeColumnsToContents()
        waiting = next((i for i, row in enumerate(self.rows) if not row["posted"]), None)
        if waiting is not None:
            self.table.selectRow(waiting)

    def _show_due(self):
        at = self.table.currentRow()
        if at >= 0:
            self.paid_on.setText(self.rows[at]["due"] or date.today().isoformat())
            self.record_button.setEnabled(not self.rows[at]["posted"])

    def record(self):
        at = self.table.currentRow()
        if at < 0:
            self.notice.setText("Select a payment first.")
            return
        number = self.rows[at]["number"]
        try:
            services.post_loan_payment(
                self.workspace, self.loan.loan_id, number, loan_account=self.loan_account.currentData(),
                interest_account=self.interest_account.currentData(), paid_from=self.paid_from.currentData(),
                posted_on=self.paid_on.text().strip(), fees=self.fees.text().strip() or "0",
                fee_account=self.fee_account.currentData(), escrow=self.escrow.text().strip() or "0",
                escrow_account=self.escrow_account.currentData())
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not recorded: {error}")
            return
        self.refresh()
        self.notice.setText(f"Payment {number} is in the books.")


    def check_statement(self, values=None):
        """Compare the selected payment with the lender's statement; values skips the form (tests)."""
        from aera.ui.asset_tools import _form_dialog
        at = self.table.currentRow()
        if at < 0:
            self.notice.setText("Select a payment first.")
            return
        if values is None:
            dialog, edits = _form_dialog(self, "Lender statement", (
                ("interest", "Interest on the statement", ""), ("principal", "Principal on the statement", ""),
                ("ending_balance", "Balance after it (optional)", ""),
                ("statement_date", "Statement date (YYYY-MM-DD)", date.today().isoformat()),
                ("source", "Statement", "")))
            if dialog.exec() != QDialog.Accepted:
                return
            values = {k: e.text().strip() for k, e in edits.items()}
        try:
            result = services.reconcile_loan_statement(
                self.workspace, self.loan.loan_id, self.rows[at]["number"], interest=values["interest"],
                principal=values["principal"], ending_balance=values.get("ending_balance") or None,
                statement_date=values["statement_date"], source=values["source"])
        except (ValueError, InvalidOperation) as error:
            self.notice.setText(f"Not checked: {error}")
            return
        self.notice.setText("The statement matches the schedule." if result["matched"] else
                            "The statement differs (statement less schedule): "
                            + ", ".join(f"{k} {v}" for k, v in result["differences"].items()) + ".")

    def approve_rule(self, values=None):
        from aera.ui.asset_tools import _form_dialog
        if values is None:
            dialog, edits = _form_dialog(self, "Automatic split", (
                ("amount", "Bank amount each time", ""), ("fees", "Fees in it", "0"), ("escrow", "Escrow in it", "0"),
                ("approved_by", "Approved by", ""), ("source", "From (loan document)", "")))
            if dialog.exec() != QDialog.Accepted:
                return
            values = {k: e.text().strip() for k, e in edits.items()}
        try:
            services.approve_loan_split_rule(self.workspace, self.loan.loan_id, **values)
        except (ValueError, InvalidOperation) as error:
            self.notice.setText(f"Not approved: {error}")
            return
        self.notice.setText(f"Bank payments of exactly {values['amount']} on this loan will be split automatically.")


class AssetsLoansPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Assets and loans</h2>"))
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.list_label = QLabel("")
        self.list_label.setWordWrap(True)
        layout.addWidget(self.list_label)
        self.list_label_loans = QLabel("")
        self.list_label_loans.setWordWrap(True)
        layout.addWidget(self.list_label_loans)

        asset_buttons = QHBoxLayout()
        for label, handler in (("New asset", self.new_asset), ("Edit asset", self.edit_asset),
                               ("Delete asset", self.delete_asset)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            asset_buttons.addWidget(button)
        layout.addLayout(asset_buttons)

        tool_buttons = QHBoxLayout()
        for label, handler in (("Property purchase", self.property_purchase), ("Tax depreciation", self.tax_depreciation),
                               ("Market value", self.market_value), ("Repair check", self.repair_check),
                               ("Leases", self.leases)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            tool_buttons.addWidget(button)
        layout.addLayout(tool_buttons)

        loan_buttons = QHBoxLayout()
        for label, handler in (("New loan", self.new_loan), ("Loan payments", self.loan_payments), ("Edit loan", self.edit_loan),
                               ("Delete loan", self.delete_loan)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            loan_buttons.addWidget(button)
        layout.addLayout(loan_buttons)
        layout.addStretch(1)
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def refresh(self):
        try:
            assets = services.list_assets(self.workspace)
        except Exception as error:
            self.list_label.setText(f"Could not read assets: {error}")
            assets = []
        if not assets:
            self.list_label.setText("No saved fixed assets.")
        else:
            try:
                values = {r["asset_id"]: r for r in services.market_value_report(self.workspace,
                                                                                 date.today().isoformat())}
            except Exception:
                values = {}
            lines = [f"{a.asset_id}: {a.description} (cost basis {a.cost_basis}"
                     + (f", market value {values[a.asset_id]['market_value']} on {values[a.asset_id]['as_of']}"
                        if values.get(a.asset_id, {}).get("market_value") is not None else "") + ")"
                     for a in assets]
            self.list_label.setText("\n".join(lines))
        try:
            loans = services.list_loans(self.workspace)
        except Exception as error:
            self.list_label_loans.setText(f"Could not read loans: {error}")
            return
        if not loans:
            self.list_label_loans.setText("No saved loans.")
        else:
            lines = [f"{l.loan_id}: {l.name} (principal {l.principal}, rate {l.annual_rate}, {l.periods} payments, "
                     f"{dict(FREQUENCIES)[l.payments_per_year].lower()})"
                     for l in loans]
            self.list_label_loans.setText("\n".join(lines))

    def _require_company(self):
        if self.workspace is None:
            QMessageBox.warning(self, "Assets and loans", "No company is open.")
            return False
        return True

    def _pick_asset(self, title):
        ids = [a.asset_id for a in services.list_assets(self.workspace)]
        if not ids:
            QMessageBox.information(self, title, "No saved fixed assets.")
            return None
        chosen, ok = QInputDialog.getItem(self, title, "Asset:", ids, 0, False)
        return chosen if ok else None

    def _pick_loan(self, title):
        ids = [l.loan_id for l in services.list_loans(self.workspace)]
        if not ids:
            QMessageBox.information(self, title, "No saved loans.")
            return None
        chosen, ok = QInputDialog.getItem(self, title, "Loan:", ids, 0, False)
        return chosen if ok else None

    def new_asset(self):
        if not self._require_company():
            return
        dialog = AssetDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            services.save_asset(self.workspace, dialog.asset())
        except (AssetError, ValueError) as error:
            QMessageBox.warning(self, "New asset", str(error))
            return
        self.refresh()

    def edit_asset(self):
        if not self._require_company():
            return
        asset_id = self._pick_asset("Edit asset")
        if asset_id is None:
            return
        current = next(a for a in services.list_assets(self.workspace) if a.asset_id == asset_id)
        dialog = AssetDialog(self, current)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            services.save_asset(self.workspace, dialog.asset())
        except (AssetError, ValueError) as error:
            QMessageBox.warning(self, "Edit asset", str(error))
            return
        self.refresh()

    def delete_asset(self):
        if not self._require_company():
            return
        asset_id = self._pick_asset("Delete asset")
        if asset_id is None:
            return
        services.delete_asset(self.workspace, asset_id)
        self.refresh()

    def new_loan(self):
        if not self._require_company():
            return
        dialog = LoanDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            services.save_loan(self.workspace, dialog.loan())
        except (LoanError, ValueError) as error:
            QMessageBox.warning(self, "New loan", str(error))
            return
        self.refresh()

    def edit_loan(self):
        if not self._require_company():
            return
        loan_id = self._pick_loan("Edit loan")
        if loan_id is None:
            return
        current = next(l for l in services.list_loans(self.workspace) if l.loan_id == loan_id)
        dialog = LoanDialog(self, current)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            services.save_loan(self.workspace, dialog.loan())
        except (LoanError, ValueError) as error:
            QMessageBox.warning(self, "Edit loan", str(error))
            return
        self.refresh()

    def loan_payments(self):
        if not self._require_company():
            return
        loan_id = self._pick_loan("Loan payments")
        if loan_id is not None:
            loan = next(l for l in services.list_loans(self.workspace) if l.loan_id == loan_id)
            LoanScheduleDialog(self.workspace, loan, self).exec()

    def delete_loan(self):
        if not self._require_company():
            return
        loan_id = self._pick_loan("Delete loan")
        if loan_id is None:
            return
        services.delete_loan(self.workspace, loan_id)
        self.refresh()

    def property_purchase(self):
        from aera.assets import PROPERTY_FIELDS
        from aera.ui.asset_tools import _form_dialog
        if not self._require_company():
            return
        dialog, edits = _form_dialog(self, "Property purchase", PROPERTY_FIELDS)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            land, building = services.add_real_property(self.workspace,
                                                        **{k: e.text().strip() for k, e in edits.items()})
        except (AssetError, ValueError, InvalidOperation) as error:
            QMessageBox.warning(self, "Property purchase", str(error))
            return
        self.refresh()
        QMessageBox.information(self, "Property purchase", f"Building {building.cost}, land {land.cost}. "
                                "The land is not depreciated.")

    def tax_depreciation(self):
        from aera.ui.asset_tools import TaxDepreciationDialog
        if self._require_company():
            TaxDepreciationDialog(self.workspace, self).exec()

    def market_value(self):
        from aera.ui.asset_tools import _form_dialog
        if not self._require_company():
            return
        asset_id = self._pick_asset("Market value")
        if asset_id is None:
            return
        dialog, edits = _form_dialog(self, "Market value", (
            ("value", "Value", ""), ("as_of", "As of (YYYY-MM-DD)", date.today().isoformat()),
            ("provider", "From (appraiser, dealer, quote service)", ""), ("source", "Reference", "")))
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            services.record_market_value(self.workspace, asset_id, **{k: e.text().strip() for k, e in edits.items()})
        except (ValueError, InvalidOperation) as error:
            QMessageBox.warning(self, "Market value", str(error))
            return
        self.refresh()

    def repair_check(self):
        from aera.ui.asset_tools import RepairCheckDialog
        RepairCheckDialog(self).exec()

    def leases(self):
        from aera.ui.asset_tools import LeasesDialog
        if self._require_company():
            LeasesDialog(self.workspace, self).exec()

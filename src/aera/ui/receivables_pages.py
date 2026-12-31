"""Customers and vendors, invoices and bills, payments and deposits.

Records stay unposted until their own post action succeeds; every screen says so. The itemized
invoice and bill editors live in aera.ui.document_editor and save through aera.itemized_documents.
Widgets call aera.ui.services (and itemized_documents) and show refusals verbatim; no balance
arithmetic happens here.
"""
from datetime import date
from decimal import Decimal
import uuid

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from aera import itemized_documents
from aera.party_book import LEDGER_NOTE, RecordError
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.document_editor import DocumentPreviewDialog, ItemizedDocumentDialog

NOT_POSTED = (f"Ledger: records are {LEDGER_NOTE} until posted with their button. "
              "A posted record shows its GnuCash transaction id.")
_KIND_NAMES = {"customer": "Customer", "vendor": "Vendor"}


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setSelectionMode(QTableWidget.SingleSelection)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    return table


def _fill(table, rows):
    table.setRowCount(0)
    for row in rows:
        index = table.rowCount()
        table.insertRow(index)
        for column, value in enumerate(row):
            item = QTableWidgetItem(str(value))
            if column == 0:
                item.setData(Qt.UserRole, value)
            table.setItem(index, column, item)
    table.resizeColumnsToContents()


def _party_names(workspace):
    return {p["id"]: p["name"] for p in services.list_parties(workspace)}


class PartyDialog(QDialog):
    """Create or edit one customer or vendor. A refusal keeps the dialog open with the message."""

    def __init__(self, workspace, parent=None, party=None):
        super().__init__(parent)
        self.workspace = workspace
        self.party = party
        self.setWindowTitle("Edit customer or vendor" if party else "New customer or vendor")
        self.kind = QComboBox()
        self.kind.addItem("Customer", "customer")
        self.kind.addItem("Vendor", "vendor")
        self.fields = {k: QLineEdit() for k in ("name", "address", "email", "phone", "default_terms",
                                                          "ship_to", "price_level", "sales_rep",
                                                          "form_1099", "w9_received")}
        self.fields["name"].setPlaceholderText("required")
        self.error = QLabel()
        self.error.setWordWrap(True)
        form = QFormLayout()
        form.addRow("Type", self.kind)
        for key, label in (("name", "Name"), ("address", "Address"), ("email", "Email"),
                           ("phone", "Phone"), ("default_terms", "Default terms"),
                           ("ship_to", "Ship to (if different)"), ("price_level", "Price level"),
                           ("sales_rep", "Sales rep"), ("form_1099", "1099 vendor (yes or no)"),
                           ("w9_received", "W-9 received on (YYYY-MM-DD)")):
            form.addRow(label, self.fields[key])
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.error)
        layout.addWidget(buttons)
        if party:
            self.kind.setCurrentIndex(self.kind.findData(party["kind"]))
            self.kind.setEnabled(False)  # a party's kind is fixed once saved
            for key, field in self.fields.items():
                field.setText(party.get(key, ""))

    def _save(self):
        values = {"kind": self.kind.currentData()}
        values.update({k: f.text() for k, f in self.fields.items()})
        try:
            services.save_party(self.workspace, values, party_id=self.party["id"] if self.party else None)
        except RecordError as error:
            self.error.setText(f"Not saved: {error}")
            return
        self.accept()


class HistoryPage(QWidget):
    """One customer or vendor: open balance, documents, payments and deposits from the saved records."""

    def __init__(self, workspace, party_id):
        super().__init__()
        self.workspace = workspace
        self.party_id = party_id
        self.header = QLabel()
        self.header.setWordWrap(True)
        self.documents = _table(["Number", "Type", "Date", "Total", "Balance", "Status", "Ledger"])
        self.payments = _table(["Document", "Payment", "Date", "Amount", "Ledger"])
        self.deposits = _table(["Deposit", "Fee", "Date", "Ledger"])
        self._payment_rows = []
        self._deposit_rows = []
        self.post_payment_button = QPushButton("Post selected payment to ledger")
        self.post_payment_button.clicked.connect(self.post_selected_payment)
        self.post_deposit_button = QPushButton("Post deposit to ledger")
        self.post_deposit_button.clicked.connect(self.post_selected_deposit)
        self.correct_button = QPushButton("Correct to gross basis")
        self.correct_button.clicked.connect(self.correct_selected_deposit)
        self._correction_commands = {}  # deposit id -> command id, kept so a retry adds nothing new
        self.post_notice = QLabel()
        self.post_notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.header)
        layout.addWidget(QLabel("Documents"))
        layout.addWidget(self.documents)
        layout.addWidget(QLabel("Payments"))
        layout.addWidget(self.payments)
        layout.addWidget(self.post_payment_button)
        layout.addWidget(self.post_notice)
        layout.addWidget(QLabel("Deposits"))
        layout.addWidget(self.deposits)
        layout.addWidget(self.post_deposit_button)
        layout.addWidget(self.correct_button)
        self.refresh()

    def refresh(self):
        try:
            history = services.party_history(self.workspace, self.party_id)
        except RecordError as error:
            self.header.setText(f"History not available: {error}")
            return
        party = history["party"]
        self.header.setText(
            f"<b>{party['name']}</b> ({_KIND_NAMES[party['kind']]})<br>"
            f"Open balance: {history['open_balance']}<br>{NOT_POSTED}")
        _fill(self.documents, [(d["id"], d["label"], d["posted_on"], d["total"], d["balance"], d["status"],
                                d["ledger"]) for d in history["documents"]])
        self._payment_rows = history["payments"]
        _fill(self.payments, [(p["doc_id"], p["payment_id"], p["posted_on"], p["amount"], p["ledger"])
                              for p in history["payments"]])
        self._deposit_rows = history["deposits"]
        _fill(self.deposits, [(d["deposit_id"], d["fee"], d["posted_on"], d["ledger"])
                              for d in history["deposits"]])


    def post_selected_payment(self):
        row = self.payments.currentRow()
        if row < 0 or row >= len(self._payment_rows):
            self._show_post("Select a payment in the table first.")
            return
        payment = self._payment_rows[row]
        try:
            link = services.post_payment(self.workspace, payment["doc_id"], payment["payment_id"])
        except RecordError as error:
            self._show_post(f"Not posted: {error}")
            return
        self._show_post(f"Payment {payment['payment_id']} posted to the ledger as transaction "
                        f"{link.native_transaction_id}.")
        self.refresh()

    def post_selected_deposit(self):
        row = self.deposits.currentRow()
        if row < 0 or row >= len(self._deposit_rows):
            self._show_post("Select a deposit in the table first.")
            return
        deposit = self._deposit_rows[row]
        try:
            link = services.post_deposit(self.workspace, deposit["deposit_id"])
        except RecordError as error:
            self._show_post(f"Deposit {deposit['deposit_id']} not posted: {error}")
            return
        self._show_post(f"Deposit {deposit['deposit_id']} posted to the ledger as transaction "
                        f"{link.native_transaction_id}.")
        self.refresh()

    def correct_selected_deposit(self):
        """Reverse a needs-review (net-basis) deposit and record it on the gross basis, after a reason and a
        confirmation that lists the reversal and the new deposit."""
        row = self.deposits.currentRow()
        if row < 0 or row >= len(self._deposit_rows):
            self._show_post("Select a deposit in the table first.")
            return
        deposit = self._deposit_rows[row]
        if not deposit.get("correctable"):
            self._show_post(f"Deposit {deposit['deposit_id']} does not need a correction. Nothing was changed.")
            return
        reason, ok = QInputDialog.getText(self, "Correct to gross basis",
                                          "Reason for the correction (required):")
        if not ok or not reason.strip():
            self._show_post("A reason is required. Nothing was changed.")
            return
        try:
            plan = services.preview_deposit_correction(self.workspace, deposit["deposit_id"])
        except RecordError as error:
            self._show_post(f"Not corrected: {error}")
            return
        applied = "; ".join(f"{doc} {amount}" for doc, amount in plan["applied"]) or "none"
        reversed_text = "; ".join(f"{doc} {amount}" for doc, amount in plan["reversed"]) or "none"
        text = (f"Reverse deposit {plan['deposit_id']} (gross {plan['gross']}, fee {plan['fee']}, "
                f"dated {plan['on']}).\n"
                f"Reversed applications on invoices: {reversed_text}.\n\n"
                "Record the same gross amount again as a new deposit (its id is assigned when confirmed): "
                f"applied to {applied}; unapplied {plan['unapplied']}.\n\n"
                "The old deposit stays in the file, marked as reversed and replaced.")
        answer = QMessageBox.question(self, "Correct to gross basis", text)
        if answer != QMessageBox.StandardButton.Yes:
            self._show_post("Correction cancelled. Nothing was changed.")
            return
        command_id = self._correction_commands.setdefault(deposit["deposit_id"], str(uuid.uuid4()))
        try:
            saved = services.correct_deposit(self.workspace, deposit["deposit_id"], command_id, reason)
        except RecordError as error:
            self._show_post(f"Not corrected: {error}")
            return
        self._correction_commands.pop(deposit["deposit_id"], None)
        self._show_post(f"Deposit {deposit['deposit_id']} reversed and replaced by "
                        f"{saved['replaced_by_deposit_id']}. New deposit: {saved['new_deposit_ledger']}")
        self.refresh()

    def _show_post(self, text):
        self.post_notice.setText(text)


class PartiesPage(QWidget):
    """Customer and vendor list with create, edit and history. Double-click opens the history."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.table = _table(["Name", "Type", "Email", "Phone", "Default terms"])
        self._party_ids = []
        self.table.doubleClicked.connect(lambda _index: self.open_history())
        self.new_button = QPushButton("New customer or vendor")
        self.edit_button = QPushButton("Edit")
        self.history_button = QPushButton("History")
        self.new_button.clicked.connect(self.new_party)
        self.edit_button.clicked.connect(self.edit_party)
        self.history_button.clicked.connect(self.open_history)
        self.active_button = QPushButton("Make inactive")
        self.active_button.clicked.connect(self.toggle_active)
        self.merge_button = QPushButton("Merge into...")
        self.merge_button.clicked.connect(self.merge_party)
        self.import_button = QPushButton("Import list...")
        self.import_button.clicked.connect(lambda _checked=False: self.import_list())
        self.show_inactive = QCheckBox("Show inactive")
        self.show_inactive.toggled.connect(lambda _on: self.refresh())
        self.table.itemSelectionChanged.connect(self._mark_active_button)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        buttons = QHBoxLayout()
        for button in (self.new_button, self.edit_button, self.history_button, self.merge_button, self.active_button,
                       self.import_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.show_inactive)
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        self.refresh()

    def _workspace(self):
        return self.window.workspace

    def import_list(self, path=None):
        """Customers and vendors from a CSV or QuickBooks IIF file."""
        from pathlib import Path
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Import customers, vendors, items or unpaid invoices", "",
                                                  "Lists (*.csv *.iif *.txt);;All files (*)")
            if not path:
                return
        try:
            data = Path(path).read_bytes()
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1252")  # QuickBooks Desktop writes Windows text
            added, skipped = services.import_parties(self._workspace(), text)
        except (ValueError, PermissionError, OSError) as error:
            self.notice.setText(str(error))
            return
        self.refresh()
        self.notice.setText(f"Added {added}. Already there: {skipped}.")

    def refresh(self):
        ws = self._workspace()
        if ws is None:
            self.table.setRowCount(0)
            self.notice.setText("No company is open. Open a company or load the demo company.")
            return
        parties = services.list_parties(ws, active_only=not self.show_inactive.isChecked())
        _fill(self.table, [(p["name"] + (" (inactive)" if p["inactive"] else ""), _KIND_NAMES[p["kind"]], p["email"], p["phone"], p["default_terms"])
                           for p in parties])
        self._party_ids = [p["id"] for p in parties]
        self.notice.setText("No customers or vendors yet." if not parties else "")

    def _selected_party(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._party_ids):
            self.notice.setText("Select a customer or vendor first.")
            return None
        return next(p for p in services.list_parties(self._workspace()) if p["id"] == self._party_ids[row])

    def _mark_active_button(self):
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        self.active_button.setText("Make active" if item is not None and item.text().endswith(" (inactive)")
                                   else "Make inactive")

    def toggle_active(self):
        party = self._selected_party()
        if party is None:
            return
        services.set_party_active(self._workspace(), party["id"], party["inactive"])
        self.window.refresh_receivables()
        self.notice.setText(f"{party['name']} is {'active again' if party['inactive'] else 'inactive'}." + (
            "" if party["inactive"] else " It is no longer offered for new invoices, bills or payments."))

    def merge_party(self):
        from aera.ui.shell import MergeDialog
        party = self._selected_party()
        if party is None:
            return
        choices = [(p["id"], p["name"]) for p in services.list_parties(self._workspace(), active_only=True)
                   if p["kind"] == party["kind"] and p["id"] != party["id"]]
        if not choices:
            self.notice.setText(f"There is no other active {party['kind']} to merge into.")
            return
        dialog = MergeDialog(party["name"], choices, "", self, title="Merge contacts",
                             moves=f"Every document, payment and deposit of '{party['name']}' moves to the "
                                   f"{party['kind']} you choose")
        if dialog.exec() == QDialog.Accepted:
            self.do_merge(party["id"], dialog.target.currentData())

    def do_merge(self, source, target):
        try:
            services.merge_parties(self._workspace(), source, target)
        except (ValueError, PermissionError) as error:
            self.notice.setText(f"Not merged: {error}")
            return
        self.window.refresh_receivables()
        self.refresh()
        self.notice.setText("Merged. Every document moved with it.")

    def new_party(self):
        dialog = PartyDialog(self._workspace(), self)
        if dialog.exec() == QDialog.Accepted:
            self.refresh()
            self.window.refresh_receivables()

    def edit_party(self):
        party = self._selected_party()
        if party is None:
            return
        dialog = PartyDialog(self._workspace(), self, party=party)
        if dialog.exec() == QDialog.Accepted:
            self.refresh()
            self.window.refresh_receivables()

    def open_history(self):
        party = self._selected_party()
        if party is None:
            return
        page = HistoryPage(self._workspace(), party["id"])
        self.window.tabs.addTab(page, f"History: {party['name']}")
        self.window.tabs.setCurrentWidget(page)


class PostingAccountsDialog(QDialog):
    """The accounts invoices, bills, payments and fees post to."""

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setWindowTitle("Accounts for invoices and bills")
        form = QFormLayout()
        self.boxes = {}
        for role, label, chosen, names in services.document_account_choices(workspace):
            box = QComboBox()
            box.addItem("Automatic (lowest code)", "")
            for name in names:
                box.addItem(name, name)
            box.setCurrentIndex(max(box.findData(chosen), 0))
            box.setAccessibleName(label)
            self.boxes[role] = box
            form.addRow(label, box)
        self.notice = QLabel("Credits and refunds reverse the accounts the original used. Posted entries do not change.")
        self.notice.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.notice)
        layout.addWidget(buttons)

    def save(self):
        try:
            services.save_document_accounts(self.workspace, {r: b.currentData() for r, b in self.boxes.items()})
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.accept()


class DocumentsPage(QWidget):
    """Create invoices (customers) and bills (vendors); record payments on a document and deposits from a
    customer. Every entry is refused with a visible message when incomplete; nothing is posted."""

    def choose_accounts(self):
        if self.window.workspace is not None:
            PostingAccountsDialog(self.window.workspace, self).exec()

    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(NOT_POSTED))

        create_box = QGroupBox("New invoice or bill")
        create_form = QFormLayout(create_box)
        self.doc_kind = QComboBox()
        self.doc_kind.addItem("Invoice (customer)", "AR")
        self.doc_kind.addItem("Bill (vendor)", "AP")
        self.doc_kind.currentIndexChanged.connect(lambda _i: self._fill_party_choices())
        self.doc_party = QComboBox()
        self.doc_date = QLineEdit(date.today().isoformat())
        self.doc_amount = QLineEdit()
        self.doc_amount.setPlaceholderText("0.00")
        self.doc_reference = QLineEdit()
        self.doc_reference.setPlaceholderText("Optional")
        create_button = QPushButton("Create")
        create_button.clicked.connect(self.create_document)
        create_form.addRow("Type", self.doc_kind)
        create_form.addRow("Party", self.doc_party)
        create_form.addRow("Date (YYYY-MM-DD)", self.doc_date)
        create_form.addRow("Amount", self.doc_amount)
        create_form.addRow("Vendor's bill number", self.doc_reference)
        create_form.addRow(create_button)
        self.create_notice = QLabel()
        self.create_notice.setWordWrap(True)
        create_form.addRow(self.create_notice)
        accounts_button = QPushButton("Accounts they post to...")
        accounts_button.clicked.connect(lambda _c=False: self.choose_accounts())
        create_form.addRow(accounts_button)

        self.table = _table(["Number", "Type", "Party", "Date", "Total", "Balance", "Status", "Ledger",
                             "Due", "Lifecycle"])
        self._doc_ids = []
        self._doc_party = {}
        self._party_ids = []
        self.table.setFixedHeight(180)

        pay_box = QGroupBox("Record payment on selected document")
        pay_form = QFormLayout(pay_box)
        self.pay_amount = QLineEdit()
        self.pay_amount.setPlaceholderText("0.00")
        self.pay_date = QLineEdit(date.today().isoformat())
        pay_button = QPushButton("Record payment")
        pay_button.clicked.connect(self.record_payment)
        pay_form.addRow("Amount", self.pay_amount)
        pay_form.addRow("Date (YYYY-MM-DD)", self.pay_date)
        pay_form.addRow(pay_button)
        for text, action in (("Credit note for this amount", self.record_credit),
                             ("Refund the last payment by this amount", self.record_refund)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, a=action: a())
            pay_form.addRow(button)
        self.return_lines = QLineEdit()
        self.return_lines.setPlaceholderText("line=quantity, such as 2=1")
        return_button = QPushButton("Return items on this invoice or bill")
        return_button.clicked.connect(self.record_return)
        pay_form.addRow("Returned", self.return_lines)
        pay_form.addRow(return_button)
        self.backup_account = QComboBox()
        backup_button = QPushButton("Pay bill with 24% backup withholding")
        backup_button.clicked.connect(self.record_backup_payment)
        pay_form.addRow("Withheld tax account", self.backup_account)
        pay_form.addRow(backup_button)
        self.pay_notice = QLabel()
        self.pay_notice.setWordWrap(True)
        pay_form.addRow(self.pay_notice)

        dep_box = QGroupBox("Record customer deposit")
        dep_form = QFormLayout(dep_box)
        self.dep_party = QComboBox()
        self.dep_gross = QLineEdit()
        self.dep_gross.setPlaceholderText("0.00")
        self.dep_fee = QLineEdit("0")
        self.dep_date = QLineEdit(date.today().isoformat())
        dep_button = QPushButton("Record deposit")
        dep_button.clicked.connect(self.record_deposit)
        dep_form.addRow("Customer", self.dep_party)
        dep_form.addRow("Gross amount", self.dep_gross)
        dep_form.addRow("Merchant fee", self.dep_fee)
        dep_form.addRow("Date (YYYY-MM-DD)", self.dep_date)
        dep_form.addRow(dep_button)
        self.dep_notice = QLabel()
        self.dep_notice.setWordWrap(True)
        dep_form.addRow(self.dep_notice)

        history_button = QPushButton("Party history for selected document")
        history_button.clicked.connect(self.open_history)
        post_button = QPushButton("Post selected to ledger")
        post_button.clicked.connect(self.post_selected)
        self.post_notice = QLabel()
        self.post_notice.setWordWrap(True)

        itemized_box = QGroupBox("Itemized invoices and bills")
        itemized_layout = QVBoxLayout(itemized_box)
        itemized_buttons = QHBoxLayout()
        self.itemized_invoice_button = QPushButton("New itemized invoice...")
        self.itemized_bill_button = QPushButton("New itemized bill...")
        self.itemized_edit_button = QPushButton("Open / edit selected...")
        self.itemized_preview_button = QPushButton("Preview / print selected...")
        self.itemized_void_button = QPushButton("Void unposted selected...")
        self.itemized_invoice_button.clicked.connect(lambda _c=False: self.new_itemized("AR"))
        self.itemized_bill_button.clicked.connect(lambda _c=False: self.new_itemized("AP"))
        self.itemized_edit_button.clicked.connect(lambda _c=False: self.open_selected_itemized())
        self.itemized_preview_button.clicked.connect(lambda _c=False: self.preview_selected())
        self.itemized_void_button.clicked.connect(lambda _c=False: self.void_selected())
        for button in (self.itemized_invoice_button, self.itemized_bill_button, self.itemized_edit_button,
                       self.itemized_preview_button, self.itemized_void_button):
            itemized_buttons.addWidget(button)
        itemized_buttons.addStretch(1)
        itemized_layout.addLayout(itemized_buttons)
        drafts_row = QHBoxLayout()
        drafts_row.addWidget(QLabel("Saved drafts:"))
        self.draft_choice = QComboBox()
        self.draft_choice.setAccessibleName("Saved itemized drafts")
        drafts_row.addWidget(self.draft_choice, 1)
        self.open_draft_button = QPushButton("Open draft")
        self.open_draft_button.clicked.connect(lambda _c=False: self.open_selected_draft())
        self.discard_draft_button = QPushButton("Discard draft")
        self.discard_draft_button.clicked.connect(lambda _c=False: self.discard_selected_draft())
        drafts_row.addWidget(self.open_draft_button)
        drafts_row.addWidget(self.discard_draft_button)
        itemized_layout.addLayout(drafts_row)
        itemized_hint = QLabel("Itemized documents use line accounts from the chart of accounts. A draft is not in "
                               "balances, aging or the ledger. An approved document is pending native until "
                               "posted; a posted one cannot be edited or voided here. Use a credit note or refund "
                               "for posted documents.")
        itemized_hint.setWordWrap(True)
        itemized_layout.addWidget(itemized_hint)
        self.itemized_notice = QLabel()
        self.itemized_notice.setWordWrap(True)
        itemized_layout.addWidget(self.itemized_notice)

        layout.addWidget(create_box)
        layout.addWidget(QLabel("Invoices and bills"))
        layout.addWidget(self.table)
        layout.addWidget(history_button)
        layout.addWidget(post_button)
        layout.addWidget(self.post_notice)
        layout.addWidget(pay_box)
        layout.addWidget(dep_box)
        layout.addWidget(itemized_box)
        layout.addStretch(1)
        self.refresh()

    def _workspace(self):
        return self.window.workspace

    def _fill_party_choices(self):
        ws = self._workspace()
        parties = services.list_parties(ws, active_only=True)
        wanted = "customer" if self.doc_kind.currentData() == "AR" else "vendor"
        self.doc_party.clear()
        for party in parties:
            if party["kind"] == wanted:
                self.doc_party.addItem(party["name"], party["id"])
        self.dep_party.clear()
        for party in parties:
            if party["kind"] == "customer":
                self.dep_party.addItem(party["name"], party["id"])

    def refresh(self):
        ws = self._workspace()
        self._fill_party_choices()
        self._refresh_drafts()
        if ws is None:
            self.table.setRowCount(0)
            return
        chosen = self.backup_account.currentData()
        self.backup_account.clear()
        for account_id, name in services.liability_accounts(ws):
            self.backup_account.addItem(name, account_id)
        self.backup_account.setCurrentIndex(max(0, self.backup_account.findData(chosen)))
        names = _party_names(ws)
        rows = services.list_documents(ws)
        extras = itemized_documents.list_extras(CompanyStore(ws.path))
        previous = self.table.currentRow()
        _fill(self.table, [(r["id"], r["label"] + (f" (no. {r['reference']})" if r["reference"] else ""), names.get(r["party_id"], r["party_id"]), r["posted_on"],
                            r["total"], r["balance"], r["status"], r["ledger"],
                            extras.get(r["id"], {}).get("due_date", ""),
                            extras.get(r["id"], {}).get("lifecycle_label", "")) for r in rows])
        self._doc_ids = [r["id"] for r in rows]
        self._doc_party = {r["id"]: r["party_id"] for r in rows}
        if 0 <= previous < len(rows):
            self.table.selectRow(previous)  # keep the chosen document across a refresh

    def _refresh_drafts(self):
        self.draft_choice.clear()
        ws = self._workspace()
        if ws is None:
            self.open_draft_button.setEnabled(False)
            self.discard_draft_button.setEnabled(False)
            return
        names = _party_names(ws)
        try:
            drafts = itemized_documents.list_drafts(CompanyStore(ws.path))
        except (ValueError, PermissionError):
            drafts = []
        for draft in drafts:
            number = draft.get("document_number") or "(auto number)"
            self.draft_choice.addItem(
                f"{itemized_documents.KIND_LABEL[draft['kind']]} {number} - "
                f"{names.get(draft.get('party_id'), '')} - total {draft.get('total', '')}", draft["draft_id"])
        has_drafts = bool(drafts)
        self.open_draft_button.setEnabled(has_drafts)
        self.discard_draft_button.setEnabled(has_drafts)

    def _selected_doc(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._doc_ids):
            self.pay_notice.setText("Select an invoice or bill in the table first.")
            return None
        return self._doc_ids[row]

    @staticmethod
    def _show(label, text):
        label.setText(text)

    def create_document(self):
        try:
            doc_id = services.create_document(self._workspace(), self.doc_kind.currentData(),
                                              self.doc_party.currentData(), self.doc_amount.text(),
                                              self.doc_date.text(), reference=self.doc_reference.text())
        except RecordError as error:
            self._show(self.create_notice, f"Not created: {error}")
            return
        self._show(self.create_notice, f"Created {doc_id}. {LEDGER_NOTE.capitalize()} until posted.")
        self.doc_amount.clear()
        self.doc_reference.clear()
        self.refresh()
        self.window.refresh_receivables()

    def record_payment(self):
        doc_id = self._selected_doc()
        if doc_id is None:
            return
        try:
            services.record_payment(self._workspace(), doc_id, self.pay_amount.text(), self.pay_date.text())
        except RecordError as error:
            self._show(self.pay_notice, f"Not recorded: {error}")
            return
        self._show(self.pay_notice, f"Payment recorded on {doc_id}. {LEDGER_NOTE.capitalize()} until posted.")
        self.pay_amount.clear()
        self.refresh()
        self.window.refresh_receivables()

    def record_credit(self):
        doc_id = self._selected_doc()
        if doc_id is not None:
            self._adjust(lambda: services.credit_document(self._workspace(), doc_id, self.pay_amount.text(),
                                                          self.pay_date.text()))

    def record_backup_payment(self):
        doc_id = self._selected_doc()
        if doc_id is not None:
            self._adjust(lambda: services.pay_bill_with_backup_withholding(
                self._workspace(), doc_id, self.pay_amount.text(), self.pay_date.text(),
                self.backup_account.currentData()))

    def record_return(self):
        """Stock returned on the selected invoice or bill, dated by the payment date box."""
        doc_id = self._selected_doc()
        if doc_id is not None:
            self._adjust(lambda: services.return_items(self._workspace(), doc_id, self.return_lines.text(),
                                                       self.pay_date.text()))

    def record_refund(self):
        doc_id = self._selected_doc()
        if doc_id is None:
            return
        payments = services.document_payments(self._workspace(), doc_id)
        if not payments:
            self._show(self.pay_notice, f"{doc_id} has no payment to refund.")
            return
        self._adjust(lambda: services.refund_document(self._workspace(), doc_id, payments[-1][0],
                                                      self.pay_amount.text(), self.pay_date.text()))

    def _adjust(self, action):
        try:
            identity = action()
        except RecordError as error:
            self._show(self.pay_notice, f"Not recorded: {error}")
            return
        self._show(self.pay_notice, f"{identity} recorded and posted.")
        self.pay_amount.clear()
        self.refresh()
        self.window.refresh_receivables()

    def record_deposit(self):
        try:
            result = services.record_deposit(self._workspace(), self.dep_party.currentData(),
                                             self.dep_gross.text(), self.dep_fee.text(), self.dep_date.text())
        except RecordError as error:
            self._show(self.dep_notice, f"Not recorded: {error}")
            return
        unapplied = Decimal(result["unapplied"])
        note = f" Unapplied, held on the account: {unapplied}." if unapplied else ""
        self._show(self.dep_notice, f"Deposit {result['deposit_id']} recorded. "
                                    f"{LEDGER_NOTE.capitalize()}.{note}")
        self.dep_gross.clear()
        self.refresh()
        self.window.refresh_receivables()

    def post_selected(self):
        doc_id = self._selected_doc()
        if doc_id is None:
            return
        try:
            link = services.post_document(self._workspace(), doc_id)
        except RecordError as error:
            self._show(self.post_notice, f"Not posted: {error}")
            return
        self._show(self.post_notice, f"{doc_id} posted to the ledger as transaction {link.native_transaction_id}.")
        self.refresh()
        self.window.refresh_receivables()

    # ---- itemized invoices and bills ------------------------------------------------------------

    def _selected_itemized_doc(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._doc_ids):
            self.itemized_notice.setText("Select an invoice or bill in the table first.")
            return None
        return self._doc_ids[row]

    def new_itemized(self, kind):
        ws = self._workspace()
        if ws is None:
            self.itemized_notice.setText("No company is open. Nothing was saved.")
            return None
        try:
            dialog = ItemizedDocumentDialog(ws, self, kind=kind, on_draft_saved=self._refresh_drafts)
        except ValueError as error:
            self.itemized_notice.setText(f"Itemized editor not available: {error}")
            return None
        dialog.exec()
        return self._after_itemized_dialog(dialog)

    def _after_itemized_dialog(self, dialog):
        self._refresh_drafts()
        if dialog.doc_id:
            self.refresh()
            self.window.refresh_receivables()
            for row, doc_id in enumerate(self._doc_ids):
                if doc_id == dialog.doc_id:
                    self.table.selectRow(row)
                    break
        if dialog.notice.text():
            self.itemized_notice.setText(dialog.notice.text())
        return dialog.doc_id

    def open_selected_itemized(self):
        ws = self._workspace()
        doc_id = self._selected_itemized_doc()
        if doc_id is None:
            return None
        store = CompanyStore(ws.path)
        if not itemized_documents.is_itemized(store, doc_id):
            self.itemized_notice.setText(f"{doc_id} is not itemized; it was recorded as a single amount. "
                                        "Use Preview / print selected to view it.")
            return None
        row = next(r for r in services.list_documents(ws) if r["id"] == doc_id)
        try:
            dialog = ItemizedDocumentDialog(ws, self, kind=row["kind"], doc_id=doc_id,
                                            on_draft_saved=self._refresh_drafts)
        except ValueError as error:
            self.itemized_notice.setText(f"Itemized editor not available: {error}")
            return None
        dialog.exec()
        return self._after_itemized_dialog(dialog)

    def preview_selected(self):
        ws = self._workspace()
        doc_id = self._selected_itemized_doc()
        if doc_id is None:
            return None
        dialog = DocumentPreviewDialog(ws, self, doc_id=doc_id)
        dialog.exec()
        if not dialog.to_text() and dialog.notice.text():
            self.itemized_notice.setText(dialog.notice.text())
        return dialog

    def do_void(self, doc_id, reason):
        """Void one unposted invoice or bill, after the caller has asked for a reason."""
        ws = self._workspace()
        if ws is None:
            self.itemized_notice.setText("No company is open. Nothing was changed.")
            return None
        try:
            services.require(ws, "delete")
            record = itemized_documents.void_document(CompanyStore(ws.path), doc_id, reason,
                                                      date.today().isoformat())
        except (ValueError, PermissionError) as error:
            self.itemized_notice.setText(f"Not voided: {error}")
            return None
        self.itemized_notice.setText(f"{record['id']} voided on {record['voided_on']}: {record['reason']}.")
        self.refresh()
        self.window.refresh_receivables()
        return record

    def void_selected(self):
        doc_id = self._selected_itemized_doc()
        if doc_id is None:
            return None
        reason, ok = QInputDialog.getText(self, "Void unposted document",
                                          f"Void {doc_id} before it is posted.\nReason (required):")
        if not ok:
            self.itemized_notice.setText("Void cancelled. Nothing was changed.")
            return None
        return self.do_void(doc_id, reason)

    def open_selected_draft(self):
        ws = self._workspace()
        draft_id = self.draft_choice.currentData()
        if ws is None or not draft_id:
            self.itemized_notice.setText("There are no saved drafts.")
            return None
        try:
            draft = itemized_documents.get_draft(CompanyStore(ws.path), draft_id)
            dialog = ItemizedDocumentDialog(ws, self, kind=draft["kind"], draft_id=draft_id,
                                            on_draft_saved=self._refresh_drafts)
        except ValueError as error:
            self.itemized_notice.setText(f"Draft not available: {error}")
            self._refresh_drafts()
            return None
        dialog.exec()
        return self._after_itemized_dialog(dialog)

    def discard_selected_draft(self):
        ws = self._workspace()
        draft_id = self.draft_choice.currentData()
        if ws is None or not draft_id:
            self.itemized_notice.setText("There are no saved drafts.")
            return None
        try:
            services.require(ws, "records")
            itemized_documents.drop_draft(CompanyStore(ws.path), draft_id)
        except (ValueError, PermissionError) as error:
            self.itemized_notice.setText(f"Not discarded: {error}")
            return None
        self.itemized_notice.setText("Draft discarded. Nothing was posted or changed in balances.")
        self._refresh_drafts()
        return draft_id

    def open_history(self):
        doc_id = self._selected_doc()
        if doc_id is None:
            return
        page = HistoryPage(self._workspace(), self._doc_party[doc_id])
        self.window.tabs.addTab(page, f"History: {doc_id}")
        self.window.tabs.setCurrentWidget(page)

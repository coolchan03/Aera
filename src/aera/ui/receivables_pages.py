"""Customers and vendors, invoices and bills, payments and deposits.

Records only: every screen states that nothing is posted to the ledger. Widgets call
aera.ui.services and show its refusals verbatim; no balance arithmetic happens here.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import uuid

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import document_pdf, email_send, party_book, sales_tax_store
from aera.email_send import EmailError
from aera.party_book import LEDGER_NOTE, RecordError
from aera.storage import CompanyStore
from aera.ui import entry_service, services


def _create_document(workspace, kind, party_id, amount, posted_on, terms=None, due_on=None, lines=None,
                     tax_rate_id=None, purchase_tax_percent=None, purchase_tax_account_id=None,
                     purchase_tax_source=None):
    """Create one document with terms, due date, optional lines, an optional sales tax rate (invoices)
    or a typed purchase tax percent, account and source (bills).
    Every refusal raises RecordError and saves nothing."""
    return services.create_document(workspace, kind, party_id, amount, posted_on, terms=terms, due_on=due_on,
                                     lines=lines, tax_rate_id=tax_rate_id,
                                     purchase_tax_percent=purchase_tax_percent,
                                     purchase_tax_account_id=purchase_tax_account_id,
                                     purchase_tax_source=purchase_tax_source)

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
        self.fields = {k: QLineEdit() for k in ("name", "address", "email", "phone", "default_terms")}
        self.fields["name"].setPlaceholderText("required")
        self.error = QLabel()
        self.error.setWordWrap(True)
        form = QFormLayout()
        form.addRow("Type", self.kind)
        for key, label in (("name", "Name"), ("address", "Address"), ("email", "Email"),
                           ("phone", "Phone"), ("default_terms", "Default terms")):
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

    def __init__(self, workspace, party_id, config_folder=None):
        super().__init__()
        self.workspace = workspace
        self.party_id = party_id
        self.config_folder = Path(config_folder) if config_folder else None
        self.header = QLabel()
        self.header.setWordWrap(True)
        self.documents = _table(["Number", "Type", "Date", "Total", "Balance", "Status", "Ledger"])
        self.payments = _table(["Document", "Payment", "Date", "Amount", "Ledger"])
        self.credits = _table(["Document", "Credit", "Amount"])
        self.deposits = _table(["Deposit", "Fee", "Date", "Ledger"])
        self._payment_rows = []
        self._credit_rows = []
        self._deposit_rows = []
        self.post_payment_button = QPushButton("Post selected payment to ledger")
        self.post_payment_button.clicked.connect(self.post_selected_payment)
        self.post_deposit_button = QPushButton("Post deposit to ledger")
        self.post_deposit_button.clicked.connect(self.post_selected_deposit)
        self.correct_button = QPushButton("Correct to gross basis")
        self.correct_button.clicked.connect(self.correct_selected_deposit)
        self.print_document_button = QPushButton("Print document PDF...")
        self.print_document_button.clicked.connect(self._on_print_document)
        self.print_statement_button = QPushButton("Print statement PDF...")
        self.print_statement_button.clicked.connect(self._on_print_statement)
        self.email_document_button = QPushButton("Email document...")
        self.email_document_button.clicked.connect(self._on_email_document)
        self.email_statement_button = QPushButton("Email statement...")
        self.email_statement_button.clicked.connect(self._on_email_statement)
        self.email_notice = QLabel()
        self.email_notice.setWordWrap(True)
        self.print_notice = QLabel()
        self.print_notice.setWordWrap(True)
        self._history_docs = []
        self._party = None
        self._correction_commands = {}  # deposit id -> command id, kept so a retry adds nothing new
        self.post_notice = QLabel()
        self.post_notice.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.header)
        layout.addWidget(QLabel("Documents"))
        layout.addWidget(self.documents)
        print_row = QHBoxLayout()
        print_row.addWidget(self.print_document_button)
        print_row.addWidget(self.print_statement_button)
        print_row.addWidget(self.email_document_button)
        print_row.addWidget(self.email_statement_button)
        print_row.addStretch(1)
        layout.addLayout(print_row)
        layout.addWidget(self.print_notice)
        layout.addWidget(self.email_notice)
        layout.addWidget(QLabel("Payments"))
        layout.addWidget(self.payments)
        layout.addWidget(self.post_payment_button)
        layout.addWidget(self.post_notice)
        layout.addWidget(QLabel("Credits"))
        layout.addWidget(self.credits)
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
        self._history_docs = list(history["documents"])
        self._party = dict(history["party"])
        _fill(self.documents, [(d.get("number") or d["id"], d["label"], d["posted_on"], d["total"],
                                d["balance"], d["status"], d["ledger"]) for d in self._history_docs])
        for index, d in enumerate(self._history_docs):
            self.documents.item(index, 0).setData(Qt.UserRole, d["id"])
        self._payment_rows = history["payments"]
        _fill(self.payments, [(p["doc_id"], p["payment_id"], p["posted_on"], p["amount"], p["ledger"])
                              for p in history["payments"]])
        self._credit_rows = history.get("credits", [])
        _fill(self.credits, [(c["doc_id"], c["credit_id"], c["amount"]) for c in self._credit_rows])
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

    # --- printed PDFs -------------------------------------------------------
    def _company_name(self):
        try:
            return CompanyStore(self.workspace.path).read().metadata.get("name", "") or ""
        except Exception:
            return ""

    def do_print_document(self, doc_id, path):
        """Write one invoice or bill PDF to path. Returns the path, or None when refused."""
        try:
            history = services.party_history(self.workspace, self.party_id)
        except RecordError as error:
            self.print_notice.setText(f"Not printed: {error}")
            return None
        document = next((d for d in history["documents"] if d["id"] == doc_id), None)
        if document is None:
            self.print_notice.setText(f"Not printed: no document {doc_id} for this party.")
            return None
        payments = [p for p in history["payments"] if p["doc_id"] == doc_id]
        try:
            data = document_pdf.invoice_pdf(self._company_name(), document, history["party"], payments)
            Path(path).write_bytes(data)
        except (OSError, ValueError, RuntimeError) as error:
            self.print_notice.setText(f"Not printed: {error}")
            return None
        self.print_notice.setText(f"PDF saved to {Path(path).name} ({document.get('number') or doc_id}).")
        return path

    def do_statement_pdf(self, party_id, path):
        """Write a statement PDF for one customer or vendor to path. Returns the path, or None."""
        try:
            history = services.party_history(self.workspace, party_id)
        except RecordError as error:
            self.print_notice.setText(f"Not printed: {error}")
            return None
        try:
            data = document_pdf.statement_pdf(self._company_name(), history["party"],
                                              history["documents"], date.today().isoformat())
            Path(path).write_bytes(data)
        except (OSError, ValueError, RuntimeError) as error:
            self.print_notice.setText(f"Not printed: {error}")
            return None
        self.print_notice.setText(f"Statement PDF saved to {Path(path).name}.")
        return path

    def _on_print_document(self):
        row = self.documents.currentRow()
        if row < 0 or row >= len(self._history_docs):
            self.print_notice.setText("Select a document in the table first. Nothing was printed.")
            return
        document = self._history_docs[row]
        number = document.get("number") or document["id"]
        path, _ = QFileDialog.getSaveFileName(self, "Print document PDF", f"{number}.pdf",
                                              "PDF files (*.pdf)")
        if path:
            self.do_print_document(document["id"], path)

    def _on_print_statement(self):
        name = (self._party or {}).get("name", "statement")
        safe = "".join(ch if ch.isalnum() or ch in "- _" else "_" for ch in name).strip() or "statement"
        path, _ = QFileDialog.getSaveFileName(self, "Print statement PDF", f"statement-{safe}.pdf",
                                              "PDF files (*.pdf)")
        if path:
            self.do_statement_pdf(self.party_id, path)

    # --- email --------------------------------------------------------------
    def do_email_document(self, doc_id, *, transport=None):
        """Email one saved invoice or bill to the party's saved address. Returns the send result or None."""
        if self.config_folder is None:
            self.email_notice.setText("Email settings folder is not available. Nothing was sent.")
            return None
        try:
            result = email_send.email_document(self.config_folder, CompanyStore(self.workspace.path),
                                               doc_id, transport=transport)
        except (EmailError, RecordError) as error:
            self.email_notice.setText(f"Not emailed: {error}")
            return None
        self.email_notice.setText(f"Emailed {doc_id} to {result['to']}.")
        return result

    def do_email_statement(self, party_id, *, transport=None):
        """Email a statement to the party's saved address. Returns the send result or None."""
        if self.config_folder is None:
            self.email_notice.setText("Email settings folder is not available. Nothing was sent.")
            return None
        try:
            result = email_send.email_statement(self.config_folder, CompanyStore(self.workspace.path),
                                                party_id, transport=transport)
        except (EmailError, RecordError) as error:
            self.email_notice.setText(f"Not emailed: {error}")
            return None
        self.email_notice.setText(f"Emailed statement to {result['to']}.")
        return result

    def _on_email_document(self):
        row = self.documents.currentRow()
        if row < 0 or row >= len(self._history_docs):
            self.email_notice.setText("Select a document in the table first. Nothing was sent.")
            return
        self.do_email_document(self._history_docs[row]["id"])

    def _on_email_statement(self):
        self.do_email_statement(self.party_id)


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
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        buttons = QHBoxLayout()
        for button in (self.new_button, self.edit_button, self.history_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        self.refresh()

    def _workspace(self):
        return self.window.workspace

    def refresh(self):
        ws = self._workspace()
        if ws is None:
            self.table.setRowCount(0)
            self.notice.setText("No company is open. Open a company or load the demo company.")
            return
        parties = services.list_parties(ws)
        _fill(self.table, [(p["name"], _KIND_NAMES[p["kind"]], p["email"], p["phone"], p["default_terms"])
                           for p in parties])
        self._party_ids = [p["id"] for p in parties]
        self.notice.setText("No customers or vendors yet." if not parties else "")

    def _selected_party(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._party_ids):
            self.notice.setText("Select a customer or vendor first.")
            return None
        return next(p for p in services.list_parties(self._workspace()) if p["id"] == self._party_ids[row])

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
        page = HistoryPage(self._workspace(), party["id"], getattr(self.window, "config_folder", None))
        self.window.tabs.addTab(page, f"History: {party['name']}")
        self.window.tabs.setCurrentWidget(page)


class CreditDialog(QDialog):
    """Amount and date for one credit memo on the selected invoice or bill."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Record credit memo")
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("0.00")
        self.posted_on = QLineEdit(date.today().isoformat())
        form = QFormLayout()
        form.addRow("Amount", self.amount)
        form.addRow("Date (YYYY-MM-DD)", self.posted_on)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(form)

    def values(self):
        return self.amount.text().strip(), self.posted_on.text().strip()


class DocumentsPage(QWidget):
    """Create invoices (customers) and bills (vendors); record payments on a document and deposits from a
    customer. Every entry is refused with a visible message when incomplete; nothing is posted."""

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
        self.doc_terms = QLineEdit()
        self.doc_terms.setPlaceholderText("blank uses the party's default terms, e.g. Net 30")
        self.doc_due = QLineEdit()
        self.doc_due.setPlaceholderText("optional YYYY-MM-DD; blank is worked out from the terms")
        self.doc_tax = QComboBox()
        self.doc_tax.setToolTip("Sales tax applies to invoices only. Rates and exemptions are set up on the "
                                "Sales tax page.")
        self.doc_purchase_percent = QLineEdit()
        self.doc_purchase_percent.setPlaceholderText("bills only, e.g. 8.25")
        self.doc_purchase_percent.setToolTip("Purchase tax applies to bills only. Type the vendor's percent, "
                                              "choose the tax account and give the rate's source.")
        self.doc_purchase_account = QComboBox()
        self.doc_purchase_source = QLineEdit()
        self.doc_purchase_source.setPlaceholderText("required with a percent: source of the rate")
        self.tax_hint = QLabel()
        self.tax_hint.setWordWrap(True)
        self.doc_kind.currentIndexChanged.connect(lambda _i: self._update_tax_controls())
        self.doc_party.currentIndexChanged.connect(lambda _i: self._update_tax_controls())
        self.doc_date.textChanged.connect(lambda _t: self._update_tax_controls())
        self.line_table = QTableWidget(0, 2)
        self.line_table.setHorizontalHeaderLabels(["Description", "Amount"])
        self.line_table.horizontalHeader().setStretchLastSection(True)
        self.line_table.verticalHeader().setVisible(False)
        self.line_table.setFixedHeight(110)
        self.line_table.itemChanged.connect(lambda _item: self.update_line_total())
        self.line_total = QLabel("Line total: 0.00")
        add_line_button = QPushButton("Add line")
        remove_line_button = QPushButton("Remove line")
        add_line_button.clicked.connect(lambda: self.add_line())
        remove_line_button.clicked.connect(self.remove_line)
        create_button = QPushButton("Create")
        create_button.clicked.connect(self.create_document)
        create_form.addRow("Type", self.doc_kind)
        create_form.addRow("Party", self.doc_party)
        create_form.addRow("Date (YYYY-MM-DD)", self.doc_date)
        create_form.addRow("Amount (blank adds up the lines)", self.doc_amount)
        create_form.addRow("Terms", self.doc_terms)
        create_form.addRow("Due date (YYYY-MM-DD)", self.doc_due)
        create_form.addRow("Sales tax (invoices only)", self.doc_tax)
        create_form.addRow("Purchase tax % (bills only)", self.doc_purchase_percent)
        create_form.addRow("Purchase tax account (bills only)", self.doc_purchase_account)
        create_form.addRow("Purchase tax source (bills only)", self.doc_purchase_source)
        create_form.addRow("", self.tax_hint)
        create_form.addRow("Line items (optional)", self.line_table)
        line_buttons = QHBoxLayout()
        line_buttons.addWidget(add_line_button)
        line_buttons.addWidget(remove_line_button)
        line_buttons.addWidget(self.line_total)
        line_buttons.addStretch(1)
        create_form.addRow(line_buttons)
        create_form.addRow(create_button)
        self.create_notice = QLabel()
        self.create_notice.setWordWrap(True)
        create_form.addRow(self.create_notice)

        self.table = _table(["Number", "Type", "Party", "Date", "Total", "Balance", "Status", "Ledger"])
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
        credit_button = QPushButton("Record credit memo...")
        credit_button.clicked.connect(self._on_record_credit)
        self.credit_notice = QLabel()
        self.credit_notice.setWordWrap(True)
        self.post_notice = QLabel()
        self.post_notice.setWordWrap(True)
        layout.addWidget(create_box)
        layout.addWidget(QLabel("Invoices and bills"))
        layout.addWidget(self.table)
        layout.addWidget(history_button)
        layout.addWidget(post_button)
        layout.addWidget(credit_button)
        layout.addWidget(self.post_notice)
        layout.addWidget(self.credit_notice)
        layout.addWidget(pay_box)
        layout.addWidget(dep_box)
        layout.addStretch(1)
        self.refresh()

    def _workspace(self):
        return self.window.workspace

    def _fill_party_choices(self):
        ws = self._workspace()
        parties = services.list_parties(ws)
        wanted = "customer" if self.doc_kind.currentData() == "AR" else "vendor"
        self.doc_party.clear()
        for party in parties:
            if party["kind"] == wanted:
                self.doc_party.addItem(party["name"], party["id"])
        self.dep_party.clear()
        for party in parties:
            if party["kind"] == "customer":
                self.dep_party.addItem(party["name"], party["id"])

    def _fill_tax_choices(self):
        """Active saved sales tax rates for invoices and the chart accounts for bill purchase tax."""
        ws = self._workspace()
        self.doc_tax.clear()
        self.doc_tax.addItem("No sales tax", None)
        self.doc_purchase_account.clear()
        self.doc_purchase_account.addItem("(not set)", "")
        if ws is None:
            return
        for rate in sales_tax_store.list_rates(CompanyStore(ws.path), active_only=True):
            self.doc_tax.addItem(f"{rate['name']} ({rate['rate_percent']}%)", rate["rate_id"])
        try:
            accounts = entry_service.accounts(ws)
        except Exception:
            accounts = []
        for acct_id, name, _type in accounts:
            self.doc_purchase_account.addItem(f"{name} ({acct_id})", acct_id)

    def _update_tax_controls(self):
        """Sales tax is for invoices only; purchase tax fields are for bills only. Show the right hint."""
        ws = self._workspace()
        is_invoice = self.doc_kind.currentData() == "AR"
        self.doc_tax.setEnabled(is_invoice)
        for widget in (self.doc_purchase_percent, self.doc_purchase_account, self.doc_purchase_source):
            widget.setEnabled(not is_invoice)
        hint = ""
        if ws is not None and is_invoice and self.doc_party.currentData():
            try:
                exemption = sales_tax_store.customer_exempt_on(
                    CompanyStore(ws.path), self.doc_party.currentData(), self.doc_date.text())
            except sales_tax_store.SalesTaxStoreError:
                exemption = None
            if exemption is not None:
                hint = (f"Exemption certificate {exemption['certificate']} is on file for this customer "
                        "on this date; leave the tax rate blank.")
        elif not is_invoice:
            hint = ("Bills use a typed purchase tax percent with an account and a source. "
                    "Leave the percent blank when the vendor charges no tax. No saved rate is applied.")
        self.tax_hint.setText(hint)

    def refresh(self):
        ws = self._workspace()
        self._fill_tax_choices()
        self._fill_party_choices()
        self._update_tax_controls()
        if ws is None:
            self.table.setRowCount(0)
            return
        names = _party_names(ws)
        rows = services.list_documents(ws)
        previous = self.table.currentRow()
        _fill(self.table, [(r.get("number") or r["id"], r["label"], names.get(r["party_id"], r["party_id"]),
                            r["posted_on"], r["total"], r["balance"], r["status"], r["ledger"])
                           for r in rows])
        self._doc_ids = [r["id"] for r in rows]
        self._doc_party = {r["id"]: r["party_id"] for r in rows}
        for index, r in enumerate(rows):
            self.table.item(index, 0).setData(Qt.UserRole, r["id"])
        if 0 <= previous < len(rows):
            self.table.selectRow(previous)  # keep the chosen document across a refresh

    def _selected_doc(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._doc_ids):
            self.pay_notice.setText("Select an invoice or bill in the table first.")
            return None
        return self._doc_ids[row]

    @staticmethod
    def _show(label, text):
        label.setText(text)

    def add_line(self, description="", amount=""):
        row = self.line_table.rowCount()
        self.line_table.insertRow(row)
        self.line_table.setItem(row, 0, QTableWidgetItem(str(description or "")))
        self.line_table.setItem(row, 1, QTableWidgetItem(str(amount or "")))
        self.update_line_total()

    def remove_line(self):
        row = self.line_table.currentRow()
        if row >= 0:
            self.line_table.removeRow(row)
        self.update_line_total()

    def line_items(self):
        """(description, amount text) for each line row that is not completely blank."""
        rows = []
        for row in range(self.line_table.rowCount()):
            description = self.line_table.item(row, 0).text().strip() if self.line_table.item(row, 0) else ""
            amount = self.line_table.item(row, 1).text().strip() if self.line_table.item(row, 1) else ""
            if description or amount:
                rows.append((description, amount))
        return rows

    def update_line_total(self):
        total = Decimal("0")
        ok = True
        for _description, amount in self.line_items():
            try:
                total += Decimal(amount)
            except (InvalidOperation, ValueError):
                ok = False
        self.line_total.setText(f"Line total: {total:.2f}" if ok else "Line total: not a number")

    def create_document(self):
        lines = self.line_items()
        amount = self.doc_amount.text()
        if lines and not amount.strip():
            try:
                amount = str(sum((Decimal(a) for _d, a in lines), Decimal("0")))
            except (InvalidOperation, ValueError):
                amount = self.doc_amount.text()  # let the record rules refuse it
        is_bill = self.doc_kind.currentData() == "AP"
        tax_rate_id = self.doc_tax.currentData() if not is_bill else None
        purchase_percent = self.doc_purchase_percent.text() if is_bill else None
        purchase_account = (self.doc_purchase_account.currentData() or "") if is_bill else None
        purchase_source = self.doc_purchase_source.text() if is_bill else None
        try:
            doc_id = _create_document(self._workspace(), self.doc_kind.currentData(),
                                      self.doc_party.currentData(), amount, self.doc_date.text(),
                                      terms=self.doc_terms.text(), due_on=self.doc_due.text(),
                                      lines=lines or None, tax_rate_id=tax_rate_id,
                                      purchase_tax_percent=purchase_percent,
                                      purchase_tax_account_id=purchase_account,
                                      purchase_tax_source=purchase_source)
        except RecordError as error:
            self._show(self.create_notice, f"Not created: {error}")
            return
        self._show(self.create_notice, f"Created {doc_id}. {LEDGER_NOTE.capitalize()} until posted.")
        self.doc_amount.clear()
        self.doc_terms.clear()
        self.doc_due.clear()
        self.doc_purchase_percent.clear()
        self.doc_purchase_source.clear()
        self.doc_purchase_account.setCurrentIndex(0)
        self.line_table.setRowCount(0)
        self.update_line_total()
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

    def record_credit(self, doc_id, amount, posted_on=None):
        """Record one credit memo on an invoice or bill. Returns the saved credit, or None on refusal."""
        try:
            result = services.record_credit(self._workspace(), doc_id, amount, posted_on)
        except RecordError as error:
            self._show(self.credit_notice, f"Not recorded: {error}")
            return None
        self._show(self.credit_notice, f"Credit {result['credit_id']} recorded on {doc_id}. "
                                       f"{LEDGER_NOTE.capitalize()} until posted.")
        self.refresh()
        self.window.refresh_receivables()
        return result

    def _on_record_credit(self):
        doc_id = self._selected_doc()
        if doc_id is None:
            return
        dialog = CreditDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        amount, posted_on = dialog.values()
        self.record_credit(doc_id, amount, posted_on)

    def open_history(self):
        doc_id = self._selected_doc()
        if doc_id is None:
            return
        page = HistoryPage(self._workspace(), self._doc_party[doc_id],
                           getattr(self.window, "config_folder", None))
        self.window.tabs.addTab(page, f"History: {doc_id}")
        self.window.tabs.setCurrentWidget(page)

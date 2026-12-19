"""Donations screen: donors, gifts, fund totals, printable receipts and giving statements.

Donors and gifts are saved inside the company file's "nonprofit" record group
(aera.nonprofit_store). A gift stays a record only until you use Post gift to ledger; that posts
one balanced journal (debit the gift's deposit account, credit its revenue account). Receipts and
year-end giving statements are PDFs the user saves through the buttons. The demo company stores
its records in its own demo file and stays labelled [DEMO].
"""
from datetime import date
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import nonprofit_pdf, nonprofit_store
from aera.nonprofit_store import NonprofitError
from aera.storage import CompanyStore
from aera.ui import entry_service

STATUS = ("Donor and gift records are saved inside this company file. A gift is posted to the ledger only "
          "when you use Post gift to ledger. Receipts and giving statements are PDFs you save yourself.")
DONOR_COLUMNS = ("Name", "Email", "Phone", "Gifts total")
GIFT_COLUMNS = ("Receipt", "Date", "Donor", "Fund", "Restriction", "Method", "Amount", "Posted")
PDF_FILTER = "PDF files (*.pdf)"


class DonorDialog(QDialog):
    """New or edited donor: name, address, email and phone."""

    def __init__(self, donor=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit donor" if donor is not None else "New donor")
        form = QFormLayout(self)
        self.fields = {key: QLineEdit() for key in ("name", "address", "email", "phone")}
        self.fields["name"].setPlaceholderText("required")
        for key, label in (("name", "Name"), ("address", "Address"), ("email", "Email"),
                           ("phone", "Phone")):
            form.addRow(label, self.fields[key])
        if donor is not None:
            for key, field in self.fields.items():
                field.setText(str(donor.get(key, "")))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {key: field.text() for key, field in self.fields.items()}


def _fill_accounts(combo, accounts, selected=""):
    """Fill an account combo with a (not set) choice first, then the given accounts."""
    combo.addItem("(not set)", "")
    for acct_id, name, _type in accounts or ():
        combo.addItem(f"{name} ({acct_id})", acct_id)
    if selected:
        index = combo.findData(selected)
        if index < 0:
            combo.addItem(f"{selected} (current)", selected)
            index = combo.findData(selected)
        combo.setCurrentIndex(index)


class GiftDialog(QDialog):
    """New gift: donor, date, amount, fund, restriction, method, optional note and posting accounts."""

    def __init__(self, donors, parent=None, accounts=None):
        super().__init__(parent)
        self.setWindowTitle("New gift")
        form = QFormLayout(self)
        self.donor = QComboBox()
        for donor in donors:
            self.donor.addItem(f"{donor['name']} ({donor['donor_id']})", donor["donor_id"])
        self.date = QLineEdit(date.today().isoformat())
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("0.00")
        self.fund = QLineEdit("General")
        self.restriction = QComboBox()
        for value in nonprofit_store.RESTRICTIONS:
            self.restriction.addItem(value, value)
        self.method = QComboBox()
        for value in nonprofit_store.METHODS:
            self.method.addItem(value, value)
        self.note = QLineEdit()
        self.deposit_account = QComboBox()
        self.revenue_account = QComboBox()
        _fill_accounts(self.deposit_account, accounts)
        _fill_accounts(self.revenue_account, accounts)
        for label, widget in (("Donor", self.donor), ("Date (YYYY-MM-DD)", self.date), ("Amount", self.amount),
                              ("Fund", self.fund), ("Restriction", self.restriction), ("Method", self.method),
                              ("Note (optional)", self.note),
                              ("Deposit account (posting, optional)", self.deposit_account),
                              ("Revenue account (posting, optional)", self.revenue_account)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"donor_id": self.donor.currentData() or "", "date": self.date.text().strip(),
                "amount": self.amount.text().strip(), "fund": self.fund.text(), "restriction": self.restriction.currentData(),
                "method": self.method.currentData(), "note": self.note.text(),
                "deposit_account_id": self.deposit_account.currentData() or "",
                "revenue_account_id": self.revenue_account.currentData() or ""}


class GiftAccountsDialog(QDialog):
    """Set the posting accounts on one saved gift that is not posted yet."""

    def __init__(self, accounts, gift=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Gift posting accounts")
        form = QFormLayout(self)
        self.deposit_account = QComboBox()
        self.revenue_account = QComboBox()
        _fill_accounts(self.deposit_account, accounts, (gift or {}).get("deposit_account_id", ""))
        _fill_accounts(self.revenue_account, accounts, (gift or {}).get("revenue_account_id", ""))
        form.addRow("Deposit account (debit)", self.deposit_account)
        form.addRow("Revenue account (credit)", self.revenue_account)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return {"deposit_account_id": self.deposit_account.currentData() or "",
                "revenue_account_id": self.revenue_account.currentData() or ""}


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return table


def _year_totals_text(totals):
    if not totals:
        return "No gifts yet."
    lines = ["Fund totals (from saved gift records):"]
    for fund in sorted(totals):
        values = totals[fund]
        lines.append(f"  {fund}: total {values['total']:.2f} (unrestricted {values['unrestricted']:.2f}, "
                     f"temporarily restricted {values['temporarily restricted']:.2f}, "
                     f"permanently restricted {values['permanently restricted']:.2f})")
    return "\n".join(lines)


class DonationsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.donors = []
        self.gifts = []
        self.heading = QLabel("<h2>Donations and donors</h2>")
        self.status = QLabel(STATUS)
        self.status.setWordWrap(True)
        self.donor_table = _table(DONOR_COLUMNS)
        self.gift_table = _table(GIFT_COLUMNS)
        self.fund_totals = QLabel()
        self.fund_totals.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}
        row = QHBoxLayout()
        for label, handler in (("New donor...", self._on_new_donor), ("New gift...", self._on_new_gift),
                               ("Set posting accounts...", self._on_set_accounts),
                               ("Post gift to ledger", self._on_post_gift),
                               ("Print receipt...", self._on_print_receipt),
                               ("Print year-end statement...", self._on_print_statement)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            self.buttons[label] = button
            row.addWidget(button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.status)
        layout.addWidget(QLabel("Donors"))
        layout.addWidget(self.donor_table)
        layout.addWidget(QLabel("Gifts"))
        layout.addWidget(self.gift_table)
        layout.addWidget(self.fund_totals)
        layout.addLayout(row)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    def _store(self):
        ws = self.window.workspace
        if ws is None:
            raise NonprofitError("No company is open. Nothing was saved.")
        return CompanyStore(ws.path)

    def _accounts(self):
        ws = self.window.workspace
        if ws is None:
            return []
        try:
            return entry_service.accounts(ws)
        except Exception:
            return []

    def _org_name(self):
        ws = self.window.workspace
        return CompanyStore(ws.path).read().metadata.get("name", "") if ws is not None else ""

    def refresh(self):
        ws = self.window.workspace
        self.donor_table.setRowCount(0)
        self.gift_table.setRowCount(0)
        self.donors, self.gifts = [], []
        self.fund_totals.setText("")
        if ws is None:
            self.status.setText(STATUS)
            self.notice.setText("No company is open. Open or create a company to see its donors and gifts.")
            return
        self.status.setText(("[DEMO] " if ws.demo else "") + STATUS)
        try:
            store = CompanyStore(ws.path)
            self.donors = nonprofit_store.list_donors(store)
            self.gifts = nonprofit_store.list_gifts(store)
        except NonprofitError as error:
            self.notice.setText(f"Donations not available: {error}")
            return
        names = {donor["donor_id"]: donor["name"] for donor in self.donors}
        for donor in self.donors:
            total = sum((Decimal(str(gift["amount"])) for gift in self.gifts
                         if gift["donor_id"] == donor["donor_id"]), Decimal("0"))
            row = self.donor_table.rowCount()
            self.donor_table.insertRow(row)
            for column, value in enumerate((donor["name"], donor["email"], donor["phone"], f"{total:.2f}")):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, donor["donor_id"])
                self.donor_table.setItem(row, column, cell)
        for gift in self.gifts:
            row = self.gift_table.rowCount()
            self.gift_table.insertRow(row)
            values = (gift["receipt_number"], gift["date"], names.get(gift["donor_id"], gift["donor_id"]),
                      gift["fund"], gift["restriction"], gift["method"], gift["amount"],
                      "Posted" if gift.get("posted") else "")
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, gift["gift_id"])
                self.gift_table.setItem(row, column, cell)
        self.donor_table.resizeColumnsToContents()
        self.gift_table.resizeColumnsToContents()
        self.fund_totals.setText(_year_totals_text(nonprofit_store.totals_by_fund(self.gifts)))
        self.notice.setText("" if (self.donors or self.gifts) else "No donors or gifts saved yet.")

    def _find_donor(self, donor_id):
        match = next((donor for donor in self.donors if donor["donor_id"] == donor_id), None)
        if match is None:
            raise NonprofitError("Choose a donor that exists in this company. Nothing was done.")
        return match

    def _find_gift(self, gift_id):
        match = next((gift for gift in self.gifts if gift["gift_id"] == gift_id), None)
        if match is None:
            raise NonprofitError("Choose a gift that exists in this company. Nothing was done.")
        return match

    def _selected_donor(self):
        row = self.donor_table.currentRow()
        if row < 0:
            raise NonprofitError("Select a donor first. Nothing was done.")
        return self._find_donor(self.donor_table.item(row, 0).data(Qt.UserRole))

    def _selected_gift(self):
        row = self.gift_table.currentRow()
        if row < 0:
            raise NonprofitError("Select a gift first. Nothing was done.")
        return self._find_gift(self.gift_table.item(row, 0).data(Qt.UserRole))

    # --- actions (dialogs only choose values; the do_* methods do the work) ----
    def do_save_donor(self, fields, donor_id=None):
        try:
            donor = nonprofit_store.save_donor(self._store(), fields, donor_id=donor_id)
        except (NonprofitError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Donor not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Donor saved in the company file: {donor['name']}.")
        return donor

    def do_create_gift(self, fields):
        try:
            gift = nonprofit_store.create_gift(self._store(), fields)
        except (NonprofitError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Gift not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Gift saved with receipt number {gift['receipt_number']}. "
                            "It is not posted to the ledger.")
        return gift

    def do_set_gift_accounts(self, gift_id, deposit_account_id, revenue_account_id):
        try:
            gift = nonprofit_store.set_gift_posting_accounts(self._store(), gift_id,
                                                             deposit_account_id, revenue_account_id)
        except (NonprofitError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Posting accounts not saved: {error}")
            return None
        self.refresh()
        self.notice.setText(f"Posting accounts saved for gift {gift['receipt_number']}.")
        return gift

    def do_post_gift(self, gift_id):
        """Post one saved gift to the ledger. Returns the result dict or None on refusal."""
        ws = self.window.workspace
        if ws is None:
            self.notice.setText("No company is open. Nothing was posted.")
            return None
        try:
            result = nonprofit_store.post_gift(self._store(), gift_id, service=ws.service)
        except (NonprofitError, ValueError) as error:
            self.refresh()
            self.notice.setText(f"Gift not posted: {error}")
            return None
        self.refresh()
        gift = next((g for g in self.gifts if g["gift_id"] == gift_id), None)
        number = gift["receipt_number"] if gift is not None else gift_id
        if result["already_posted"]:
            self.notice.setText(f"Gift {number} was already posted (journal {result['command_id']}).")
        else:
            self.notice.setText(f"Gift {number} posted (journal {result['command_id']}).")
        return result

    def do_receipt_pdf(self, gift_id, path):
        """Write the receipt PDF for one saved gift to path. Returns path or None on refusal."""
        try:
            store = self._store()
            gift = self._find_gift(gift_id)
            donor = self._find_donor(gift["donor_id"])
            data = nonprofit_pdf.receipt_pdf(self._org_name(), donor, gift)
            with open(path, "wb") as handle:
                handle.write(data)
        except (NonprofitError, ValueError, OSError) as error:
            self.notice.setText(f"Receipt not saved: {error}")
            return None
        self.notice.setText(f"Receipt PDF saved to {path}.")
        return path

    def do_statement_pdf(self, donor_id, year, path):
        """Write the year-end giving statement PDF for one donor and year to path."""
        try:
            store = self._store()
            donor = self._find_donor(donor_id)
            text_year = str(year).strip()
            if not text_year.isdigit() or len(text_year) != 4:
                raise NonprofitError("Year must be four digits, for example 2026. Nothing was saved.")
            gifts = nonprofit_store.donor_gifts(self.gifts, donor_id, text_year)
            data = nonprofit_pdf.statement_pdf(self._org_name(), donor, gifts, text_year)
            with open(path, "wb") as handle:
                handle.write(data)
        except (NonprofitError, ValueError, OSError) as error:
            self.notice.setText(f"Statement not saved: {error}")
            return None
        self.notice.setText(f"Giving statement PDF saved to {path}.")
        return path

    # --- dialogs ----------------------------------------------------------
    def _on_new_donor(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        dialog = DonorDialog(None, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_save_donor(dialog.values())

    def _on_new_gift(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        if not self.donors:
            self.notice.setText("Add a donor first. Nothing was saved.")
            return
        dialog = GiftDialog(self.donors, self, accounts=self._accounts())
        if dialog.exec() == QDialog.Accepted:
            self.do_create_gift(dialog.values())

    def _on_set_accounts(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was saved.")
            return
        try:
            gift = self._selected_gift()
        except NonprofitError as error:
            self.notice.setText(str(error))
            return
        dialog = GiftAccountsDialog(self._accounts(), gift, self)
        if dialog.exec() == QDialog.Accepted:
            values = dialog.values()
            self.do_set_gift_accounts(gift["gift_id"], values["deposit_account_id"],
                                      values["revenue_account_id"])

    def _on_post_gift(self):
        if self.window.workspace is None:
            self.notice.setText("No company is open. Nothing was posted.")
            return
        try:
            gift = self._selected_gift()
        except NonprofitError as error:
            self.notice.setText(str(error))
            return
        self.do_post_gift(gift["gift_id"])

    def _on_print_receipt(self):
        try:
            gift = self._selected_gift()
        except NonprofitError as error:
            self.notice.setText(str(error))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Print donation receipt", f"{gift['receipt_number']}.pdf",
                                              PDF_FILTER)
        if path:
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            self.do_receipt_pdf(gift["gift_id"], path)

    def _on_print_statement(self):
        try:
            donor = self._selected_donor()
        except NonprofitError as error:
            self.notice.setText(str(error))
            return
        year, ok = QInputDialog.getInt(self, "Print year-end statement", "Year:", date.today().year, 2000, 2100)
        if not ok:
            return
        safe = "".join(ch if ch.isalnum() or ch in "- _" else "_" for ch in donor["name"]).strip() or "donor"
        path, _ = QFileDialog.getSaveFileName(self, "Print giving statement", f"giving-{year}-{safe}.pdf", PDF_FILTER)
        if path:
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            self.do_statement_pdf(donor["donor_id"], year, path)

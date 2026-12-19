"""Purchases screen: purchase orders, vendor credits and paid-now expenses.

Purchase orders never post: converting one creates a real bill. Vendor credits reduce a bill through
the saved receivables book or stay unapplied. Expenses post one balanced journal through the common
posting boundary and are voided by posting the reversal. Widgets call aera.purchases; refusals are
shown in the notice line and nothing is saved on refusal.
"""
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import email_send, party_book, purchase_order_pdf, purchases
from aera.email_send import EmailError
from aera.purchases import PurchaseError
from aera.storage import CompanyStore
from aera.ui import entry_service

ACTOR = "aera-desktop-purchases"
PO_COLUMNS = ("Number", "Vendor", "Date", "Total", "Status", "Bill")
CREDIT_COLUMNS = ("Credit", "Vendor", "Date", "Amount", "Bill")
EXPENSE_COLUMNS = ("Number", "Date", "Payee", "Total", "Status")
NOTE = ("Purchase orders do not post until converted to a bill. Vendor credits reduce a bill's open "
        "balance. Expenses post one balanced journal through the posting boundary; a void posts the reversal.")


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return table


def _line_table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setFixedHeight(120)
    return table


class PurchaseOrderDialog(QDialog):
    """New purchase order: vendor, date, terms, due date and lines with a running total."""

    def __init__(self, vendors, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New purchase order")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.vendor = QComboBox()
        for vendor in vendors:
            self.vendor.addItem(vendor["name"], vendor["id"])
        self.date = QLineEdit(date.today().isoformat())
        self.terms = QLineEdit()
        self.terms.setPlaceholderText("optional, e.g. Net 30")
        self.due = QLineEdit()
        self.due.setPlaceholderText("optional YYYY-MM-DD; blank is worked out from the terms")
        form.addRow("Vendor", self.vendor)
        form.addRow("Date", self.date)
        form.addRow("Terms", self.terms)
        form.addRow("Due date", self.due)
        layout.addLayout(form)
        self.lines = _line_table(["Description", "Amount"])
        self.lines.itemChanged.connect(lambda _item: self._total())
        layout.addWidget(self.lines)
        row = QHBoxLayout()
        add = QPushButton("Add line")
        remove = QPushButton("Remove line")
        add.clicked.connect(lambda: self.add_line())
        remove.clicked.connect(self._remove_line)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        layout.addLayout(row)
        self.total = QLabel("Total: 0.00")
        layout.addWidget(self.total)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.add_line()

    def add_line(self, description="", amount=""):
        row = self.lines.rowCount()
        self.lines.insertRow(row)
        self.lines.setItem(row, 0, QTableWidgetItem(description))
        self.lines.setItem(row, 1, QTableWidgetItem(amount))

    def _remove_line(self):
        row = self.lines.currentRow()
        if row >= 0:
            self.lines.removeRow(row)
            self._total()

    def _total(self):
        text = "Total: 0.00"
        try:
            from decimal import Decimal
            total = sum((Decimal(self.lines.item(r, 1).text().strip()) for r in range(self.lines.rowCount())
                         if self.lines.item(r, 1) and self.lines.item(r, 1).text().strip()), Decimal("0"))
            text = f"Total: {total:.2f}"
        except Exception:
            text = "Total: not a number"
        self.total.setText(text)

    def values(self):
        lines = []
        for row in range(self.lines.rowCount()):
            description = (self.lines.item(row, 0).text() if self.lines.item(row, 0) else "").strip()
            amount = (self.lines.item(row, 1).text() if self.lines.item(row, 1) else "").strip()
            if not description and not amount:
                continue
            lines.append([description, amount])
        return {"vendor_id": self.vendor.currentData(), "date": self.date.text().strip(),
                "terms": self.terms.text().strip(), "due_on": self.due.text().strip(), "lines": lines}


class VendorCreditDialog(QDialog):
    """New vendor credit: vendor, date, amount and an optional open bill for that vendor."""

    def __init__(self, vendors, bills, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New vendor credit")
        self._bills = list(bills)
        form = QFormLayout(self)
        self.vendor = QComboBox()
        for vendor in vendors:
            self.vendor.addItem(vendor["name"], vendor["id"])
        self.vendor.currentIndexChanged.connect(lambda _index: self._fill_bills())
        self.bill = QComboBox()
        self.date = QLineEdit(date.today().isoformat())
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("0.00")
        form.addRow("Vendor", self.vendor)
        form.addRow("Apply to bill", self.bill)
        form.addRow("Date", self.date)
        form.addRow("Amount", self.amount)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self._fill_bills()

    def _fill_bills(self):
        vendor_id = self.vendor.currentData()
        self.bill.clear()
        self.bill.addItem("Unapplied", "")
        for bill in self._bills:
            if bill["vendor_id"] == vendor_id:
                self.bill.addItem(bill["label"], bill["id"])

    def values(self):
        return {"vendor_id": self.vendor.currentData(), "bill_id": self.bill.currentData(),
                "date": self.date.text().strip(), "amount": self.amount.text().strip()}


class ExpenseDialog(QDialog):
    """New paid-now expense: payee, date, memo, optional vendor link, paid-from account and lines."""

    def __init__(self, accounts, parent=None, vendors=None):
        super().__init__(parent)
        self.setWindowTitle("New expense")
        self._accounts = list(accounts)
        layout = QVBoxLayout(self)
        form = QFormLayout(self)
        self.date = QLineEdit(date.today().isoformat())
        self.payee = QLineEdit()
        self.memo = QLineEdit()
        self.vendor = QComboBox()
        self.vendor.addItem("(none)", "")
        for vendor in (vendors or ()):
            self.vendor.addItem(vendor["name"], vendor["id"])
        self.payment = QComboBox()
        for acct_id, name, _type in self._accounts:
            self.payment.addItem(name, acct_id)
        form.addRow("Date", self.date)
        form.addRow("Payee", self.payee)
        form.addRow("Memo", self.memo)
        form.addRow("Vendor (optional, for 1099 totals)", self.vendor)
        form.addRow("Paid from", self.payment)
        layout.addLayout(form)
        self.lines = _line_table(["Description", "Account", "Amount"])
        layout.addWidget(self.lines)
        row = QHBoxLayout()
        add = QPushButton("Add line")
        remove = QPushButton("Remove line")
        add.clicked.connect(lambda: self.add_line())
        remove.clicked.connect(self._remove_line)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.add_line()

    def add_line(self, description="", account_id=None, amount=""):
        row = self.lines.rowCount()
        self.lines.insertRow(row)
        self.lines.setItem(row, 0, QTableWidgetItem(description))
        combo = QComboBox()
        for acct_id, name, _type in self._accounts:
            combo.addItem(name, acct_id)
        if account_id is not None:
            combo.setCurrentIndex(max(combo.findData(account_id), 0))
        self.lines.setCellWidget(row, 1, combo)
        self.lines.setItem(row, 2, QTableWidgetItem(amount))

    def _remove_line(self):
        row = self.lines.currentRow()
        if row >= 0:
            self.lines.removeRow(row)

    def values(self):
        lines = []
        for row in range(self.lines.rowCount()):
            description = (self.lines.item(row, 0).text() if self.lines.item(row, 0) else "").strip()
            combo = self.lines.cellWidget(row, 1)
            account_id = combo.currentData() if combo is not None else None
            amount = (self.lines.item(row, 2).text() if self.lines.item(row, 2) else "").strip()
            if not description and not amount:
                continue
            lines.append([description, account_id, amount])
        return {"date": self.date.text().strip(), "payee": self.payee.text().strip(),
                "memo": self.memo.text().strip(), "payment_account_id": self.payment.currentData(),
                "vendor_id": self.vendor.currentData() or "", "lines": lines}


class PurchasesPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.header = QLabel()
        self.header.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.buttons = {}

        def button(label, handler):
            button_widget = QPushButton(label)
            button_widget.clicked.connect(handler)
            self.buttons[label] = button_widget
            return button_widget

        self.po_table = _table(PO_COLUMNS)
        po_buttons = QHBoxLayout()
        po_buttons.addWidget(button("New purchase order...", self._on_new_po))
        po_buttons.addWidget(button("Convert to bill", self._on_convert_po))
        po_buttons.addWidget(button("Close PO", self._on_close_po))
        po_buttons.addWidget(button("Reopen PO", self._on_reopen_po))
        po_buttons.addWidget(button("Save PDF...", self._on_save_pdf))
        po_buttons.addWidget(button("Email PO...", self._on_email_po))
        po_buttons.addStretch(1)

        self.credit_table = _table(CREDIT_COLUMNS)
        credit_buttons = QHBoxLayout()
        credit_buttons.addWidget(button("New vendor credit...", self._on_new_credit))
        credit_buttons.addStretch(1)

        self.expense_table = _table(EXPENSE_COLUMNS)
        expense_buttons = QHBoxLayout()
        expense_buttons.addWidget(button("New expense...", self._on_new_expense))
        expense_buttons.addWidget(button("Void expense", self._on_void_expense))
        expense_buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(self.header)
        layout.addWidget(QLabel(NOTE))
        layout.addWidget(QLabel("Purchase orders"))
        layout.addWidget(self.po_table)
        layout.addLayout(po_buttons)
        layout.addWidget(QLabel("Vendor credits"))
        layout.addWidget(self.credit_table)
        layout.addLayout(credit_buttons)
        layout.addWidget(QLabel("Expenses (paid now)"))
        layout.addWidget(self.expense_table)
        layout.addLayout(expense_buttons)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self.refresh()

    # --- state -------------------------------------------------------------
    @property
    def workspace(self):
        return self.window.workspace

    def _store(self):
        return CompanyStore(self.workspace.path)

    def _vendors(self):
        return [p for p in party_book.list_parties(self._store()) if p["kind"] == "vendor"]

    def _names(self):
        names = {p["id"]: p["name"] for p in party_book.list_parties(self._store())}
        if self.workspace is not None:
            names.update({acct_id: name for acct_id, name, _type in entry_service.accounts(self.workspace)})
        return names

    def _accounts(self):
        if self.workspace is None:
            return []
        return entry_service.accounts(self.workspace)

    def _open_bills(self):
        rows = []
        for bill in party_book.list_documents(self._store(), "AP"):
            if bill["balance"] != "0":
                rows.append({"id": bill["id"], "vendor_id": bill["party_id"],
                             "label": f"{bill['number']} ({bill['posted_on']}) balance {bill['balance']}"})
        return rows

    def refresh(self):
        self.po_table.setRowCount(0)
        self.credit_table.setRowCount(0)
        self.expense_table.setRowCount(0)
        ws = self.workspace
        if ws is None:
            self.header.setText("No company is open.")
            return
        try:
            store = self._store()
            data = {"purchase_orders": purchases.list_pos(store),
                    "vendor_credits": purchases.list_vendor_credits(store),
                    "expenses": purchases.list_expenses(store)}
        except PurchaseError as error:
            self.header.setText(f"Purchases not available: {error}")
            return
        names = self._names()
        flag = "[DEMO] " if ws.demo else ""
        self.header.setText(f"{flag}Purchase orders: {len(data['purchase_orders'])}. "
                            f"Vendor credits: {len(data['vendor_credits'])}. "
                            f"Expenses: {len(data['expenses'])}.")
        for record in data["purchase_orders"]:
            row = self.po_table.rowCount()
            self.po_table.insertRow(row)
            values = (record["number"], names.get(record["vendor_id"], record["vendor_id"]), record["date"],
                      record["total"], record["status"], record["bill_id"] or "-")
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, record["po_id"])
                self.po_table.setItem(row, column, item)
        for record in data["vendor_credits"]:
            row = self.credit_table.rowCount()
            self.credit_table.insertRow(row)
            values = (record["credit_id"], names.get(record["vendor_id"], record["vendor_id"]), record["date"],
                      record["amount"], record["bill_id"] or "unapplied")
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, record["credit_id"])
                self.credit_table.setItem(row, column, item)
        for record in data["expenses"]:
            row = self.expense_table.rowCount()
            self.expense_table.insertRow(row)
            values = (record["number"], record["date"], record["payee"], record["total"], record["status"])
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, record["expense_id"])
                self.expense_table.setItem(row, column, item)
        for table in (self.po_table, self.credit_table, self.expense_table):
            table.resizeColumnsToContents()

    def _selected(self, table, missing):
        row = table.currentRow()
        if row < 0:
            self.notice.setText(missing)
            return None
        return table.item(row, 0).data(Qt.UserRole)

    def _show(self, text):
        self.notice.setText(text)

    # --- actions (dialogs only choose values; do_* do the work) -------------
    def do_create_po(self, fields):
        try:
            if self.workspace is None:
                raise PurchaseError("No company is open. Nothing was saved.")
            record = purchases.create_po(self._store(), fields)
        except PurchaseError as error:
            self._show(f"Not saved: {error}")
            return None
        self.refresh()
        self._show(f"Purchase order {record['number']} saved. Nothing was posted; convert it to a bill.")
        return record

    def _company_name(self):
        ws = self.workspace
        if ws is None:
            return ""
        try:
            return str(ws.summary().get("name", "") or "")
        except Exception:
            return ""

    def _po_and_vendor(self, po_id):
        """(purchase order record, vendor dict or None) for one saved purchase order."""
        if self.workspace is None:
            raise PurchaseError("No company is open. Nothing was done.")
        store = self._store()
        record = next((item for item in purchases.list_pos(store) if item["po_id"] == po_id), None)
        if record is None:
            raise PurchaseError(f"No purchase order with id {po_id!r}. Nothing was done.")
        vendor = next((p for p in party_book.list_parties(store) if p["id"] == record["vendor_id"]), None)
        return record, vendor

    def do_pdf(self, po_id):
        """PDF bytes for one saved purchase order, or None with the refusal in the notice label."""
        try:
            record, vendor = self._po_and_vendor(po_id)
            data = purchase_order_pdf.purchase_order_pdf(self._company_name(), record, vendor)
        except (PurchaseError, ValueError, RuntimeError) as error:
            self._show(f"Not prepared: {error}")
            return None
        return data

    def do_save_pdf(self, po_id, path):
        """Write one purchase order PDF to path. Returns True when saved."""
        data = self.do_pdf(po_id)
        if data is None:
            return False
        try:
            Path(path).write_bytes(data)
        except (OSError, ValueError) as error:
            self._show(f"Not saved: {error}")
            return False
        try:
            record, _vendor = self._po_and_vendor(po_id)
            number = record["number"]
        except PurchaseError:
            number = po_id
        self._show(f"PDF saved to {Path(path).name} ({number}).")
        return True

    def do_email(self, po_id, recipient="", *, transport=None):
        """Email one purchase order PDF to recipient, or the vendor's saved address. Returns the result or None."""
        config = getattr(self.window, "config_folder", None)
        if config is None:
            self._show("Email settings folder is not available. Nothing was sent.")
            return None
        try:
            record, vendor = self._po_and_vendor(po_id)
            vendor = vendor or {}
            to = str(recipient or "").strip() or str(vendor.get("email", "") or "").strip()
            if not to:
                raise EmailError("Add an email address on the vendor record first. Nothing was sent.")
            company_name = self._company_name()
            number = record["number"]
            pdf = purchase_order_pdf.purchase_order_pdf(company_name, record, vendor)
            name = str(vendor.get("name", "") or "")
            subject = f"Purchase order {number} from {company_name or 'Aera'}"
            lines = [f"Hello {name}," if name else "Hello,", "",
                     f"Please find purchase order {number} attached.",
                     f"Date: {record.get('date', '')}",
                     f"Total: {record.get('total', '')}"]
            if record.get("due_on"):
                lines.append(f"Due date: {record['due_on']}")
            lines += ["", f"{company_name}" if company_name else ""]
            body = "\n".join(lines).rstrip() + "\n"
            safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in number) or "purchase-order"
            settings = email_send.load_email_settings(config)
            result = email_send.send_email(config, settings, to=to, subject=subject, body=body,
                                           attachments=[(f"{safe}.pdf", pdf)], transport=transport)
        except (EmailError, PurchaseError, ValueError, RuntimeError) as error:
            self._show(f"Not emailed: {error}")
            return None
        self._show(f"Emailed purchase order {number} to {result['to']}.")
        return result

    def do_convert_po(self, po_id):
        try:
            if self.workspace is None:
                raise PurchaseError("No company is open. Nothing was saved.")
            bill_id = purchases.convert_po_to_bill(self._store(), po_id)
        except PurchaseError as error:
            self._show(f"Not converted: {error}")
            self.refresh()
            return None
        self.refresh()
        self._show(f"Purchase order {po_id} converted to bill {bill_id}. The bill is not posted yet.")
        return bill_id

    def do_close_po(self, po_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was changed.")
            return None
        try:
            record = purchases.close_po(self._store(), po_id)
        except PurchaseError as error:
            self._show(f"Not closed: {error}")
            self.refresh()
            return None
        self.refresh()
        self._show(f"Closed purchase order {record['number']}.")
        return record

    def do_reopen_po(self, po_id):
        if self.workspace is None:
            self._show("No company is open. Nothing was changed.")
            return None
        try:
            record = purchases.reopen_po(self._store(), po_id)
        except PurchaseError as error:
            self._show(f"Not reopened: {error}")
            self.refresh()
            return None
        self.refresh()
        self._show(f"Reopened purchase order {record['number']}.")
        return record

    def do_create_credit(self, fields):
        try:
            if self.workspace is None:
                raise PurchaseError("No company is open. Nothing was saved.")
            record = purchases.create_vendor_credit(self._store(), fields)
        except PurchaseError as error:
            self._show(f"Not saved: {error}")
            return None
        self.refresh()
        self._show(f"Vendor credit {record['credit_id']} saved"
                   + (f" and applied to bill {record['bill_id']}." if record["bill_id"] else " as unapplied."))
        return record

    def do_create_expense(self, fields):
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was saved.")
            return None
        try:
            record = purchases.create_expense(self._store(), ws.service, fields, actor=ACTOR)
        except PurchaseError as error:
            self._show(str(error))
            return None
        self.refresh()
        self._show(f"Expense {record['number']} posted through the posting boundary. "
                   f"Transaction {record['native_transaction_id']}.")
        return record

    def do_void_expense(self, expense_id, reason):
        ws = self.workspace
        if ws is None:
            self._show("No company is open. Nothing was changed.")
            return None
        try:
            record = purchases.void_expense(self._store(), ws.service, expense_id, actor=ACTOR, reason=reason)
        except PurchaseError as error:
            self._show(str(error))
            self.refresh()
            return None
        self.refresh()
        self._show(f"Expense {record['number']} voided by its reversal entry.")
        return record

    # --- dialog glue ---------------------------------------------------------
    def _on_new_po(self):
        vendors = self._vendors() if self.workspace is not None else []
        if not vendors:
            self._show("Add a vendor on the Customers and vendors page first. Nothing was saved.")
            return
        dialog = PurchaseOrderDialog(vendors, self)
        if dialog.exec() == QDialog.Accepted:
            self.do_create_po(dialog.values())

    def _on_convert_po(self):
        po_id = self._selected(self.po_table, "Select a purchase order first. Nothing was converted.")
        if po_id is not None:
            self.do_convert_po(po_id)

    def _on_close_po(self):
        po_id = self._selected(self.po_table, "Select a purchase order first. Nothing was closed.")
        if po_id is not None:
            self.do_close_po(po_id)

    def _on_reopen_po(self):
        po_id = self._selected(self.po_table, "Select a purchase order first. Nothing was reopened.")
        if po_id is not None:
            self.do_reopen_po(po_id)

    def _on_save_pdf(self):
        po_id = self._selected(self.po_table, "Select a purchase order first. Nothing was printed.")
        if po_id is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save purchase order PDF", "purchase-order.pdf",
                                              "PDF files (*.pdf)")
        if path:
            self.do_save_pdf(po_id, path)

    def _on_email_po(self):
        po_id = self._selected(self.po_table, "Select a purchase order first. Nothing was sent.")
        if po_id is not None:
            self.do_email(po_id)

    def _on_new_credit(self):
        if self.workspace is None:
            self._show("No company is open. Nothing was saved.")
            return
        vendors = self._vendors()
        if not vendors:
            self._show("Add a vendor on the Customers and vendors page first. Nothing was saved.")
            return
        dialog = VendorCreditDialog(vendors, self._open_bills(), self)
        if dialog.exec() == QDialog.Accepted:
            self.do_create_credit(dialog.values())

    def _on_new_expense(self):
        accounts = self._accounts()
        if not accounts:
            self._show("No accounts to choose from: this company has no account list yet. Nothing was saved.")
            return
        dialog = ExpenseDialog(accounts, self, vendors=self._vendors())
        if dialog.exec() == QDialog.Accepted:
            self.do_create_expense(dialog.values())

    def _on_void_expense(self):
        expense_id = self._selected(self.expense_table, "Select an expense first. Nothing was changed.")
        if expense_id is None:
            return
        reason, ok = QInputDialog.getText(self, "Void expense", "Reason for voiding this expense:")
        if not ok:
            return
        self.do_void_expense(expense_id, reason)

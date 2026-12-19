"""Check printer screen: choose a blank check type, fill one check draft and print a PDF.

The screen uses the in-memory check flow (aera.check_flow). Nothing is saved in the company file.
The templates in aera.check_stock are starting positions only; no printer or bank alignment is
claimed, and the user must test the alignment on the real blank check stock before printing.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from aera import check_stock
from aera.check_flow import CheckBook, CheckDraft, CheckFlowError
from aera.checks import CheckError

INFO = ("Starting templates only. Positions are not verified against any real check stock, printer "
        "or bank. Test the alignment on your blank check stock before you print a check for payment. "
        "Nothing on this screen is saved in the company file.")
COLUMNS = ("Field", "X (mm)", "Y (mm)", "Width (mm)", "Height (mm)")


def _mm(value):
    text = format(value.normalize(), "f")
    return text


class CheckPrintPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.book = None
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        heading = QLabel("Check printer")
        heading.setStyleSheet("font-size: 16px; font-weight: 600;")
        info = QLabel(INFO)
        info.setWordWrap(True)

        self.stock = QComboBox()
        for item in check_stock.list_stocks():
            self.stock.addItem(item["name"], item["id"])
        self.stock.currentIndexChanged.connect(self._on_stock_changed)
        self.description = QLabel()
        self.description.setWordWrap(True)

        self.fields_table = QTableWidget(0, len(COLUMNS))
        self.fields_table.setHorizontalHeaderLabels(list(COLUMNS))
        self.fields_table.horizontalHeader().setStretchLastSection(True)
        self.fields_table.verticalHeader().setVisible(False)
        self.fields_table.setEditTriggers(QTableWidget.NoEditTriggers)

        form = QFormLayout()
        self.account = QLineEdit("Checking")
        self.number = QLineEdit("1001")
        self.date = QLineEdit(date.today().isoformat())
        self.date.setPlaceholderText("YYYY-MM-DD")
        self.payee = QLineEdit()
        self.payee.setPlaceholderText("Name of the person or company paid")
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("For example 125.50")
        self.address = QLineEdit()
        self.address.setPlaceholderText("Optional mailing address lines")
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("Optional memo")
        self.voucher_account = QLineEdit()
        self.voucher_account.setPlaceholderText("Account, for example Office expense")
        self.voucher_description = QLineEdit()
        self.voucher_description.setPlaceholderText("Description for the voucher")
        for label, widget in (("Bank account", self.account), ("First check number", self.number),
                              ("Date", self.date), ("Pay to", self.payee), ("Amount (USD)", self.amount),
                              ("Payee address", self.address), ("Memo", self.memo),
                              ("Voucher account", self.voucher_account),
                              ("Voucher description", self.voucher_description)):
            form.addRow(label, widget)

        self.print_button = QPushButton("Print check (PDF)...")
        self.print_button.clicked.connect(self._on_print)
        buttons = QHBoxLayout()
        buttons.addWidget(self.print_button)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(info)
        layout.addWidget(QLabel("Blank check type"))
        layout.addWidget(self.stock)
        layout.addWidget(self.description)
        layout.addWidget(QLabel("Field positions for the selected blank check type"))
        layout.addWidget(self.fields_table)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.notice)
        layout.addStretch(1)
        self._on_stock_changed()
        self.refresh()

    @property
    def workspace(self):
        return self.window.workspace

    def _on_stock_changed(self, _index=0):
        stock = self.current_stock()
        self.description.setText(stock["description"] if stock else "")
        self.fields_table.setRowCount(0)
        if stock is None:
            return
        fields = stock["layout"].fields
        self.fields_table.setRowCount(len(fields))
        for row, field in enumerate(fields):
            values = (field.name, _mm(field.x), _mm(field.y), _mm(field.width), _mm(field.height))
            for column, value in enumerate(values):
                self.fields_table.setItem(row, column, QTableWidgetItem(value))

    def current_stock(self):
        stock_id = self.stock.currentData()
        if stock_id is None:
            return None
        try:
            return check_stock.get_stock(stock_id)
        except CheckError:
            return None

    def refresh(self):
        if self.workspace is None:
            self.notice.setText("No company is open. Load a company or the demo company. "
                                "Nothing was saved.")

    def _on_print(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save check PDF", "check.pdf", "PDF (*.pdf)")
        if path:
            self.do_print(path)

    def _draft(self):
        number_text = self.number.text().strip()
        if not number_text.isdigit() or int(number_text) <= 0:
            raise CheckFlowError("First check number must be a whole number above zero.")
        try:
            day = date.fromisoformat(self.date.text().strip())
        except ValueError:
            raise CheckFlowError("Date must be an ISO date (YYYY-MM-DD).") from None
        try:
            amount = Decimal(self.amount.text().strip())
        except (InvalidOperation, ValueError):
            raise CheckFlowError("Amount must be an amount like 125.50.") from None
        if not amount.is_finite() or amount <= 0:
            raise CheckFlowError("Amount must be more than zero.")
        account = self.voucher_account.text().strip()
        description = self.voucher_description.text().strip()
        if not account or not description:
            raise CheckFlowError("Voucher account and voucher description are required.")
        draft = CheckDraft("draft-1", self.payee.text().strip(), amount, day.isoformat(),
                           self.memo.text().strip(), ((account, description, amount),))
        return int(number_text), draft

    def do_print(self, path):
        """Print one check draft to a PDF at path. Returns True when the PDF was written."""
        if self.workspace is None:
            self.notice.setText("No company is open. Load a company or the demo company. Nothing was saved.")
            return False
        stock = self.current_stock()
        if stock is None:
            self.notice.setText("Not printed: choose a blank check type. Nothing was saved.")
            return False
        bank = self.account.text().strip()
        if not bank:
            self.notice.setText("Not printed: Bank account is required. Nothing was saved.")
            return False
        try:
            number, draft = self._draft()
            words = check_stock.amount_words(draft.amount)
            book = CheckBook.open(bank, number, stock["layout"]).print_check(draft)
        except (CheckFlowError, CheckError) as error:
            self.notice.setText(f"Not printed: {error} Nothing was saved.")
            return False
        values = {
            "check_number": str(book.register.checks[-1].number),
            "date": draft.date,
            "payee": draft.payee,
            "amount": f"{draft.amount:.2f}",
            "amount_words": words,
            "address": self.address.text().strip(),
            "memo": draft.memo,
            "signature": "",
        }
        try:
            _write_pdf(stock["layout"], values, Path(path))
        except Exception as error:  # missing export library or file system error
            self.notice.setText(f"Not printed: {error} Nothing was saved.")
            return False
        self.book = book
        self.notice.setText(f"PDF saved to {path}. Check number {book.register.checks[-1].number}. "
                            "Nothing was saved in the company file. Test the alignment on your blank "
                            "check stock before printing a check for payment.")
        return True


def _write_pdf(layout, values, path):
    try:
        from reportlab.pdfgen import canvas
    except ImportError as error:
        raise RuntimeError("reportlab is required for PDF export.") from error
    point = 72.0 / float(check_stock.MM_PER_INCH)
    page_width = float(layout.page_width) * point
    page_height = float(layout.page_height) * point
    sheet = canvas.Canvas(str(path), pagesize=(page_width, page_height))
    sheet.setTitle("Check")
    for field in layout.fields:
        value = values.get(field.name, "")
        if not value:
            continue
        x = float(field.x) * point
        y = page_height - float(field.y) * point - float(field.height) * point * 0.8
        size = 11 if field.name != "amount_words" else 9
        sheet.setFont("Helvetica", size)
        sheet.drawString(x, y, value[:160])
    sheet.showPage()
    sheet.save()

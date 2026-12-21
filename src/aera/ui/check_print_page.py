"""Check printer screen: choose a blank check type, fill one check draft and print a PDF.

The screen uses the in-memory check flow (aera.check_flow). Nothing is saved in the company file.
The templates in aera.check_stock are starting positions only; no printer or bank alignment is
claimed, and the user must test the alignment on the real blank check stock before printing.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from aera import check_stock, printer_alignment
from aera.check_flow import CheckBook, CheckDraft, CheckFlowError
from aera.checks import CheckError
from aera.storage import CompanyStore

INFO = ("Starting templates only. Positions are not verified against any real check stock, printer "
        "or bank. Test the alignment on your blank check stock before you print a check for payment. "
        "Saved alignment settings apply to the PDF for the selected stock. Check values are not "
        "saved in the company file.")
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

        self.align_x = QDoubleSpinBox()
        self.align_x.setRange(-25.0, 25.0)
        self.align_x.setDecimals(2)
        self.align_x.setSingleStep(0.1)
        self.align_x.setSuffix(" mm")
        self.align_y = QDoubleSpinBox()
        self.align_y.setRange(-25.0, 25.0)
        self.align_y.setDecimals(2)
        self.align_y.setSingleStep(0.1)
        self.align_y.setSuffix(" mm")
        self.align_scale = QDoubleSpinBox()
        self.align_scale.setRange(90.0, 110.0)
        self.align_scale.setDecimals(2)
        self.align_scale.setSingleStep(0.1)
        self.align_scale.setSuffix(" %")
        self.align_scale.setValue(100.0)
        self.align_x.valueChanged.connect(self._on_alignment_changed)
        self.align_y.valueChanged.connect(self._on_alignment_changed)
        self.align_scale.valueChanged.connect(self._on_alignment_changed)
        self.alignment_status = QLabel()
        self.alignment_status.setWordWrap(True)
        self.save_alignment_button = QPushButton("Save alignment")
        self.save_alignment_button.clicked.connect(lambda _checked=False: self.do_save_alignment())
        self.reset_alignment_button = QPushButton("Reset to template")
        self.reset_alignment_button.clicked.connect(lambda _checked=False: self.do_reset_alignment())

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
        align_form = QFormLayout()
        align_form.addRow("Move left or right (mm)", self.align_x)
        align_form.addRow("Move up or down (mm)", self.align_y)
        align_form.addRow("Scale percent", self.align_scale)
        layout.addLayout(align_form)
        align_buttons = QHBoxLayout()
        align_buttons.addWidget(self.save_alignment_button)
        align_buttons.addWidget(self.reset_alignment_button)
        align_buttons.addStretch(1)
        layout.addLayout(align_buttons)
        layout.addWidget(self.alignment_status)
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
        if stock is not None:
            self._load_saved_alignment(stock["id"])
        self._refresh_fields()

    def _load_saved_alignment(self, stock_id):
        profile = printer_alignment.AlignmentProfile(stock_id)
        if self.workspace is not None:
            try:
                profile = printer_alignment.load_profile(CompanyStore(self.workspace.path), stock_id)
            except (printer_alignment.AlignmentError, ValueError, OSError) as error:
                self.alignment_status.setText(f"Saved alignment could not be read: {error}")
                return
        for widget, value in ((self.align_x, profile.x_offset_mm), (self.align_y, profile.y_offset_mm),
                              (self.align_scale, profile.scale_percent)):
            widget.blockSignals(True)
            widget.setValue(float(value))
            widget.blockSignals(False)
        self._update_alignment_status()

    def _on_alignment_changed(self, _value=0):
        self._refresh_fields()
        self._update_alignment_status()

    def _update_alignment_status(self):
        if self.workspace is None:
            self.alignment_status.setText("No company is open. Alignment settings can be changed "
                                           "for a test print but not saved.")
            return
        self.alignment_status.setText(
            f"Preview uses X {self.align_x.value():.2f} mm, Y {self.align_y.value():.2f} mm, "
            f"scale {self.align_scale.value():.2f}%. Save alignment to reuse it for this check stock.")

    def _profile(self):
        stock = self.current_stock()
        if stock is None:
            raise printer_alignment.AlignmentError("Choose a blank check type first.")
        return printer_alignment.make_profile(stock["id"], self.align_x.value(),
                                               self.align_y.value(), self.align_scale.value())

    def _adjusted_layout(self):
        stock = self.current_stock()
        if stock is None:
            return None
        return printer_alignment.apply_profile(stock["layout"], self._profile())

    def _refresh_fields(self):
        self.fields_table.setRowCount(0)
        stock = self.current_stock()
        if stock is None:
            return
        try:
            layout = self._adjusted_layout()
        except printer_alignment.AlignmentError as error:
            self.notice.setText(f"Alignment not applied: {error}")
            return
        self.fields_table.setRowCount(len(layout.fields))
        for row, field in enumerate(layout.fields):
            values = (field.name, _mm(field.x), _mm(field.y), _mm(field.width), _mm(field.height))
            for column, value in enumerate(values):
                self.fields_table.setItem(row, column, QTableWidgetItem(value))

    def do_save_alignment(self):
        if self.workspace is None:
            self.notice.setText("No company is open. Alignment was not saved.")
            return None
        try:
            profile = printer_alignment.save_profile(
                CompanyStore(self.workspace.path), self.current_stock()["id"],
                self.align_x.value(), self.align_y.value(), self.align_scale.value())
        except (printer_alignment.AlignmentError, ValueError, OSError) as error:
            self.notice.setText(f"Alignment not saved: {error}")
            return None
        self.notice.setText("Alignment saved for this check stock. Test print it on blank stock first.")
        self._update_alignment_status()
        return profile

    def do_reset_alignment(self):
        if self.workspace is None:
            self.notice.setText("No company is open. Alignment was not reset.")
            return None
        stock = self.current_stock()
        if stock is None:
            self.notice.setText("Choose a blank check type first.")
            return None
        try:
            profile = printer_alignment.reset_profile(CompanyStore(self.workspace.path), stock["id"])
        except (printer_alignment.AlignmentError, ValueError, OSError) as error:
            self.notice.setText(f"Alignment not reset: {error}")
            return None
        self._load_saved_alignment(stock["id"])
        self._refresh_fields()
        self.notice.setText("Alignment reset to the template for this check stock.")
        return profile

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
        else:
            stock = self.current_stock()
            if stock is not None:
                self._load_saved_alignment(stock["id"])
                self._refresh_fields()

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
            layout = self._adjusted_layout()
            book = CheckBook.open(bank, number, layout).print_check(draft)
        except (CheckFlowError, CheckError, printer_alignment.AlignmentError) as error:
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
            _write_pdf(layout, values, Path(path))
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

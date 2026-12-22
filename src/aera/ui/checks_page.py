"""Write and print checks: numbered register, void, positive-pay export.

The page layout is a plain default for blank or pre-printed stock. Printer and bank alignment are not
claimed: print on plain paper first and move the print with the offsets."""
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QPushButton, QVBoxLayout, QWidget)

from aera import checks
from aera.check_flow import CheckBook, CheckDraft
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.inventory_page import add_row, editable_table

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")


def _words(n):
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return _ONES[n // 100] + " hundred" + (" " + _words(n % 100) if n % 100 else "")
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")):
        if n >= size:
            return f"{_words(n // size)} {name}" + (" " + _words(n % size) if n % size else "")


def amount_in_words(amount):
    cents = int((amount * 100).to_integral_value())
    text = f"{_words(cents // 100)} and {cents % 100:02d}/100"
    return text[0].upper() + text[1:]


def _layout():
    box = lambda name, x, y, w: checks.LayoutField(name, Decimal(x), Decimal(y), Decimal(w), Decimal("6"))
    return checks.CheckLayout(Decimal("216"), Decimal("279"), (
        box("date", "160", "20", "40"), box("payee", "25", "35", "130"), box("amount", "170", "35", "35"),
        box("memo", "25", "65", "90")))


def check_pdf(voucher, offset_x=0, offset_y=0):
    """A one-page letter PDF. Offsets are millimetres, right and down."""
    def put(x, y, text):
        safe = str(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        left = (x + offset_x) * 72 / 25.4
        bottom = 792 - (y + offset_y) * 72 / 25.4
        return f"BT /F1 11 Tf {left:.2f} {bottom:.2f} Td ({safe}) Tj ET"

    lines = [put(160, 20, voucher.date), put(25, 35, voucher.payee), put(170, 35, f"**{voucher.amount:,.2f}"),
             put(25, 47, amount_in_words(voucher.amount) + " dollars"), put(25, 65, voucher.memo),
             put(25, 110, f"Check {voucher.number}   {voucher.date}   {voucher.payee}")]
    lines += [put(25, 118 + 7 * i, f"{account}: {text}   {value:,.2f}")
              for i, (account, text, value) in enumerate(voucher.voucher_lines)]
    content = "\n".join(lines).encode("cp1252", errors="replace")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


class ChecksPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.payee, self.amount, self.memo = QLineEdit(), QLineEdit(), QLineEdit()
        self.day, self.account_name = QLineEdit(date.today().isoformat()), QLineEdit("Operating expenses")
        self.first_number, self.offset_x, self.offset_y = QLineEdit("1001"), QLineEdit("0"), QLineEdit("0")
        form = QFormLayout()
        for label, widget in (("Payee", self.payee), ("Amount", self.amount), ("Date", self.day),
                              ("Memo", self.memo), ("Expense account", self.account_name),
                              ("First check number", self.first_number), ("Move right (mm)", self.offset_x),
                              ("Move down (mm)", self.offset_y)):
            form.addRow(label, widget)
        buttons = QHBoxLayout()
        for text, action in (("Print check...", self.print_requested), ("Void selected...", self.void_requested),
                             ("Export positive pay...", self.export_requested)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, a=action: a())
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.table = editable_table(("Number", "Date", "Payee", "Amount", "Status"), "Check register")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        note = QLabel("Printing records the check but posts nothing: enter the payment in the register. "
                      "Alignment with your check stock is not guaranteed; test on plain paper.")
        note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Checks</h2>"))
        layout.addWidget(note)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.table)
        layout.addWidget(self.notice)
        self.refresh()

    def _book(self):
        text = (load_state(CompanyStore(self.window.workspace.path)).get("check_book") or {}).get("book")
        return CheckBook.from_json(text) if text else None

    def _save_book(self, book):
        data = {"book": book.to_json()}
        update_group(CompanyStore(self.window.workspace.path), "check_book", dict, lambda _c: (data, data))

    def refresh(self):
        self.table.setRowCount(0)
        if self.window.workspace is None:
            self.notice.setText("No company is open.")
            return
        book = self._book()
        if book is None:
            return
        self.first_number.setEnabled(False)
        for check in book.register.checks:
            add_row(self.table, (check.number, check.date, check.payee, f"{check.amount:.2f}", check.status))

    def print_check(self, path):
        if self.window.workspace is None:
            return False
        try:
            services.require(self.window.workspace, "post")
            amount = Decimal(self.amount.text().replace(",", "").strip())
            offsets = float(self.offset_x.text() or 0), float(self.offset_y.text() or 0)
            day = date.fromisoformat(self.day.text().strip()).isoformat()
            book = self._book() or CheckBook.open("Operating bank", int(self.first_number.text()), _layout())
            draft = CheckDraft(f"D{book.register.next_number}", self.payee.text().strip(), amount, day,
                               self.memo.text(), ((self.account_name.text() or "Expense", "check", amount),))
            book = book.print_check(draft)
            with open(path, "wb") as handle:
                handle.write(check_pdf(book.vouchers[-1], *offsets))
        except (InvalidOperation, ValueError, PermissionError, OSError) as error:
            self.notice.setText(f"Not printed: {error or 'check the amount'}")
            return False
        self._save_book(book)  # only after the file exists, so a failed write uses no number
        self.refresh()
        self.notice.setText(f"Check {book.vouchers[-1].number} saved to {path}.")
        return True

    def void_selected(self, reason):
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            self.notice.setText("Select a check first.")
            return
        try:
            services.require(self.window.workspace, "delete")
            number = int(self.table.item(selected[0].row(), 0).text())
            self._save_book(self._book().void_check(number, "administrator", reason, "desktop"))
        except (ValueError, PermissionError) as error:
            self.notice.setText(str(error))
            return
        self.refresh()

    def print_requested(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save check", "check.pdf", "PDF (*.pdf)")
        if path:
            self.print_check(path)

    def void_requested(self):
        reason, ok = QInputDialog.getText(self, "Void check", "Reason:")
        if ok:
            self.void_selected(reason)

    def export_requested(self):
        book = self.window.workspace and self._book()
        if not book:
            self.notice.setText("There are no checks to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Positive pay", "positive-pay.csv", "CSV (*.csv)")
        if path:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(checks.positive_pay_csv(book.register))
            self.notice.setText(f"Saved {path}. Check your bank's required format before sending it.")

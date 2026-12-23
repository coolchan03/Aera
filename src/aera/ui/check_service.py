"""Writing checks without Qt: amount in words, the page, the numbered register and voiding."""
from datetime import date
from decimal import Decimal, InvalidOperation

from aera import checks
from aera.check_flow import CheckBook, CheckDraft
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore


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


def book(workspace):
    text = (load_state(CompanyStore(workspace.path)).get("check_book") or {}).get("book")
    return CheckBook.from_json(text) if text else None


def save(workspace, check_book):
    data = {"book": check_book.to_json()}
    update_group(CompanyStore(workspace.path), "check_book", dict, lambda _c: (data, data))


def rows(workspace):
    current = book(workspace)
    return [] if current is None else [(c.number, c.date, c.payee, f"{c.amount:.2f}", c.status)
                                       for c in current.register.checks]


def write(workspace, *, payee, amount, day, memo, account, first_number, offset_x=0, offset_y=0):
    """(the next check book, its PDF). Nothing is saved until the caller has kept the PDF."""
    try:
        value = Decimal(str(amount).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError("check the amount") from None
    offsets = float(offset_x or 0), float(offset_y or 0)
    day = date.fromisoformat(str(day).strip()).isoformat()
    current = book(workspace) or CheckBook.open("Operating bank", int(first_number), _layout())
    draft = CheckDraft(f"D{current.register.next_number}", str(payee).strip(), value, day, memo,
                       ((account or "Expense", "check", value),))
    current = current.print_check(draft)
    return current, check_pdf(current.vouchers[-1], *offsets)


def void(workspace, number, reason):
    current = book(workspace)
    if current is None:
        raise ValueError("There are no checks.")
    save(workspace, current.void_check(int(number), "administrator", reason, "desktop"))


def positive_pay(workspace):
    current = book(workspace)
    if current is None:
        raise ValueError("There are no checks to export.")
    return checks.positive_pay_csv(current.register)

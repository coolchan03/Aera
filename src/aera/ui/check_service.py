"""Writing checks without Qt: amount in words, the page, the numbered register and voiding."""
from aera import amounts
from datetime import date
from decimal import Decimal, InvalidOperation

from aera import checks
from aera.check_flow import CheckBook, CheckDraft
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import services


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


# Where each printed item starts, in millimetres from the page's top-left corner (letter, 216 x 279 mm).
LAYOUT_FIELDS = (("date", "Date"), ("payee", "Payee"), ("amount", "Amount in figures"),
                 ("words", "Amount in words"), ("memo", "Memo"), ("stub", "Voucher stub"))
DEFAULT_LAYOUT = {"date": (160, 20), "payee": (25, 35), "amount": (170, 35), "words": (25, 47), "memo": (25, 65),
                  "stub": (25, 110), "font_size": 11}
PAGE_MM = (216, 279)


def check_layout(workspace):
    """The company's saved check layout, or the standard one."""
    saved = (load_state(CompanyStore(workspace.path)).get("check_layout") or {}).get("layout")
    layout = dict(DEFAULT_LAYOUT)
    if saved:
        layout.update({k: tuple(v) if isinstance(v, list) else v for k, v in saved.items()})
    return layout


def clean_layout(values):
    """A layout from text values (date_x, date_y, ..., font_size), checked to stay on the page."""
    layout = {}
    for key, label in LAYOUT_FIELDS:
        pair = []
        for axis, limit in zip(("x", "y"), PAGE_MM):
            text = str(values.get(f"{key}_{axis}", "")).strip()
            try:
                number = float(text) if text else float(DEFAULT_LAYOUT[key][axis == "y"])
            except ValueError:
                raise ValueError(f"{label}: enter millimetres as a number, not {text!r}") from None
            if not 0 <= number <= limit - 5:
                raise ValueError(f"{label}: {number:g} mm is off the page (0 to {limit - 5} mm)")
            pair.append(number)
        layout[key] = tuple(pair)
    size = str(values.get("font_size", "")).strip() or str(DEFAULT_LAYOUT["font_size"])
    if not size.isdigit() or not 8 <= int(size) <= 14:
        raise ValueError("Font size must be a whole number from 8 to 14")
    layout["font_size"] = int(size)
    return layout


def save_layout(workspace, layout):
    data = {"layout": {k: list(v) if isinstance(v, tuple) else v for k, v in layout.items()}}
    update_group(CompanyStore(workspace.path), "check_layout", dict, lambda _c: (data, data))


def layout_values(layout):
    """Text values for a form, the reverse of clean_layout."""
    values = {"font_size": str(layout["font_size"])}
    for key, _label in LAYOUT_FIELDS:
        values[f"{key}_x"], values[f"{key}_y"] = (f"{n:g}" for n in layout[key])
    return values


def sample_pdf(layout, offset_x=0, offset_y=0):
    """A test page with made-up text, to hold against the check stock. Nothing is recorded."""
    from types import SimpleNamespace
    voucher = SimpleNamespace(number="SAMPLE", date="2026-01-31", payee="Sample Payee Name", amount=Decimal("1234.56"),
                              memo="Sample memo", voucher_lines=(("Expense account", "sample", Decimal("1234.56")),))
    return check_pdf(voucher, offset_x, offset_y, layout)


def check_pdf(voucher, offset_x=0, offset_y=0, layout=None):
    """A one-page letter PDF. Offsets are millimetres, right and down, on top of the layout."""
    layout = layout or DEFAULT_LAYOUT
    size = int(layout.get("font_size", 11))

    def put(at, text, down=0):
        x, y = at
        safe = str(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        left = (x + offset_x) * 72 / 25.4
        bottom = 792 - (y + down + offset_y) * 72 / 25.4
        # A long amount in words or payee is printed smaller rather than cut off at the edge of the page.
        fitted = min(size, round(max(612 - left - 18, 72) / (max(len(str(text)), 1) * 0.55), 1))
        return f"BT /F1 {fitted} Tf {left:.2f} {bottom:.2f} Td ({safe}) Tj ET"

    lines = [put(layout["date"], voucher.date), put(layout["payee"], voucher.payee),
             put(layout["amount"], f"**{voucher.amount:,.2f}"),
             put(layout["words"], amount_in_words(voucher.amount) + " dollars"), put(layout["memo"], voucher.memo),
             put(layout["stub"], f"Check {voucher.number}   {voucher.date}   {voucher.payee}")]
    lines += [put(layout["stub"], f"{account}: {text}   {value:,.2f}", 8 + 7 * i)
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
    text = check_book.to_json()
    update_group(CompanyStore(workspace.path), "check_book", dict,
                 lambda current: ({**current, "book": text}, None))


def record(workspace, check_book, pay_from=""):
    """Keep a written check. With pay_from, also post the payment: the check's account is debited and the bank
    account credited. Without it nothing is posted. The check is saved only if the posting succeeds."""
    voucher = check_book.vouchers[-1]
    if not str(pay_from or "").strip():
        save(workspace, check_book)
        return ""
    from aera.ui import entry_service, sales
    services.require(workspace, "post")
    bank = sales._account(workspace, pay_from, ("BANK", "CASH", "CREDIT"), "Pay from")
    other = sales._account(workspace, voucher.voucher_lines[0][0], ("EXPENSE", "ASSET", "LIABILITY", "EQUITY"),
                           "Expense account")
    command = entry_service.new_split_command(
        workspace, voucher.date, f"Check {voucher.number}: {voucher.payee}",
        [(other, voucher.amount, voucher.memo or ""), (bank, -voucher.amount, "")])
    entry_service.post_command(workspace, command)
    save(workspace, check_book)
    update_group(CompanyStore(workspace.path), "check_book", dict, lambda current: (
        {**current, "posted": {**(current.get("posted") or {}), str(voucher.number): command.command_id}}, None))
    return command.command_id


def _reverse_posting(workspace, number, reason):
    """Reverse the entry a check posted, unless it posted none or was already reversed by hand."""
    from uuid import UUID, uuid5
    from aera.ui import entry_service
    saved = load_state(CompanyStore(workspace.path)).get("check_book") or {}
    command_id = (saved.get("posted") or {}).get(str(number))
    if not command_id:
        return
    postings = {p["command_id"]: p for p in entry_service.saved_postings(workspace)}
    if command_id not in postings or str(uuid5(UUID(command_id), "reversal")) in postings:
        return
    day = max(date.today().isoformat(), postings[command_id]["posted_on"])
    entry_service.post_command(workspace, entry_service.reversal_for(
        workspace, command_id, day, f"Void check {number}: {reason}"))


def rows(workspace):
    current = book(workspace)
    return [] if current is None else [(c.number, c.date, c.payee, f"{c.amount:.2f}", c.status)
                                       for c in current.register.checks]


def write(workspace, *, payee, amount, day, memo, account, first_number, offset_x=0, offset_y=0):
    """(the next check book, its PDF). Nothing is saved until the caller has kept the PDF."""
    try:
        value = Decimal(amounts.plain(amount))
    except InvalidOperation:
        raise ValueError("check the amount") from None
    if value.is_finite() and value != round(value, 2):
        raise ValueError("The check amount can have at most two decimal places.")
    for label, text in (("payee", payee), ("memo", memo)):
        try:
            str(text).encode("cp1252")
        except UnicodeEncodeError:
            raise ValueError(f"The {label} has a character the check printer font cannot print. "
                             "Write it without that character.") from None
    offsets = float(offset_x or 0), float(offset_y or 0)
    day = date.fromisoformat(str(day).strip()).isoformat()
    current = book(workspace) or CheckBook.open("Operating bank", int(first_number), _layout())
    draft = CheckDraft(f"D{current.register.next_number}", str(payee).strip(), value, day, memo,
                       ((account or "Expense", "check", value),))
    current = current.print_check(draft)
    return current, check_pdf(current.vouchers[-1], *offsets, check_layout(workspace))


def void(workspace, number, reason):
    from aera import security
    current = book(workspace)
    if current is None:
        raise ValueError("There are no checks.")
    actor = security.permit(workspace.path, "post") or "desktop"
    voided = current.void_check(int(number), "administrator", reason, actor)  # refuses before anything posts
    _reverse_posting(workspace, int(number), reason)
    save(workspace, voided)


def positive_pay(workspace):
    current = book(workspace)
    if current is None:
        raise ValueError("There are no checks to export.")
    return checks.positive_pay_csv(current.register)

"""Deterministic printable checks for standard three-per-page check stock."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation


class CheckPrintError(ValueError):
    pass


@dataclass(frozen=True)
class CheckPrintLayout:
    """Coordinates in points from the top-left of a US Letter sheet."""
    check_height: float = 252.0
    vertical_gap: float = 18.0
    horizontal_offset: float = 0.0
    vertical_offset: float = 0.0
    check_number: tuple = (510.0, 24.0)
    date: tuple = (430.0, 48.0)
    payee: tuple = (52.0, 88.0)
    amount_words: tuple = (52.0, 120.0)
    amount_numeric: tuple = (492.0, 88.0)
    memo: tuple = (52.0, 202.0)

    def __post_init__(self):
        for name in ("check_height", "vertical_gap"):
            value = getattr(self, name)
            if type(value) not in (int, float) or value <= 0 or value >= 792:
                raise CheckPrintError(f"{name} must be a positive point measurement below page height.")
        for name in ("horizontal_offset", "vertical_offset"):
            value = getattr(self, name)
            if type(value) not in (int, float) or abs(value) > 36:
                raise CheckPrintError(f"{name} must be within one-half inch.")
        for name in ("check_number", "date", "payee", "amount_words", "amount_numeric", "memo"):
            position = getattr(self, name)
            if (not isinstance(position, tuple) or len(position) != 2 or
                    any(type(value) not in (int, float) or not 0 <= value <= 540
                        for value in position)):
                raise CheckPrintError(f"{name} must be a check-stock coordinate pair in points.")
            if position[1] > self.check_height:
                raise CheckPrintError(f"{name} must fit within the configured check height.")


_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
         "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
         "seventeen", "eighteen", "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")


def _under_thousand(value):
    words = []
    if value >= 100:
        words.extend((_ONES[value // 100], "hundred"))
        value %= 100
    if value >= 20:
        tens, ones = divmod(value, 10)
        words.append(_TENS[tens] + (f"-{_ONES[ones]}" if ones else ""))
    elif value:
        words.append(_ONES[value])
    return " ".join(words)


def amount_in_words(amount):
    """Convert an exact positive amount to check wording, including cents."""
    if not isinstance(amount, str):
        raise CheckPrintError("Check amount must be an exact decimal string.")
    try:
        value = Decimal(amount)
    except InvalidOperation as error:
        raise CheckPrintError("Check amount is invalid.") from error
    if (not value.is_finite() or value <= 0 or value.quantize(Decimal("0.01")) != value
            or value >= Decimal("1000000000")):
        raise CheckPrintError("Check amount must be positive, cent-precise and below one billion.")
    whole = int(value)
    cents = int((value - whole) * 100)
    chunks = ((whole // 1_000_000) % 1000, (whole // 1000) % 1000, whole % 1000)
    labels = ("million", "thousand", "")
    words = [f"{_under_thousand(chunk)} {label}".strip()
             for chunk, label in zip(chunks, labels) if chunk]
    return f"{' '.join(words)} and {cents:02d}/100 dollars" if words else f"zero and {cents:02d}/100 dollars"


def _pdf_string(value):
    if not isinstance(value, str):
        raise CheckPrintError("Printed field values must be text.")
    encoded = "".join(character if character.isprintable() else " "
                      for character in value).encode("cp1252", "replace")
    return encoded.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def export_check_pdf(checks, payment_details, *, layout=None):
    """Render issued check records; payment_details maps check number to name/date/memo."""
    if not isinstance(checks, (tuple, list)) or not checks:
        raise CheckPrintError("At least one issued check is required.")
    if not isinstance(payment_details, dict):
        raise CheckPrintError("Check details and layout are invalid.")
    layout = layout or CheckPrintLayout()
    if not isinstance(layout, CheckPrintLayout):
        raise CheckPrintError("Check layout must be a CheckPrintLayout.")
    fields = ("check_number", "date", "payee", "amount_words", "amount_numeric", "memo")
    if 3 * layout.check_height + 2 * layout.vertical_gap > 792:
        raise CheckPrintError("Three checks and gaps must fit on a US Letter page.")
    page_slots = [(36.0, index * (layout.check_height + layout.vertical_gap))
                  for index in range(3)]
    commands_by_page = []
    for index, check in enumerate(checks):
        if not isinstance(check, dict) and not hasattr(check, "get"):
            raise CheckPrintError("Check record is invalid.")
        if check.get("status") != "issued" or not check.get("number"):
            raise CheckPrintError("Only issued checks can be printed.")
        number = check["number"]
        details = payment_details.get(number)
        if not isinstance(details, dict) or not isinstance(details.get("payee_name"), str) or not details["payee_name"].strip():
            raise CheckPrintError("A payee display name is required for every check.")
        try:
            issue_date = date.fromisoformat(details["date"])
        except (TypeError, ValueError) as error:
            raise CheckPrintError("Check date must be an ISO calendar date.") from error
        memo = details.get("memo", "")
        if not isinstance(memo, str):
            raise CheckPrintError("Check memo must be text.")
        amount = Decimal(check["amount"])
        values = (number, issue_date.isoformat(), details["payee_name"].strip(),
                  amount_in_words(check["amount"]), f"${amount:,.2f}", memo)
        limits = (24, 10, 60, 90, 18, 80)
        if any(len(value) > limit for value, limit in zip(values, limits)):
            raise CheckPrintError("A check field exceeds the printable length for the selected layout.")
        x0, top = page_slots[index % 3]
        page_index = index // 3
        while len(commands_by_page) <= page_index:
            commands_by_page.append([])
        page_commands = commands_by_page[page_index]
        page_commands.append(
            f"0.5 w {x0:.2f} {792.0 - top - layout.check_height:.2f} "
            f"540 {layout.check_height:.2f} re S")
        for field, value in zip(fields, values):
            x, y = getattr(layout, field)
            px = x0 + x + layout.horizontal_offset
            py = 792.0 - (top + y + layout.vertical_offset)
            if not 0 <= px <= 612 or not 0 <= py <= 792:
                raise CheckPrintError("Layout offset places printed text outside the page.")
            page_commands.extend(("BT", "/F1 10 Tf", f"{px:.2f} {py:.2f} Td",
                                  f"({_pdf_string(value).decode('cp1252')}) Tj", "ET"))
    return _pdf_document(commands_by_page)


def _pdf_document(commands_by_page):
    """Assemble pages of PDF drawing commands into one Helvetica document."""
    page_ids = [3 + index * 2 for index in range(len(commands_by_page))]
    font_id = 3 + 2 * len(commands_by_page)
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               (f"<< /Type /Pages /Kids [{' '.join(f'{item} 0 R' for item in page_ids)}] "
                f"/Count {len(page_ids)} >>").encode("ascii")]
    for page_id, commands in zip(page_ids, commands_by_page):
        stream = "\n".join(commands).encode("cp1252", "replace") + b"\n"
        objects.extend([
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
             f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {page_id + 1} 0 R >>").encode("ascii"),
            b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"endstream",
        ])
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend((f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
                   f"startxref\n{xref_offset}\n%%EOF\n").encode("ascii"))
    return bytes(output)


_STUB_ROWS = 16


def _text_command(x, y, value, size=10):
    return ("BT", f"/F1 {size} Tf", f"{x:.2f} {y:.2f} Td",
            f"({_pdf_string(value).decode('cp1252')}) Tj", "ET")


def _stub_amount(value):
    if not isinstance(value, str):
        raise CheckPrintError("Pay stub amounts must be exact decimal strings.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise CheckPrintError("Pay stub amount is invalid.") from error
    if not amount.is_finite() or amount.quantize(Decimal("0.01")) != amount:
        raise CheckPrintError("Pay stub amounts must be in cents.")
    return amount


def export_payroll_check_pdf(vouchers, *, layout=None):
    """Render payroll voucher checks: the check on top and two pay stubs below.

    vouchers come from aera.payroll.prepare_payroll_check_vouchers, one page each.
    """
    if not isinstance(vouchers, (tuple, list)) or not vouchers:
        raise CheckPrintError("At least one payroll check voucher is required.")
    layout = layout or CheckPrintLayout()
    if not isinstance(layout, CheckPrintLayout):
        raise CheckPrintError("Check layout must be a CheckPrintLayout.")
    if 3 * layout.check_height + 2 * layout.vertical_gap > 792:
        raise CheckPrintError("The check and two stubs must fit on a US Letter page.")
    pages = []
    for voucher in vouchers:
        try:
            number, payee, pay_date = voucher["number"], voucher["payee_name"], voucher["pay_date"]
            amount, words = voucher["amount"], voucher["amount_words"]
            earnings, deductions = tuple(voucher["earnings"]), tuple(voucher["deductions"])
            gross, net = voucher["gross"], voucher["net"]
            columns = ("current", "year_to_date")
            figures = {name: {column: _stub_amount(part[column]) for column in columns}
                       for name, part in (("gross", gross), ("net", net))}
            for group in (earnings, deductions):
                for item in group:
                    if not isinstance(item["label"], str) or not item["label"].strip():
                        raise CheckPrintError("Each pay stub line needs a label.")
                    for column in columns:
                        _stub_amount(item[column])
        except (KeyError, TypeError, AttributeError) as error:
            raise CheckPrintError("Payroll check voucher is incomplete.") from error
        if not isinstance(amount, str) or words != amount_in_words(amount) or \
                Decimal(amount) != figures["net"]["current"]:
            raise CheckPrintError("Payroll check amount, words and net pay must agree.")
        for column in columns:
            earned = sum((Decimal(item[column]) for item in earnings), Decimal("0"))
            withheld = sum((Decimal(item[column]) for item in deductions), Decimal("0"))
            if earned != figures["gross"][column] or \
                    figures["gross"][column] - withheld != figures["net"][column]:
                raise CheckPrintError("Pay stub earnings and deductions must add up to gross and net pay.")
        try:
            date.fromisoformat(pay_date)
        except (TypeError, ValueError) as error:
            raise CheckPrintError("Pay date must be an ISO calendar date.") from error
        rows = ([("Earnings", "", "")] +
                [(item["label"], item["current"], item["year_to_date"]) for item in earnings] +
                [("Gross pay", gross["current"], gross["year_to_date"]), ("Deductions", "", "")] +
                [(item["label"], item["current"], item["year_to_date"]) for item in deductions] +
                [("Net pay", net["current"], net["year_to_date"])])
        if len(rows) > _STUB_ROWS or 36 + 13 * len(rows) > layout.check_height:
            raise CheckPrintError("Too many pay stub lines to fit on the voucher.")
        values = (number, pay_date, payee, words, f"${Decimal(amount):,.2f}",
                  f"Payroll {pay_date}")
        limits = (24, 10, 60, 90, 18, 80)
        if any(not isinstance(value, str) or len(value) > limit
               for value, limit in zip(values, limits)):
            raise CheckPrintError("A check field exceeds the printable length for the selected layout.")
        if any(not isinstance(cell, str) or len(cell) > 40 for row in rows for cell in row):
            raise CheckPrintError("A pay stub line is too long to print.")
        commands = [f"0.5 w 36.00 {792.0 - layout.check_height:.2f} 540 {layout.check_height:.2f} re S"]
        fields = ("check_number", "date", "payee", "amount_words", "amount_numeric", "memo")
        for field, value in zip(fields, values):
            x, y = getattr(layout, field)
            px, py = 36.0 + x + layout.horizontal_offset, 792.0 - (y + layout.vertical_offset)
            if not 0 <= px <= 612 or not 0 <= py <= 792:
                raise CheckPrintError("Layout offset places printed text outside the page.")
            commands.extend(_text_command(px, py, value))
        for stub in (1, 2):
            top = stub * (layout.check_height + layout.vertical_gap)
            commands.append(f"0.5 w 36.00 {792.0 - top - layout.check_height:.2f} "
                            f"540 {layout.check_height:.2f} re S")
            y = 792.0 - top - 20
            commands.extend(_text_command(48, y, f"{payee}   Check {number}   Pay date {pay_date}"))
            y -= 16
            for label, x in (("Item", 48), ("Current", 330), ("Year to date", 450)):
                commands.extend(_text_command(x, y, label, 9))
            for label, current, to_date in rows:
                y -= 13
                commands.extend(_text_command(48, y, label, 9))
                if current:
                    commands.extend(_text_command(330, y, current, 9))
                    commands.extend(_text_command(450, y, to_date, 9))
        pages.append(commands)
    return _pdf_document(pages)

"""Built-in blank check-stock layout templates for the check printer screen.

Each template is a starting point only. Positions are in Decimal millimetres from the top-left
corner of the page: x is the left edge, y is the top edge, width and height give the writing box.
No template is verified against any real check stock, printer or bank. The user must test the
alignment on the real blank stock before printing a check for payment.

The templates are data. They use aera.checks.CheckLayout, so every field stays inside the page.
"""
from decimal import Decimal as D, ROUND_HALF_UP

from aera.checks import CheckError, CheckLayout, LayoutField

MM_PER_INCH = D("25.4")
LETTER_WIDTH = D("215.9")   # 8.5 in
LETTER_HEIGHT = D("279.4")  # 11 in
SECTION = LETTER_HEIGHT / 3
ALIGNMENT_NOTICE = ("Templates only. Positions are not verified against any real check stock, "
                    "printer or bank. Test the alignment on your blank check stock first.")

_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
         "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
         "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
MAX_AMOUNT = D("999999999.99")


class CheckStockError(CheckError):
    """The amount or the stock choice cannot be used."""


def _below_thousand(value):
    parts = []
    hundreds, rest = divmod(value, 100)
    if hundreds:
        parts.append(f"{_ONES[hundreds]} hundred")
    if rest:
        if rest < 20:
            parts.append(_ONES[rest])
        else:
            tens, ones = divmod(rest, 10)
            parts.append(_TENS[tens] + (f"-{_ONES[ones]}" if ones else ""))
    return " ".join(parts)


def _whole_words(value):
    if value == 0:
        return "zero"
    groups = []
    for scale in (1_000_000_000, 1_000_000, 1_000):
        count, value = divmod(value, scale) if value >= scale else (0, value)
        if count:
            groups.append(f"{_whole_words(count)} {'billion' if scale == 1_000_000_000 else 'million' if scale == 1_000_000 else 'thousand'}")
    if value:
        groups.append(_below_thousand(value))
    return " ".join(groups)


def amount_words(amount):
    """USD amount in words, for example 'One hundred twenty-three and 50/100'.

    The amount must be a positive Decimal with at most two decimal places and below one billion.
    """
    if isinstance(amount, bool) or not isinstance(amount, D) or not amount.is_finite():
        raise CheckStockError("amount must be a positive Decimal with at most two decimal places.")
    if amount <= 0:
        raise CheckStockError("amount must be more than zero.")
    if amount > MAX_AMOUNT:
        raise CheckStockError("amount is too large for the amount-in-words line.")
    cents_total = amount.quantize(D("0.01"), rounding=ROUND_HALF_UP)
    if cents_total != amount:
        raise CheckStockError("amount must have at most two decimal places.")
    whole = int(cents_total)
    cents = int((cents_total - whole) * 100)
    words = _whole_words(whole)
    return f"{words[:1].upper()}{words[1:]} and {cents:02d}/100"


def _fields(top, width=D("120")):
    """Field boxes for one check whose check section starts at y = top (millimetres)."""
    return (
        LayoutField("check_number", D("12"), top + D("8"), D("30"), D("6")),
        LayoutField("date", D("148"), top + D("8"), D("42"), D("6")),
        LayoutField("payee", D("25"), top + D("20"), width, D("8")),
        LayoutField("amount", D("155"), top + D("20"), D("45"), D("8")),
        LayoutField("amount_words", D("25"), top + D("34"), D("170"), D("7")),
        LayoutField("address", D("25"), top + D("44"), D("95"), D("12")),
        LayoutField("memo", D("25"), top + D("60"), D("100"), D("7")),
        LayoutField("signature", D("140"), top + D("60"), D("60"), D("8")),
    )


def _stock(stock_id, name, description, top, width=D("120")):
    layout = CheckLayout(LETTER_WIDTH, LETTER_HEIGHT, _fields(top, width))
    return {"id": stock_id, "name": name, "description": description, "layout": layout}


STOCKS = (
    _stock("laser3_top", "Laser 3-per-page voucher check: check on top",
           "Three checks per sheet. The check is in the top third and the voucher lines are below it.",
           D("0")),
    _stock("laser3_middle", "Laser 3-per-page voucher check: check in the middle",
           "Three checks per sheet. The check is in the middle third with voucher space above and below.",
           SECTION),
    _stock("laser3_bottom", "Laser 3-per-page voucher check: check at the bottom",
           "Three checks per sheet. The check is in the bottom third and the voucher lines are above it.",
           SECTION * 2),
    _stock("full_page_voucher", "Single full-page voucher check",
           "One check on a letter-size page near the top, with space for a voucher below.",
           D("12")),
)


def list_stocks():
    """All built-in templates in display order: list of dicts with id, name, description, layout."""
    return [dict(item) for item in STOCKS]


def get_stock(stock_id):
    """One template by id. Raises CheckStockError for an unknown id."""
    for item in STOCKS:
        if item["id"] == stock_id:
            return dict(item)
    raise CheckStockError(f"Unknown blank check type {stock_id!r}.")

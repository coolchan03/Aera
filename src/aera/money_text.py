"""Exact money text for the calculators ported from the early core-bookkeeping work."""
from decimal import Decimal
from fractions import Fraction


def money(value):
    """Exact two-place decimal text. Refuses values that would need rounding."""
    value = Fraction(value)
    cents = value * 100
    if cents.denominator != 1:
        raise ValueError("Value is not a whole number of cents.")
    return str((Decimal(cents.numerator) / 100).quantize(Decimal("0.01")))


def parse_money(text):
    """Exact decimal text to Fraction. Floats are refused."""
    if isinstance(text, bool) or not isinstance(text, (str, int, Fraction, Decimal)):
        raise ValueError("Use an exact decimal string for money.")
    try:
        value = Fraction(Decimal(text)) if isinstance(text, str) else Fraction(text)
    except (ArithmeticError, ValueError) as error:
        raise ValueError("Use an exact decimal string for money.") from error
    return value



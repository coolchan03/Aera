"""Turn Python's own wording for a blank or mistyped box into something a person can act on."""
import re

_PATTERNS = (
    (re.compile(r"\[?<class 'decimal\.\w+'>\]?"), "enter a number in each amount box"),
    (re.compile(r"Invalid isoformat string: '[^']*'"), "enter each date as YYYY-MM-DD"),
    (re.compile(r"invalid literal for int\(\) with base 10: '[^']*'"), "enter a whole number in each number box"),
)


def plain(error):
    text = str(error)
    for pattern, words in _PATTERNS:
        text = pattern.sub(words, text)
    return text[:1].upper() + text[1:] if text.startswith(("enter ",)) else text

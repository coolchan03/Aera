"""Turn Python's own wording for a blank or mistyped box into something a person can act on."""
import re

_PATTERNS = (
    (re.compile(r"\[?<class 'decimal\.\w+'>\]?"), "enter a number in each amount box"),
    (re.compile(r"Invalid isoformat string: '[^']*'"), "enter each date as YYYY-MM-DD"),
    (re.compile(r"invalid literal for int\(\) with base 10: '[^']*'"), "enter a whole number in each number box"),
)


# Python's words for a value of the wrong kind, which only a request the app's own pages never send causes.
_WRONG_KIND = re.compile(r"object has no attribute|object is not (iterable|subscriptable)|unhashable type|"
                         r"values to unpack|should be a str or an os\.PathLike|expected str|must be str")


def plain(error):
    text = str(error)
    if isinstance(error, (TypeError, AttributeError, KeyError)) or _WRONG_KIND.search(text):
        return "That request had a value of the wrong kind. Nothing was changed."
    for pattern, words in _PATTERNS:
        text = pattern.sub(words, text)
    return text[:1].upper() + text[1:] if text.startswith(("enter ",)) else text

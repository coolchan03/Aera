"""What a person types in an amount box: "1,200.00" and "$1,200" mean 1200.00. A comma anywhere else, such as
"1,5", is left in place so the number is refused rather than guessed at."""
import re

_GROUPED = re.compile(r"-?[0-9]{1,3}(,[0-9]{3})+(\.[0-9]*)?\Z")


def plain(text):
    value = str(text).strip()
    if value.startswith("$"):
        value = value[1:].strip()
    elif value.startswith("-$"):
        value = "-" + value[2:].strip()
    return value.replace(",", "") if _GROUPED.match(value) else value

"""DRAFT (M18.01, M18.02): checks, vouchers and payroll checks; numbering,
reprints and positive pay.

- Amount in words for a check line (whole dollars and cents, up to 999,999.99).
- Layout is a list of fields with inch positions; overlapping fields are refused.
- Numbers come from a per-account sequence; a number is never reused, a void keeps its number.
- A reprint is recorded, never replaces the original record.
- Positive pay: the issued list is compared to what the bank presents.
"""

from __future__ import annotations

from decimal import Decimal

ONES = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
        "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _under_1000(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(ONES[n // 100] + " hundred")
        n %= 100
    if n >= 20:
        t = TENS[n // 10]
        if n % 10:
            t += "-" + ONES[n % 10]
        parts.append(t)
    elif n > 0:
        parts.append(ONES[n])
    return " ".join(parts)


def amount_in_words(amount: Decimal) -> str:
    cents = int((Decimal(amount) * 100).to_integral_value())
    if cents < 0 or cents > 99999999:
        raise ValueError("Amount out of range for a check")
    dollars, c = divmod(cents, 100)
    if dollars == 0:
        words = "zero"
    else:
        chunks = []
        thousands, rest = divmod(dollars, 1000)
        if thousands:
            chunks.append(_under_1000(thousands) + " thousand")
        if rest:
            chunks.append(_under_1000(rest))
        words = " ".join(chunks)
    return f"{words[0].upper() + words[1:]} and {c:02d}/100 dollars"


def layout_problems(fields: list[dict]) -> list[str]:
    """Each field is {name, x, y, w, h} in inches. Two fields that overlap are reported."""
    problems = []
    for i, a in enumerate(fields):
        for b in fields[i + 1:]:
            if a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]:
                problems.append(f"{a['name']} overlaps {b['name']}")
    return problems


class CheckSequence:
    def __init__(self, account: str, next_number: int):
        self.account = account
        self.next_number = next_number
        self.checks: dict[int, dict] = {}
        self.reprints: list[dict] = []

    def issue(self, payee: str, amount: Decimal, on: str, memo: str = "") -> dict:
        num = self.next_number
        self.next_number += 1
        rec = {"number": num, "account": self.account, "payee": payee, "amount": Decimal(amount),
               "date": on, "memo": memo, "words": amount_in_words(amount), "status": "issued"}
        self.checks[num] = rec
        return rec

    def void(self, number: int, by: str) -> None:
        if number not in self.checks:
            raise LookupError("No such check")
        self.checks[number]["status"] = "void"
        self.checks[number]["voided_by"] = by  # the number is kept; never reused

    def reprint(self, number: int, by: str, reason: str) -> None:
        if number not in self.checks:
            raise LookupError("No such check")
        self.reprints.append({"number": number, "by": by, "reason": reason})


def positive_pay(issued: list[dict], presented: list[dict]) -> dict:
    """issued/presented: {number, amount}. Returns exceptions both ways."""
    iss = {c["number"]: Decimal(c["amount"]) for c in issued if c.get("status", "issued") == "issued"}
    pres = {p["number"]: Decimal(p["amount"]) for p in presented}
    not_presented = sorted(set(iss) - set(pres))
    unknown = sorted(set(pres) - set(iss))
    mismatched = sorted(n for n in set(iss) & set(pres) if iss[n] != pres[n])
    return {"not_presented": not_presented, "unissued_presented": unknown, "amount_mismatch": mismatched,
            "clean": not (not_presented or unknown or mismatched)}

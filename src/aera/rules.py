"""User transaction rules for imported bank and card lines.

A rule says "when a line looks like this, propose these fields". Nothing here
posts to the ledger: apply_rules returns a proposal with an explanation of
which rules matched, and a person approves it before it is posted through the
normal journal boundary.

This module also holds the shared input type, BankLine, and the description
cleaner used by the rules, the categorizer and recurring detection.
"""
from dataclasses import dataclass, field as dc_field
from datetime import date
from fractions import Fraction
import re

from .money_text import money, parse_money

TEXT_FIELDS = frozenset({"description", "vendor", "memo", "account_id"})
TEXT_OPERATORS = frozenset({"contains", "equals", "starts_with", "regex"})
AMOUNT_OPERATORS = frozenset({"equals", "less_than", "greater_than", "between"})
DIRECTIONS = frozenset({"in", "out"})
ACTION_FIELDS = ("category_account_id", "vendor", "memo", "labels")
REGEX_MAX_LENGTH = 200
REGEX_SUBJECT_LIMIT = 1000

# ----- shared input ---------------------------------------------------------


@dataclass(frozen=True)
class BankLine:
    """One imported bank or card line. Amount is negative for money out."""
    line_id: str
    on: date
    description: str
    amount: Fraction
    account_id: str = ""
    vendor: str = ""
    category_account_id: str = ""
    memo: str = ""

    def __post_init__(self):
        if not isinstance(self.line_id, str) or not self.line_id:
            raise ValueError("A bank line needs a line ID.")
        if type(self.on) is not date:
            raise ValueError("A bank line's date must be a date.")
        if isinstance(self.amount, bool) or not isinstance(self.amount, (Fraction, int)):
            raise ValueError("A bank line's amount must be exact, not a float.")
        object.__setattr__(self, "amount", Fraction(self.amount))
        for name in ("description", "account_id", "vendor", "category_account_id", "memo"):
            if not isinstance(getattr(self, name), str):
                raise ValueError(f"A bank line's {name} must be text.")

    @property
    def direction(self):
        return direction_of(self.amount)

    def as_dict(self):
        return {"line_id": self.line_id, "on": self.on.isoformat(), "description": self.description,
                "amount": money(self.amount), "account_id": self.account_id, "vendor": self.vendor,
                "category_account_id": self.category_account_id, "memo": self.memo}


_LINE_KEYS = {"line_id", "on", "description", "amount", "account_id", "vendor",
              "category_account_id", "memo"}


def bank_line_from_dict(raw):
    """Build a BankLine from stored JSON. The amount must be exact decimal text."""
    if not isinstance(raw, dict):
        raise ValueError("A bank line must be an object.")
    unknown = set(raw) - _LINE_KEYS
    if unknown:
        raise ValueError(f"A bank line has unknown fields: {', '.join(sorted(unknown))}.")
    for key in ("line_id", "on", "description", "amount"):
        if key not in raw:
            raise ValueError(f"A bank line needs {key}.")
    if not isinstance(raw["amount"], str):
        raise ValueError("A bank line's amount must be exact decimal text, such as \"-12.50\".")
    try:
        on = date.fromisoformat(raw["on"]) if isinstance(raw["on"], str) else None
    except ValueError:
        on = None
    if on is None:
        raise ValueError("A bank line's date must be written as YYYY-MM-DD.")
    try:
        amount = parse_money(raw["amount"])
    except ValueError as error:
        raise ValueError("A bank line's amount must be exact decimal text, such as \"-12.50\".") from error
    return BankLine(raw["line_id"], on, raw["description"], amount,
                    **{k: raw[k] for k in ("account_id", "vendor", "category_account_id", "memo") if k in raw})


def direction_of(amount):
    """"in" for money in, "out" for money out, "" for zero."""
    if amount > 0:
        return "in"
    if amount < 0:
        return "out"
    return ""


# ----- description cleaning -------------------------------------------------

_NOISE_WORDS = frozenset({"pos", "debit", "purchase", "ach", "card", "checkcard", "dbt", "visa"})
_STATES = frozenset("""al ak az ar ca co ct de fl ga hi id il in ia ks ky la me md ma mi mn ms mo
mt ne nv nh nj nm ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa wv wi wy dc""".split())
_DATE = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b")
_STORE_NUMBER = re.compile(r"#\s*\d+")
_MASKED = re.compile(r"\b[x*]+\d+\b|\*+\d+")
_LONG_DIGITS = re.compile(r"\d{4,}")
_PUNCTUATION = re.compile(r"[^a-z0-9&.'\- ]+")


def normalize_description(text):
    """Lowercase and strip card or terminal noise so similar lines compare equal.

    Removes dates, store numbers like "#1234", masked card numbers, long digit
    runs, words such as "pos", "debit", "purchase", "ach", "card" and
    "checkcard", and a trailing US state code. Whitespace is collapsed.
    """
    if not isinstance(text, str):
        raise ValueError("A description must be text.")
    text = text.lower()
    text = _DATE.sub(" ", text)
    text = _STORE_NUMBER.sub(" ", text)
    text = _MASKED.sub(" ", text)
    text = _LONG_DIGITS.sub(" ", text)
    text = _PUNCTUATION.sub(" ", text)
    tokens = []
    for token in text.split():
        token = token.strip(".'-")
        if token and token not in _NOISE_WORDS:
            tokens.append(token)
    if len(tokens) >= 3 and tokens[-1] in _STATES:
        tokens.pop()
    return " ".join(tokens)


# ----- rules ----------------------------------------------------------------


def _nested_repeat(pattern):
    """True when a repeated group contains a repeat or an alternation.

    Examples are (a+)+, ((a*)b)* and (a|ab)+. Such patterns can take
    exponential time on some text, so they are refused. A character class
    such as [ab]+ does the same job as (a|b)+ safely.
    """
    stack, i, n = [False], 0, len(pattern)

    def repeat_at(j):
        if j < n and pattern[j] in "*+?":
            return pattern[j] != "?"
        if j < n and pattern[j] == "{":
            match = re.match(r"\{(\d*)(,?)(\d*)\}", pattern[j:])
            return bool(match) and match.group(2) == ","
        return False

    while i < n:
        ch = pattern[i]
        if ch == "\\":
            i += 2
            if repeat_at(i):
                stack[-1] = True
            continue
        if ch == "[":
            j = i + 1
            if j < n and pattern[j] == "^":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 2 if pattern[j] == "\\" else 1
            i = j + 1
            if repeat_at(i):
                stack[-1] = True
            continue
        if ch == "(":
            stack.append(False)
        elif ch == "|" and len(stack) > 1:
            stack[-1] = True
        elif ch == ")" and len(stack) > 1:
            inner = stack.pop()
            if repeat_at(i + 1):
                if inner:
                    return True
                stack[-1] = True
            elif inner:
                stack[-1] = True
        elif repeat_at(i + 1):
            stack[-1] = True
        i += 1
    return False


def _check_regex(pattern):
    if len(pattern) > REGEX_MAX_LENGTH:
        raise ValueError(f"A rule's pattern is longer than {REGEX_MAX_LENGTH} characters.")
    if re.search(r"\\[1-9]|\(\?P=", pattern):
        raise ValueError("A rule's pattern may not use back-references.")
    if _nested_repeat(pattern):
        raise ValueError("A rule's pattern repeats a group that already repeats or holds "
                         "a choice (|); simplify it, for example [ab]+ instead of (a|b)+.")
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as error:
        raise ValueError(f"A rule's pattern is not a valid regular expression: {error}.") from error


def _rule_amount(value, label):
    if isinstance(value, float):
        raise ValueError(f"{label} must be exact decimal text, not a float.")
    try:
        amount = parse_money(value)
    except ValueError as error:
        raise ValueError(f"{label} must be an exact decimal amount.") from error
    if amount < 0:
        raise ValueError(f"{label} compares the size of the amount, so it cannot be negative; "
                         "use a direction condition for money in or out.")
    return amount


@dataclass(frozen=True)
class Condition:
    """One test on a line. Text tests ignore case; amount tests use the size of the amount."""
    field: str
    operator: str
    value: object
    _compiled: object = dc_field(default=None, compare=False, repr=False)

    def __post_init__(self):
        if self.field in TEXT_FIELDS:
            if self.operator not in TEXT_OPERATORS:
                raise ValueError(f"A {self.field} condition must use contains, equals, starts_with or regex.")
            if not isinstance(self.value, str) or not self.value:
                raise ValueError(f"A {self.field} condition needs non-empty text to compare.")
            if self.operator == "regex":
                object.__setattr__(self, "_compiled", _check_regex(self.value))
        elif self.field == "amount":
            if self.operator not in AMOUNT_OPERATORS:
                raise ValueError("An amount condition must use equals, less_than, greater_than or between.")
            if self.operator == "between":
                if not isinstance(self.value, (list, tuple)) or len(self.value) != 2:
                    raise ValueError("An amount between condition needs a low and a high amount.")
                low = _rule_amount(self.value[0], "The low amount")
                high = _rule_amount(self.value[1], "The high amount")
                if low > high:
                    raise ValueError("An amount between condition's low amount is above its high amount.")
                object.__setattr__(self, "value", (low, high))
            else:
                object.__setattr__(self, "value", _rule_amount(self.value, "A condition amount"))
        elif self.field == "direction":
            if self.operator != "equals":
                raise ValueError("A direction condition must use equals.")
            if self.value not in DIRECTIONS:
                raise ValueError("A direction condition must be \"in\" or \"out\".")
        else:
            raise ValueError(f"A condition cannot test the field {self.field!r}.")

    def matches(self, line):
        if self.field in TEXT_FIELDS:
            text = getattr(line, self.field).lower()
            wanted = self.value.lower()
            if self.operator == "contains":
                return wanted in text
            if self.operator == "equals":
                return text == wanted
            if self.operator == "starts_with":
                return text.startswith(wanted)
            return self._compiled.search(getattr(line, self.field)[:REGEX_SUBJECT_LIMIT]) is not None
        if self.field == "amount":
            size = abs(line.amount)
            if self.operator == "equals":
                return size == self.value
            if self.operator == "less_than":
                return size < self.value
            if self.operator == "greater_than":
                return size > self.value
            return self.value[0] <= size <= self.value[1]
        return line.direction == self.value

    def as_dict(self):
        if self.field == "amount":
            value = [money(v) for v in self.value] if self.operator == "between" else money(self.value)
        else:
            value = self.value
        return {"field": self.field, "operator": self.operator, "value": value}


def condition_from_dict(raw):
    if isinstance(raw, Condition):
        return raw
    if not isinstance(raw, dict) or set(raw) != {"field", "operator", "value"}:
        raise ValueError("A condition must have exactly field, operator and value.")
    return Condition(raw["field"], raw["operator"], raw["value"])


def _check_actions(actions):
    if not isinstance(actions, dict) or not actions:
        raise ValueError("A rule needs at least one action.")
    unknown = set(actions) - set(ACTION_FIELDS)
    if unknown:
        raise ValueError(f"A rule has unknown actions: {', '.join(sorted(unknown))}.")
    clean = {}
    for key in ACTION_FIELDS:
        if key not in actions:
            continue
        value = actions[key]
        if key == "labels":
            if not isinstance(value, (list, tuple)) or not value:
                raise ValueError("A rule's labels must be a non-empty list of text.")
            labels = []
            for label in value:
                if not isinstance(label, str) or not label.strip():
                    raise ValueError("Each rule label must be non-empty text.")
                if label.strip() not in labels:
                    labels.append(label.strip())
            clean[key] = tuple(labels)
        else:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"A rule's {key} must be non-empty text.")
            clean[key] = value.strip()
    return clean


@dataclass(frozen=True)
class Rule:
    """A user rule: every condition must match; actions fill proposal fields."""
    rule_id: str
    name: str
    priority: int
    conditions: tuple
    actions: dict
    enabled: bool = True
    stop: bool = True

    def __post_init__(self):
        if not isinstance(self.rule_id, str) or not self.rule_id:
            raise ValueError("A rule needs a rule ID.")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("A rule needs a name.")
        if type(self.priority) is not int:
            raise ValueError("A rule's priority must be a whole number.")
        if not isinstance(self.conditions, (list, tuple)) or not self.conditions:
            raise ValueError("A rule needs at least one condition.")
        if type(self.enabled) is not bool or type(self.stop) is not bool:
            raise ValueError("A rule's enabled and stop settings must be true or false.")
        object.__setattr__(self, "conditions", tuple(condition_from_dict(c) for c in self.conditions))
        object.__setattr__(self, "actions", _check_actions(self.actions))

    def matches(self, line):
        return all(condition.matches(line) for condition in self.conditions)

    def as_dict(self):
        actions = {k: list(v) if k == "labels" else v for k, v in self.actions.items()}
        return {"rule_id": self.rule_id, "name": self.name, "priority": self.priority,
                "conditions": [c.as_dict() for c in self.conditions], "actions": actions,
                "enabled": self.enabled, "stop": self.stop}


_RULE_KEYS = {"rule_id", "name", "priority", "conditions", "actions", "enabled", "stop"}


def rule_from_dict(raw):
    """Build a Rule from stored JSON, checking every field."""
    if not isinstance(raw, dict):
        raise ValueError("A rule must be an object.")
    unknown = set(raw) - _RULE_KEYS
    if unknown:
        raise ValueError(f"A rule has unknown fields: {', '.join(sorted(unknown))}.")
    for key in ("rule_id", "name", "priority", "conditions", "actions"):
        if key not in raw:
            raise ValueError(f"A rule needs {key}.")
    if not isinstance(raw["conditions"], list):
        raise ValueError("A rule's conditions must be a list.")
    return Rule(raw["rule_id"], raw["name"], raw["priority"], tuple(raw["conditions"]),
                raw["actions"], raw.get("enabled", True), raw.get("stop", True))


@dataclass(frozen=True)
class RuleResult:
    """What the rules propose for one line. A person approves it before posting."""
    line_id: str
    matched_rule_ids: tuple
    proposal: dict
    explanation: str

    def as_dict(self):
        return {"line_id": self.line_id, "matched_rule_ids": list(self.matched_rule_ids),
                "proposal": dict(self.proposal), "explanation": self.explanation}


def apply_rules(rules, line):
    """Apply enabled rules by ascending priority, then rule ID.

    An earlier rule's field is never overwritten by a later one; labels add up.
    A matching rule with stop set ends the run.
    """
    if not isinstance(line, BankLine):
        raise ValueError("Rules apply to a BankLine.")
    rules = list(rules)
    seen = set()
    for rule in rules:
        if not isinstance(rule, Rule):
            raise ValueError("Every rule must be a Rule.")
        if rule.rule_id in seen:
            raise ValueError(f"Two rules share the ID {rule.rule_id!r}.")
        seen.add(rule.rule_id)
    proposal, matched, notes = {}, [], []
    for rule in sorted((r for r in rules if r.enabled), key=lambda r: (r.priority, r.rule_id)):
        if not rule.matches(line):
            continue
        matched.append(rule.rule_id)
        set_now, kept = [], []
        for key, value in rule.actions.items():
            if key == "labels":
                labels = proposal.setdefault("labels", [])
                added = [label for label in value if label not in labels]
                labels.extend(added)
                if added:
                    set_now.append("labels")
            elif key in proposal:
                kept.append(key)
            else:
                proposal[key] = value
                set_now.append(key)
        note = f"Rule {rule.name!r} ({rule.rule_id}) matched"
        note += f" and set {', '.join(set_now)}" if set_now else " but set nothing new"
        if kept:
            note += f"; {', '.join(kept)} kept from an earlier rule"
        if rule.stop:
            note += "; it stops later rules"
        notes.append(note + ".")
        if rule.stop:
            break
    explanation = " ".join(notes) if notes else "No rule matched."
    return RuleResult(line.line_id, tuple(matched), proposal, explanation)

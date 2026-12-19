"""Categorisation rules for saved bank-feed lines: records group "bank_rules".

A rule watches the saved line. It has:
- direction: "any" (money in or out), "in" (amount above zero) or "out" (amount below zero);
- account scope: one bank account id, or None for all bank accounts;
- conditions (1 to 5), matched with "all" (every condition, AND) or "any" (at least one, OR):
  field "description" (the only text stored per line, so the raw bank text and the description
  are the same) or "amount" (absolute value), with operator "contains", "does_not_contain" or
  "is_exactly";
- category account, and optional auto_post (off by default).

Rules are checked in saved order; the first rule that matches wins. Applying rules never
changes a line that already has a treatment. Auto-post is only on for a rule the user marked.
Nothing here keeps a second ledger: posting goes through aera.bank_review.post_line.
"""
import csv
import io
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera.company_records import load_state, update_group

GROUP = "bank_rules"
DIRECTIONS = ("any", "in", "out")
DIRECTION_LABELS = {"any": "Money in or out", "in": "Money in", "out": "Money out"}
MATCHES = ("all", "any")
MATCH_LABELS = {"all": "All conditions (AND)", "any": "Any condition (OR)"}
FIELDS = ("description", "amount")
FIELD_LABELS = {"description": "Description", "amount": "Amount"}
OPERATORS = ("contains", "does_not_contain", "is_exactly")
OPERATOR_LABELS = {"contains": "Contains", "does_not_contain": "Does not contain",
                   "is_exactly": "Is exactly"}
MAX_CONDITIONS = 5
CSV_HEADER = ["direction", "scope", "match", "auto_post", "category"] + [
    f"cond{n}_{part}" for n in range(1, MAX_CONDITIONS + 1) for part in ("field", "operator", "value")]


class BankRuleError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200):
    if not isinstance(value, str):
        raise BankRuleError(f"{label} must be text. Nothing was saved.")
    text = value.strip()
    if not text or len(text) > limit:
        raise BankRuleError(f"{label} must be 1 to {limit} characters. Nothing was saved.")
    return text


def _rule_id(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise BankRuleError("Rule id is required and must be at most 128 characters.")
    return value.strip()


def _account(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise BankRuleError(f"{label} is required. Nothing was saved.")
    return value.strip()


def _amount_text(value):
    if isinstance(value, bool):
        raise BankRuleError("Amount value must be a number. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise BankRuleError("Amount value must be a number. Nothing was saved.") from None
    if not number.is_finite():
        raise BankRuleError("Amount value must be finite. Nothing was saved.")
    text = format(abs(number), "f")
    return text if "." in text else text + ".00"


@dataclass(frozen=True)
class Condition:
    field: str
    operator: str
    value: str

    def matches(self, description, amount):
        if self.field == "amount":
            return Decimal(abs(amount)) == Decimal(self.value)
        text = (description or "").casefold()
        term = self.value.casefold()
        if self.operator == "contains":
            return term in text
        if self.operator == "does_not_contain":
            return term not in text
        return text == term

    def to_dict(self):
        return {"field": self.field, "operator": self.operator, "value": self.value}

    @classmethod
    def from_dict(cls, raw):
        if not isinstance(raw, dict) or set(raw) != {"field", "operator", "value"}:
            raise BankRuleError("a saved rule condition has missing or unknown fields")
        return make_condition(raw["field"], raw["operator"], raw["value"])


def make_condition(field, operator, value):
    if field not in FIELDS:
        raise BankRuleError(f"Rule condition field must be one of {', '.join(FIELDS)}. Nothing was saved.")
    if operator not in OPERATORS:
        raise BankRuleError(f"Rule condition operator must be one of {', '.join(OPERATORS)}. "
                            "Nothing was saved.")
    if field == "amount":
        if operator != "is_exactly":
            raise BankRuleError("An amount condition only supports Is exactly. Nothing was saved.")
        return Condition("amount", "is_exactly", _amount_text(value))
    return Condition("description", operator, _text(value, "Condition value"))


@dataclass(frozen=True)
class BankRule:
    rule_id: str
    conditions: tuple
    category_account_id: str
    direction: str = "any"
    scope_account_id: object = None
    match: str = "all"
    auto_post: bool = False

    def applies(self, amount, bank_account_id=None):
        """Direction and account scope of the rule."""
        if self.scope_account_id is not None and self.scope_account_id != bank_account_id:
            return False
        if self.direction == "in":
            return amount > 0
        if self.direction == "out":
            return amount < 0
        return True

    def matches(self, description, amount, bank_account_id=None):
        """True when the scope applies and the conditions pass under All or Any."""
        if not self.applies(amount, bank_account_id):
            return False
        results = [condition.matches(description, amount) for condition in self.conditions]
        return all(results) if self.match == "all" else any(results)

    def describe(self):
        """Short text of the conditions for notices and the rules list."""
        parts = [f"{FIELD_LABELS[c.field]} {OPERATOR_LABELS[c.operator]} {c.value!r}"
                 for c in self.conditions]
        prefix = "All" if self.match == "all" else "Any"
        return f"{prefix}: " + ", ".join(parts)

    def to_dict(self):
        return {"rule_id": self.rule_id, "direction": self.direction, "scope_account_id": self.scope_account_id,
                "match": self.match, "conditions": [c.to_dict() for c in self.conditions],
                "category_account_id": self.category_account_id, "auto_post": bool(self.auto_post)}

    @classmethod
    def from_dict(cls, raw):
        if not isinstance(raw, dict):
            raise BankRuleError("a saved bank rule is not an object")
        if "contains" in raw or "excludes" in raw:
            # Early rule layout from this same session: contains / excludes text and account_id.
            conditions = [{"field": "description", "operator": "contains", "value": v} for v in raw["contains"]]
            conditions += [{"field": "description", "operator": "does_not_contain", "value": v}
                           for v in raw["excludes"]]
            raw = {"rule_id": raw["rule_id"], "conditions": conditions, "category_account_id": raw["account_id"],
                   "direction": "any", "scope_account_id": None, "match": "all", "auto_post": False}
        expected = {"rule_id", "direction", "scope_account_id", "match", "conditions", "category_account_id",
                    "auto_post"}
        if set(raw) != expected:
            raise BankRuleError("a saved bank rule has missing or unknown fields")
        return make_rule(rule_id=raw["rule_id"], direction=raw["direction"], scope_account_id=raw["scope_account_id"],
                         match=raw["match"], conditions=raw["conditions"],
                         category_account_id=raw["category_account_id"], auto_post=raw["auto_post"])


def _condition(value):
    if isinstance(value, Condition):
        return make_condition(value.field, value.operator, value.value)
    if isinstance(value, dict):
        return Condition.from_dict(value)
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return make_condition(value[0], value[1], value[2])
    raise BankRuleError("Rule condition must be (field, operator, value). Nothing was saved.")


def make_rule(conditions=(), category_account_id="", direction="any", scope_account_id=None, match="all",
              auto_post=False, rule_id=None):
    """Build a valid rule. Needs 1 to 5 conditions, a category account and valid scope values."""
    if direction not in DIRECTIONS:
        raise BankRuleError(f"Rule direction must be one of {', '.join(DIRECTIONS)}. Nothing was saved.")
    if match not in MATCHES:
        raise BankRuleError(f"Rule match must be one of {', '.join(MATCHES)}. Nothing was saved.")
    if isinstance(conditions, (str, dict)) or not isinstance(conditions, (list, tuple)):
        raise BankRuleError("Rule conditions must be a list. Nothing was saved.")
    built = tuple(_condition(item) for item in conditions)
    if not built:
        raise BankRuleError("A rule needs at least one condition. Nothing was saved.")
    if len(built) > MAX_CONDITIONS:
        raise BankRuleError(f"A rule can have at most {MAX_CONDITIONS} conditions. Nothing was saved.")
    if not isinstance(auto_post, bool):
        raise BankRuleError("Auto-post must be true or false. Nothing was saved.")
    return BankRule(_rule_id(rule_id) if rule_id is not None else uuid4().hex, built,
                    _account(category_account_id, "Rule category account"), direction,
                    None if scope_account_id in (None, "") else _account(scope_account_id, "Rule account scope"),
                    match, auto_post)


def load_rules(store):
    """Saved rules in priority order. Empty when no rules were saved. A damaged list is refused."""
    raw = load_state(store).get(GROUP, [])
    if not isinstance(raw, list):
        raise BankRuleError("saved bank rules are not a list")
    rules = tuple(BankRule.from_dict(item) for item in raw)
    if len({rule.rule_id for rule in rules}) != len(rules):
        raise BankRuleError("saved bank rules contain a duplicate rule id")
    return rules


def _encode(rules):
    return [rule.to_dict() for rule in rules]


def _store(store, rules):
    update_group(store, GROUP, list, lambda _old: (_encode(rules), None))


def save_rule(store, rule):
    """Add a rule, or replace the saved rule with the same id in place. Returns the saved rules."""
    if not isinstance(rule, BankRule):
        raise BankRuleError("Rule must be a BankRule. Nothing was saved.")
    valid = BankRule.from_dict(rule.to_dict())
    rules = load_rules(store)
    if any(item.rule_id == valid.rule_id for item in rules):
        rules = tuple(valid if item.rule_id == valid.rule_id else item for item in rules)
    else:
        rules = rules + (valid,)
    _store(store, rules)
    return rules


def remove_rule(store, rule_id):
    """Remove one saved rule by id. Returns the remaining rules."""
    rules = load_rules(store)
    kept = tuple(item for item in rules if item.rule_id != rule_id)
    if len(kept) == len(rules):
        raise BankRuleError(f"No saved rule with id {rule_id!r}. Nothing was removed.")
    _store(store, kept)
    return kept


def move_rule(store, rule_id, offset):
    """Move a rule up (offset -1) or down (offset 1) in priority order. Returns the saved rules."""
    rules = load_rules(store)
    index = next((i for i, item in enumerate(rules) if item.rule_id == rule_id), None)
    if index is None:
        raise BankRuleError(f"No saved rule with id {rule_id!r}. Nothing was moved.")
    target = max(0, min(len(rules) - 1, index + offset))
    if target == index:
        return rules
    moved = list(rules)
    moved.insert(target, moved.pop(index))
    rules = tuple(moved)
    _store(store, rules)
    return rules


def pick_rule(rules, description, amount, bank_account_id=None):
    """The first rule in priority order that applies and matches, or None."""
    for rule in rules:
        if rule.matches(description, amount, bank_account_id):
            return rule
    return None


def rules_to_csv(rules):
    """Rules as CSV text (one row per rule, conditions in columns cond1..cond5)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    for rule in rules:
        row = [rule.direction, rule.scope_account_id or "", rule.match, "true" if rule.auto_post else "false",
               rule.category_account_id]
        for n in range(MAX_CONDITIONS):
            if n < len(rule.conditions):
                c = rule.conditions[n]
                row += [c.field, c.operator, c.value]
            else:
                row += ["", "", ""]
        writer.writerow(row)
    return out.getvalue()


def rules_from_csv(text):
    """Parse CSV text into rules, all validated before any is used. rule_id values are left empty."""
    try:
        rows = list(csv.DictReader(io.StringIO(text)))
    except csv.Error as error:
        raise BankRuleError(f"Rules file could not be read: {error}. Nothing was imported.") from None
    if not rows:
        raise BankRuleError("Rules file has no rows. Nothing was imported.")
    rules = []
    for number, row in enumerate(rows, start=2):
        try:
            if not any((v or "").strip() for v in row.values()):
                continue
            conditions = []
            for n in range(1, MAX_CONDITIONS + 1):
                field, operator, value = (row.get(f"cond{n}_field", ""), row.get(f"cond{n}_operator", ""),
                                          row.get(f"cond{n}_value", ""))
                if field or operator or value:
                    conditions.append((field, operator, value))
            auto = (row.get("auto_post") or "").strip().lower()
            if auto not in ("true", "false"):
                raise BankRuleError("auto_post must be true or false")
            rules.append(make_rule(conditions=conditions, category_account_id=row.get("category", ""),
                                   direction=(row.get("direction") or "").strip(),
                                   scope_account_id=(row.get("scope") or "").strip() or None,
                                   match=(row.get("match") or "").strip(), auto_post=auto == "true"))
        except BankRuleError as error:
            raise BankRuleError(f"Rules file row {number}: {error}") from None
    if not rules:
        raise BankRuleError("Rules file has no rules. Nothing was imported.")
    return tuple(rules)

"""Bank rules, suggestions and recurring items over the saved bank lines, without Qt."""
from datetime import date
from fractions import Fraction
import uuid

from aera import recurring, rules
from aera.categorize import Categorizer
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import services


def _line(raw):
    return rules.BankLine(raw["provider_id"], date.fromisoformat(raw["date"]), raw["description"],
                          Fraction(str(raw["amount"])),
                          category_account_id=raw.get("category_account_id") or "")


def saved_rules(workspace):
    saved = load_state(CompanyStore(workspace.path)).get("bank_rules") or []
    return [rules.rule_from_dict(r) for r in saved]


def add_rule(workspace, text, account):
    text = str(text).strip()
    if not text or not account:
        raise ValueError("Enter the description text and choose an account.")
    rule = rules.Rule(uuid.uuid4().hex, text, len(saved_rules(workspace)) + 1,
                      ({"field": "description", "operator": "contains", "value": text},),
                      {"category_account_id": account})

    def mutate(current):
        return list(current) + [rule.as_dict()], rule

    update_group(CompanyStore(workspace.path), "bank_rules", list, mutate)


def review(workspace):
    """(suggestions, recurring). A suggestion is (provider id, date, description, amount, account id, why, how sure):
    how sure is "rule" for a saved rule, a percentage from past examples, or "" with no suggestion."""
    book = services.banking_state(workspace)["book"]
    if not book:
        return None
    saved = saved_rules(workspace)
    lines = [_line(raw) for raw in book["lines"]]
    history = Categorizer()
    history.learn(lines)
    suggestions = []
    for line in lines:
        if line.category_account_id:
            continue
        account, why, sure = "", "no rule or past example matched", ""
        result = rules.apply_rules(saved, line)
        if result.proposal.get("category_account_id"):
            account, why, sure = result.proposal["category_account_id"], result.explanation, "rule"
        else:
            guess = history.suggest(line)
            if guess is not None:
                account, why, sure = guess.category_account_id, guess.reason, f"{guess.confidence:.0%}"
        suggestions.append((line.line_id, line.on.isoformat(), line.description, f"{float(line.amount):.2f}",
                            account, why, sure))
    found = [(s.label, s.cadence, s.as_dict()["typical_amount"], s.next_expected.isoformat())
             for s in recurring.find_recurring(lines)]
    return suggestions, found

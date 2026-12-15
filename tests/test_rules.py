from datetime import date
from fractions import Fraction
import json
import unittest

from aera.rules import (BankLine, Rule, apply_rules, bank_line_from_dict, normalize_description,
                        rule_from_dict)


def line(description, amount, line_id="L1", **extra):
    return BankLine(line_id, date(2026, 3, 4), description, Fraction(amount), **extra)


def rule(rule_id, priority, conditions, actions, **extra):
    return rule_from_dict({"rule_id": rule_id, "name": f"Rule {rule_id}", "priority": priority,
                           "conditions": conditions, "actions": actions, **extra})


COFFEE = {"field": "description", "operator": "contains", "value": "starbucks"}
OUT = {"field": "direction", "operator": "equals", "value": "out"}


class NormalizeTests(unittest.TestCase):
    def test_card_noise_is_removed(self):
        self.assertEqual(normalize_description("POS DEBIT STARBUCKS #1234 AUSTIN TX 12/03"), "starbucks austin")
        self.assertEqual(normalize_description("ACH NETFLIX.COM"), "netflix.com")
        self.assertEqual(normalize_description("CHECKCARD 1104 HOME DEPOT #0581"), "home depot")
        self.assertEqual(normalize_description("  Spotify   USA XXXX4821 "), "spotify usa")
        self.assertEqual(normalize_description("PURCHASE 2026-03-04 TRADER JOE'S #552"), "trader joe's")

    def test_same_merchant_different_terminals_match(self):
        self.assertEqual(normalize_description("POS DEBIT STARBUCKS #1234 AUSTIN TX 12/03"),
                         normalize_description("Starbucks #0099 Austin TX 01/15/2026"))


class BankLineTests(unittest.TestCase):
    def test_round_trip_keeps_exact_amount(self):
        raw = {"line_id": "b1", "on": "2026-03-04", "description": "ACH NETFLIX.COM", "amount": "-15.49",
               "account_id": "chk"}
        parsed = bank_line_from_dict(raw)
        self.assertEqual(parsed.amount, Fraction(-1549, 100))
        self.assertEqual(parsed.direction, "out")
        self.assertEqual(bank_line_from_dict(json.loads(json.dumps(parsed.as_dict()))), parsed)

    def test_bad_lines_are_refused(self):
        good = {"line_id": "b1", "on": "2026-03-04", "description": "x", "amount": "1.00"}
        for change in ({"amount": -15.49}, {"amount": "abc"}, {"on": "03/04/2026"}, {"color": "red"},
                       {"line_id": ""}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                bank_line_from_dict({**good, **change})
        with self.assertRaises(ValueError):
            BankLine("b2", date(2026, 3, 4), "x", -1.5)


class RuleTests(unittest.TestCase):
    def test_priority_order_and_stop(self):
        rules = [rule("b", 20, [COFFEE], {"category_account_id": "6200-meals"}),
                 rule("a", 10, [COFFEE, OUT], {"category_account_id": "6210-coffee", "vendor": "Starbucks"}),
                 rule("c", 30, [COFFEE], {"memo": "never reached"})]
        result = apply_rules(rules, line("POS DEBIT STARBUCKS #1234 AUSTIN TX 12/03", "-5.75"))
        self.assertEqual(result.matched_rule_ids, ("a",))
        self.assertEqual(result.proposal, {"category_account_id": "6210-coffee", "vendor": "Starbucks"})
        self.assertIn("stops later rules", result.explanation)

    def test_ties_go_by_rule_id(self):
        rules = [rule("z", 5, [COFFEE], {"vendor": "Z"}), rule("m", 5, [COFFEE], {"vendor": "M"})]
        self.assertEqual(apply_rules(rules, line("STARBUCKS", "-3")).proposal["vendor"], "M")

    def test_non_stop_rules_do_not_overwrite_but_labels_add_up(self):
        rules = [rule("r1", 1, [COFFEE], {"category_account_id": "6210", "labels": ["coffee"]}, stop=False),
                 rule("r2", 2, [OUT], {"category_account_id": "6999", "vendor": "Starbucks",
                                       "labels": ["coffee", "card"]}, stop=False),
                 rule("r3", 3, [OUT], {"labels": ["review"]})]
        result = apply_rules(rules, line("STARBUCKS STORE 1234", "-4.10"))
        self.assertEqual(result.matched_rule_ids, ("r1", "r2", "r3"))
        self.assertEqual(result.proposal, {"category_account_id": "6210", "vendor": "Starbucks",
                                           "labels": ["coffee", "card", "review"]})
        self.assertIn("category_account_id kept from an earlier rule", result.explanation)

    def test_disabled_rules_are_skipped(self):
        rules = [rule("a", 1, [COFFEE], {"vendor": "Off"}, enabled=False), rule("b", 2, [COFFEE], {"vendor": "On"})]
        self.assertEqual(apply_rules(rules, line("STARBUCKS", "-1")).proposal, {"vendor": "On"})

    def test_no_match(self):
        result = apply_rules([rule("a", 1, [COFFEE], {"vendor": "S"})], line("ACH NETFLIX.COM", "-15.49"))
        self.assertEqual((result.matched_rule_ids, result.proposal, result.explanation), ((), {}, "No rule matched."))

    def test_text_operators_ignore_case(self):
        netflix = line("ACH NETFLIX.COM", "-15.49", vendor="Netflix", memo="Monthly plan", account_id="CHK-1")
        cases = [("description", "starts_with", "ach net"), ("vendor", "equals", "NETFLIX"),
                 ("memo", "contains", "PLAN"), ("account_id", "equals", "chk-1"),
                 ("description", "regex", r"netflix\.com$")]
        for field_name, operator, value in cases:
            with self.subTest(field=field_name, operator=operator):
                r = rule("x", 1, [{"field": field_name, "operator": operator, "value": value}], {"vendor": "N"})
                self.assertTrue(r.matches(netflix))
        self.assertFalse(rule("x", 1, [{"field": "vendor", "operator": "equals", "value": "net"}],
                              {"vendor": "N"}).matches(netflix))

    def test_amount_conditions_use_exact_size(self):
        depot = line("CHECKCARD 1104 HOME DEPOT #0581", "-120.10")
        cases = [("equals", "120.10", True), ("equals", "120.1", True), ("equals", "120.11", False),
                 ("greater_than", "120.09", True), ("greater_than", "120.10", False),
                 ("less_than", "120.11", True), ("between", ["100", "120.10"], True),
                 ("between", ["120.11", "500"], False)]
        for operator, value, expected in cases:
            with self.subTest(operator=operator, value=value):
                r = rule("x", 1, [{"field": "amount", "operator": operator, "value": value}], {"vendor": "D"})
                self.assertEqual(r.matches(depot), expected)

    def test_direction(self):
        refund = line("HOME DEPOT REFUND", "25.00")
        self.assertFalse(rule("x", 1, [COFFEE | {"value": "depot"}, OUT], {"vendor": "D"}).matches(refund))
        incoming = {"field": "direction", "operator": "equals", "value": "in"}
        self.assertTrue(rule("x", 1, [incoming], {"vendor": "D"}).matches(refund))

    def test_bad_rules_are_refused(self):
        good = {"rule_id": "r", "name": "Coffee", "priority": 1, "conditions": [COFFEE],
                "actions": {"vendor": "S"}}
        bad = [
            {"priority": "1"}, {"priority": True}, {"name": ""}, {"conditions": []}, {"actions": {}},
            {"actions": {"category": "6100"}}, {"actions": {"labels": "coffee"}}, {"actions": {"labels": [""]}},
            {"actions": {"vendor": ""}}, {"enabled": "yes"}, {"surprise": 1},
            {"conditions": [{"field": "payee", "operator": "contains", "value": "x"}]},
            {"conditions": [{"field": "description", "operator": "greater_than", "value": "x"}]},
            {"conditions": [{"field": "description", "operator": "contains", "value": ""}]},
            {"conditions": [{"field": "amount", "operator": "contains", "value": "5"}]},
            {"conditions": [{"field": "amount", "operator": "equals", "value": 5.5}]},
            {"conditions": [{"field": "amount", "operator": "equals", "value": "-5"}]},
            {"conditions": [{"field": "amount", "operator": "between", "value": ["9", "1"]}]},
            {"conditions": [{"field": "amount", "operator": "between", "value": "1"}]},
            {"conditions": [{"field": "direction", "operator": "equals", "value": "sideways"}]},
            {"conditions": [{"field": "description", "operator": "contains"}]},
        ]
        for change in bad:
            with self.subTest(change=change), self.assertRaises(ValueError):
                rule_from_dict({**good, **change})
        with self.assertRaises(ValueError):
            rule_from_dict({k: v for k, v in good.items() if k != "actions"})

    def test_regex_safety(self):
        for pattern in ["[unclosed", "(a+)+$", "(a|a)*$", "(a|ab)+$", "((x|y)z)*", "((a+))+", "(?:\\w*)*x", "(.+){2,}", "(a)\\1", "(?P<x>a)(?P=x)",
                        "a" * 201]:
            with self.subTest(pattern=pattern[:20]), self.assertRaises(ValueError):
                rule("x", 1, [{"field": "description", "operator": "regex", "value": pattern}], {"vendor": "V"})
        safe = rule("x", 1, [{"field": "description", "operator": "regex", "value": r"^(ach )?netflix"}],
                    {"vendor": "V"})
        self.assertTrue(safe.matches(line("ACH NETFLIX.COM", "-1")))
        self.assertFalse(safe.matches(line("x" * 5000 + "netflix", "-1")))

    def test_duplicate_rule_ids_are_refused(self):
        with self.assertRaises(ValueError):
            apply_rules([rule("a", 1, [COFFEE], {"vendor": "S"}), rule("a", 2, [OUT], {"vendor": "T"})],
                        line("STARBUCKS", "-1"))

    def test_rule_round_trip(self):
        original = rule("r", 3, [COFFEE, {"field": "amount", "operator": "between", "value": ["2", "9.50"]}],
                        {"category_account_id": "6210", "labels": ["coffee", "coffee", "team"]}, stop=False)
        stored = json.loads(json.dumps(original.as_dict()))
        self.assertEqual(stored["conditions"][1]["value"], ["2.00", "9.50"])
        self.assertEqual(stored["actions"]["labels"], ["coffee", "team"])
        self.assertEqual(rule_from_dict(stored), original)
        self.assertIsInstance(Rule("q", "Q", 1, (COFFEE,), {"vendor": "S"}).conditions[0].value, str)


if __name__ == "__main__":
    unittest.main()

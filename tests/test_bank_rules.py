"""Bank categorisation rules: direction and account scope, All/Any conditions (description or exact
amount, 1 to 5), priority order, optional auto-post and CSV export/import. Records group bank_rules.
Synthetic data only. Rules only change unmatched lines; posting goes through the common posting path."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import bank_review, bank_rules
from aera.bank_rules import BankRuleError
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.postings import read_postings
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
UNKNOWN = "f" * 32
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    def __init__(self, transactions):
        self.transactions = list(transactions)

    def fetch(self, credential, since):
        return list(self.transactions)


def tx(pid, amount="-10.00", description="Synthetic payee", date="2026-03-02"):
    return FeedTransaction(pid, date, D(amount), description)


def desc_rule(operator, value, category=INCOME, **kwargs):
    return bank_rules.make_rule(conditions=[("description", operator, value)], category_account_id=category,
                                **kwargs)


class RuleMatchTests(unittest.TestCase):
    def test_rule_needs_one_to_five_conditions(self):
        with self.assertRaises(BankRuleError):
            bank_rules.make_rule(conditions=[], category_account_id=INCOME)
        with self.assertRaises(BankRuleError):
            bank_rules.make_rule(conditions=[("description", "contains", "  ")], category_account_id=INCOME)
        six = [("description", "contains", f"t{n}") for n in range(6)]
        with self.assertRaises(BankRuleError):
            bank_rules.make_rule(conditions=six, category_account_id=INCOME)
        five = [("description", "contains", f"t{n}") for n in range(5)]
        self.assertEqual(len(bank_rules.make_rule(conditions=five, category_account_id=INCOME).conditions), 5)

    def test_rule_needs_a_category_and_valid_scope_values(self):
        with self.assertRaises(BankRuleError):
            bank_rules.make_rule(conditions=[("description", "contains", "rent")])
        with self.assertRaises(BankRuleError):
            desc_rule("contains", "rent", direction="sideways")
        with self.assertRaises(BankRuleError):
            desc_rule("contains", "rent", match="some")

    def test_amount_condition_only_allows_is_exactly(self):
        with self.assertRaises(BankRuleError):
            bank_rules.make_rule(conditions=[("amount", "contains", "10")], category_account_id=INCOME)
        rule = bank_rules.make_rule(conditions=[("amount", "is_exactly", "-10")], category_account_id=INCOME)
        self.assertEqual(rule.conditions[0].value, "10.00")
        self.assertTrue(rule.matches("Anything", D("-10.00")))
        self.assertFalse(rule.matches("Anything", D("-10.01")))

    def test_contains_and_does_not_contain_are_case_insensitive(self):
        rule = bank_rules.make_rule(
            conditions=[("description", "contains", "PAYROLL"), ("description", "does_not_contain", "reversal")],
            category_account_id=INCOME)
        self.assertTrue(rule.matches("ACME payroll 03/02", D("-10")))
        self.assertFalse(rule.matches("ACME payroll reversal", D("-10")))
        self.assertFalse(rule.matches("ACME office supplies", D("-10")))

    def test_is_exactly_on_description_needs_the_full_text(self):
        rule = desc_rule("is_exactly", "Synthetic Fee")
        self.assertTrue(rule.matches("synthetic fee", D("-5")))
        self.assertFalse(rule.matches("Synthetic Fee 03/02", D("-5")))

    def test_all_requires_every_condition_and_any_requires_one(self):
        both = [("description", "contains", "acme"), ("description", "contains", "payroll")]
        all_rule = bank_rules.make_rule(conditions=both, category_account_id=INCOME, match="all")
        any_rule = bank_rules.make_rule(conditions=both, category_account_id=INCOME, match="any")
        self.assertTrue(all_rule.matches("ACME payroll", D("-10")))
        self.assertFalse(all_rule.matches("ACME invoice", D("-10")))
        self.assertTrue(any_rule.matches("ACME invoice", D("-10")))
        self.assertFalse(any_rule.matches("Other", D("-10")))

    def test_direction_money_in_or_out(self):
        money_in = desc_rule("contains", "acme", direction="in")
        money_out = desc_rule("contains", "acme", direction="out")
        both = desc_rule("contains", "acme", direction="any")
        self.assertTrue(money_in.matches("ACME", D("25.00")))
        self.assertFalse(money_in.matches("ACME", D("-25.00")))
        self.assertTrue(money_out.matches("ACME", D("-25.00")))
        self.assertFalse(money_out.matches("ACME", D("25.00")))
        self.assertTrue(both.matches("ACME", D("25.00")) and both.matches("ACME", D("-25.00")))

    def test_account_scope_one_account_or_all(self):
        scoped = desc_rule("contains", "acme", scope_account_id=BANK)
        self.assertTrue(scoped.matches("ACME", D("-1"), BANK))
        self.assertFalse(scoped.matches("ACME", D("-1"), "other" * 8))
        self.assertFalse(scoped.matches("ACME", D("-1"), None))
        all_accounts = desc_rule("contains", "acme")
        self.assertTrue(all_accounts.matches("ACME", D("-1"), "other" * 8))
        self.assertTrue(all_accounts.matches("ACME", D("-1"), None))

    def test_priority_order_first_match_wins(self):
        first = desc_rule("contains", "acme", category="first")
        second = desc_rule("contains", "payroll", category="second")
        self.assertEqual(bank_rules.pick_rule((first, second), "ACME payroll", D("-10")).category_account_id,
                         "first")
        self.assertEqual(bank_rules.pick_rule((first, second), "Payroll", D("-10")).category_account_id, "second")
        self.assertIsNone(bank_rules.pick_rule((first, second), "Other", D("-10")))

    def test_early_rule_layout_still_loads(self):
        old = {"rule_id": "r1", "contains": ["rent"], "excludes": ["deposit"], "account_id": INCOME}
        rule = bank_rules.BankRule.from_dict(old)
        self.assertEqual([(c.operator, c.value) for c in rule.conditions],
                         [("contains", "rent"), ("does_not_contain", "deposit")])
        self.assertEqual(rule.category_account_id, INCOME)
        self.assertEqual(rule.direction, "any")
        self.assertFalse(rule.auto_post)


class RuleStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Rules")
        self.store = CompanyStore(self.path)

    def test_no_saved_rules_is_an_empty_tuple(self):
        self.assertEqual(bank_rules.load_rules(self.store), ())
        self.assertNotIn("bank_rules", load_state(self.store))

    def test_save_load_update_remove_in_order(self):
        one = bank_review.save_bank_rule(self.store, desc_rule("contains", "rent"))
        self.assertEqual(len(one), 1)
        second_rule = desc_rule("contains", "payroll", direction="out", match="any", auto_post=True,
                                scope_account_id=BANK)
        bank_review.save_bank_rule(self.store, second_rule)
        saved = bank_review.list_rules(self.store)
        self.assertEqual([r.conditions[0].value for r in saved], ["rent", "payroll"])
        updated = bank_rules.make_rule(conditions=[("amount", "is_exactly", "5")], category_account_id=INCOME,
                                       rule_id=one[0].rule_id)
        bank_review.save_bank_rule(self.store, updated)
        self.assertEqual(bank_review.list_rules(self.store)[0], updated)
        self.assertEqual(len(bank_review.list_rules(self.store)), 2)
        bank_review.remove_bank_rule(self.store, one[0].rule_id)
        self.assertEqual([r.conditions[0].value for r in bank_review.list_rules(self.store)], ["payroll"])
        with self.assertRaises(BankRuleError):
            bank_review.remove_bank_rule(self.store, "missing")

    def test_move_rule_changes_priority_order_and_stops_at_ends(self):
        first = desc_rule("contains", "one")
        second = desc_rule("contains", "two")
        third = desc_rule("contains", "three")
        for rule in (first, second, third):
            bank_review.save_bank_rule(self.store, rule)
        bank_review.move_bank_rule(self.store, third.rule_id, -1)
        self.assertEqual([r.conditions[0].value for r in bank_review.list_rules(self.store)],
                         ["one", "three", "two"])
        bank_review.move_bank_rule(self.store, third.rule_id, -1)
        self.assertEqual([r.conditions[0].value for r in bank_review.list_rules(self.store)],
                         ["three", "one", "two"])
        bank_review.move_bank_rule(self.store, third.rule_id, -1)  # already first
        self.assertEqual([r.conditions[0].value for r in bank_review.list_rules(self.store)],
                         ["three", "one", "two"])
        with self.assertRaises(BankRuleError):
            bank_review.move_bank_rule(self.store, "missing", 1)

    def test_records_round_trip_keeps_rules_identical(self):
        bank_review.save_bank_rule(self.store, desc_rule("contains", "rent", scope_account_id=BANK, auto_post=True))
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["bank_rules"], state["bank_rules"])
        self.assertEqual(encode_records(decode_records(text)), text)

    def test_damaged_saved_rule_is_refused(self):
        with self.assertRaises(BankRuleError):
            bank_rules.BankRule.from_dict({"rule_id": "r1", "direction": "any", "scope_account_id": None,
                                           "match": "all", "conditions": [], "category_account_id": INCOME,
                                           "auto_post": False})
        with self.assertRaises(BankRuleError):
            bank_rules.BankRule.from_dict({"rule_id": "r1", "direction": "any", "scope_account_id": None,
                                           "match": "all", "category_account_id": INCOME,
                                           "conditions": [{"field": "description", "operator": "contains",
                                                           "value": "x"}], "auto_post": False, "extra": 1})

    def test_csv_export_then_import_adds_rules_without_ids(self):
        original = bank_rules.make_rule(
            conditions=[("description", "contains", "acme"), ("description", "does_not_contain", "void"),
                        ("amount", "is_exactly", "12.5")],
            category_account_id=INCOME, direction="out", scope_account_id=BANK, match="any", auto_post=True)
        bank_review.save_bank_rule(self.store, original)
        text = bank_review.export_bank_rules_csv(self.store)
        self.assertTrue(text.startswith("direction,scope,match,auto_post,category,cond1_field"))
        parsed = bank_rules.rules_from_csv(text)
        self.assertEqual(len(parsed), 1)
        self.assertNotEqual(parsed[0].rule_id, original.rule_id)
        self.assertEqual(parsed[0].conditions, original.conditions)
        self.assertEqual((parsed[0].direction, parsed[0].scope_account_id, parsed[0].match, parsed[0].auto_post,
                          parsed[0].category_account_id),
                         ("out", BANK, "any", True, INCOME))
        self.assertEqual(bank_review.import_bank_rules_csv(self.store, text), 1)
        self.assertEqual(len(bank_review.list_rules(self.store)), 2)

    def test_bad_csv_row_refuses_whole_import(self):
        good = bank_review.export_bank_rules_csv(self.store)  # header only
        self.assertIn("direction,scope", good)
        bad = ("direction,scope,match,auto_post,category,cond1_field,cond1_operator,cond1_value,"
               "cond2_field,cond2_operator,cond2_value,cond3_field,cond3_operator,cond3_value,"
               "cond4_field,cond4_operator,cond4_value,cond5_field,cond5_operator,cond5_value\n"
               "any,,all,false," + INCOME + ",description,contains,rent,,,,,,,,,,,,,\n"
               "any,,all,false," + INCOME + ",amount,contains,10,,,,,,,,,,,,,\n")
        with self.assertRaises(BankRuleError):
            bank_review.import_bank_rules_csv(self.store, bad)
        self.assertEqual(bank_review.list_rules(self.store), ())


class ApplyRulesTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Apply")
        self.store = CompanyStore(self.path)
        self.service = CompanyService(DemoEngine())
        bank_review.sync_into_company(
            self.store, adapter=FakeAdapter([
                tx("p1", "-10.00", "ACME payroll 03/02"),
                tx("p2", "-20.00", "ACME payroll reversal 03/02"),
                tx("p3", "-30.00", "Synthetic office supplies"),
                tx("p4", "250.00", "ACME payroll refund"),
            ]), credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)

    def _statuses(self):
        book = bank_review.read_book(self.store)
        return [(l.provider_id, l.status, l.category_account_id) for l in book.lines]

    def test_no_rules_changes_nothing(self):
        before = load_state(self.store)["bank_lines"].digest()
        result = bank_review.apply_rules(self.store, {INCOME})
        self.assertEqual(result, {"rules": 0, "categorised": 0, "auto_posted": 0, "unposted": 0,
                                  "unmatched": 4, "errors": ()})
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)

    def test_rule_with_two_conditions_in_all_categorises_one_line(self):
        bank_review.save_bank_rule(self.store, bank_rules.make_rule(
            conditions=[("description", "contains", "acme"), ("description", "does_not_contain", "reversal")],
            category_account_id=INCOME, direction="out"))
        result = bank_review.apply_rules(self.store, {INCOME}, service=self.service)
        self.assertEqual((result["categorised"], result["auto_posted"], result["unmatched"]), (1, 0, 3))
        self.assertEqual(self._statuses(), [("p1", "categorised", INCOME), ("p2", "unmatched", None),
                                            ("p3", "unmatched", None), ("p4", "unmatched", None)])

    def test_any_condition_and_amount_match(self):
        bank_review.save_bank_rule(self.store, bank_rules.make_rule(
            conditions=[("amount", "is_exactly", "30"), ("description", "contains", "refund")],
            category_account_id=INCOME, match="any"))
        result = bank_review.apply_rules(self.store, {INCOME})
        self.assertEqual(result["categorised"], 2)
        self.assertEqual(self._statuses()[2], ("p3", "categorised", INCOME))
        self.assertEqual(self._statuses()[3], ("p4", "categorised", INCOME))

    def test_priority_rule_order_decides_the_category(self):
        first = desc_rule("contains", "acme", category=BANK)
        second = desc_rule("contains", "payroll", category=INCOME)
        bank_review.save_bank_rule(self.store, first)
        bank_review.save_bank_rule(self.store, second)
        bank_review.apply_rules(self.store, {BANK, INCOME})
        self.assertEqual(self._statuses()[0], ("p1", "categorised", BANK))
        bank_review.move_bank_rule(self.store, second.rule_id, -1)
        # p1 is already categorised, so it keeps its category; a new matching line follows the new order.
        bank_review.sync_into_company(self.store, adapter=FakeAdapter([tx("p5", "-10.00", "ACME payroll 2")]),
                                      credential=CRED, consent=CONSENT, since="2026-01-01")
        bank_review.apply_rules(self.store, {BANK, INCOME})
        self.assertEqual(self._statuses()[-1], ("p5", "categorised", INCOME))

    def test_scope_account_that_is_not_the_feed_account_never_matches(self):
        bank_review.save_bank_rule(self.store, desc_rule("contains", "acme", scope_account_id=UNKNOWN))
        result = bank_review.apply_rules(self.store, {INCOME})
        self.assertEqual(result["categorised"], 0)

    def test_already_categorised_line_keeps_its_own_category(self):
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.categorise(self.store, "p3", BANK, {BANK, INCOME})
        bank_review.save_bank_rule(self.store, desc_rule("does_not_contain", "acme", scope_account_id=None))
        result = bank_review.apply_rules(self.store, {BANK, INCOME})
        self.assertEqual(result["categorised"], 0)
        self.assertEqual(self._statuses(), [("p1", "categorised", INCOME), ("p2", "unmatched", None),
                                            ("p3", "categorised", BANK), ("p4", "unmatched", None)])

    def test_matching_rule_with_unknown_account_refuses_whole_run(self):
        bank_review.save_bank_rule(self.store, desc_rule("contains", "payroll", category=UNKNOWN))
        bank_review.save_bank_rule(self.store, desc_rule("contains", "office", category=INCOME))
        before = load_state(self.store)["bank_lines"].digest()
        with self.assertRaises(BankReviewError):
            bank_review.apply_rules(self.store, {INCOME})
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)

    def test_auto_post_rule_posts_through_the_posting_path(self):
        bank_review.save_bank_rule(self.store, desc_rule("contains", "office", auto_post=True))
        before = len(read_postings(self.store))
        result = bank_review.apply_rules(self.store, {INCOME}, service=self.service)
        self.assertEqual((result["categorised"], result["auto_posted"], result["unposted"]), (1, 1, 0))
        self.assertEqual(self._statuses()[2], ("p3", "posted", INCOME))
        postings = read_postings(self.store)
        self.assertEqual(len(postings), before + 1)
        self.assertEqual(postings[-1]["splits"], [[BANK, "-30.00"], [INCOME, "30.00"]])
        self.assertIn("Synthetic office supplies", postings[-1]["description"])
        self.assertEqual(self._statuses()[0], ("p1", "unmatched", None))

    def test_auto_post_rule_without_engine_categorises_and_reports(self):
        bank_review.save_bank_rule(self.store, desc_rule("contains", "office", auto_post=True))
        result = bank_review.apply_rules(self.store, {INCOME}, service=None)
        self.assertEqual((result["categorised"], result["auto_posted"], result["unposted"]), (1, 0, 1))
        self.assertEqual(self._statuses()[2], ("p3", "categorised", INCOME))
        self.assertIn("native GnuCash engine", result["errors"][0])

    def test_apply_without_a_feed_is_refused(self):
        other = Path(self.folder.name) / "other.aera"
        CompanyService(DemoEngine()).create(other, name="No Feed")
        with self.assertRaises(BankReviewError):
            bank_review.apply_rules(CompanyStore(other), {INCOME})


if __name__ == "__main__":
    unittest.main()

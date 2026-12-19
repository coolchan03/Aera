import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import bank_review
from aera.feeds import Consent, Credential, FeedTransaction
from aera.storage import CompanyStore
from aera.ui.banking import BankingPage, RuleDialog, RulesDialog
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
UNKNOWN = "f" * 32
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    def __init__(self, transactions):
        self.transactions = transactions

    def fetch(self, credential, since):
        return list(self.transactions)


def cond(operator, value, field="description"):
    return (field, operator, value)


class BankRulesPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _demo_with_feed(self, transactions):
        self.win.load_demo_company()
        bank_review.sync_into_company(CompanyStore(self.win.workspace.path),
                                      adapter=FakeAdapter(transactions), credential=CRED, consent=CONSENT,
                                      since="2026-01-01", bank_account_id=BANK)
        self.win.open_page("banking")
        return self.win.tabs.currentWidget()

    def test_buttons_exist(self):
        self.win.load_demo_company()
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, BankingPage)
        self.assertIn("Rules...", page.buttons)
        self.assertIn("Apply rules", page.buttons)

    def test_saved_rule_categorises_unmatched_line_and_does_not_post(self):
        page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-10.00"), "ACME payroll"),
                                     FeedTransaction("p2", "2026-03-02", D("-5.00"), "Synthetic office")])
        rule = page.do_save_rule([cond("contains", "acme"), cond("does_not_contain", "reversal")], INCOME,
                                 direction="out", match="all")
        self.assertIsNotNone(rule)
        self.assertEqual(page.table.item(0, 3).text(), "unmatched")
        result = page.do_apply_rules()
        self.assertEqual((result["categorised"], result["auto_posted"], result["unmatched"]), (1, 0, 1))
        self.assertEqual(page.table.item(0, 3).text(), "categorised")
        self.assertEqual(page.table.item(0, 4).text(), "DEMO income (synthetic)")
        self.assertEqual(page.table.item(1, 3).text(), "unmatched")
        self.assertNotIn("posted automatically", page.notice.text())

    def test_auto_post_rule_posts_matching_line_on_demo_engine(self):
        page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-10.00"), "ACME payroll")])
        self.assertIsNotNone(page.do_save_rule([cond("contains", "payroll")], INCOME, auto_post=True))
        result = page.do_apply_rules()
        self.assertEqual((result["categorised"], result["auto_posted"]), (1, 1))
        self.assertEqual(page.table.item(0, 3).text(), "posted")
        self.assertIn("1 posted automatically", page.notice.text())

    def test_sync_applies_saved_rules_automatically(self):
        self.win.load_demo_company()
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsNotNone(page.do_save_rule([cond("contains", "payroll")], INCOME))
        page.sync_adapter = FakeAdapter([FeedTransaction("auto-sync-1", "2026-03-02", D("-10.00"),
                                                         "ACME payroll")])
        self.assertTrue(page.do_sync("https://synthetic.example", BANK, "2026-01-01"))
        self.assertEqual(page.table.item(0, 3).text(), "categorised")
        self.assertIn("Rules categorised 1 line(s)", page.notice.text())

    def test_file_import_applies_saved_rules_automatically(self):
        self.win.load_demo_company()
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsNotNone(page.do_save_rule([cond("contains", "cafe")], INCOME))
        data = (Path(__file__).resolve().parents[1] / "fixtures" / "bank_import" / "sample.ofx").read_bytes()
        page.do_import_file(data, "ofx", BANK, None)
        self.assertEqual(page.table.rowCount(), 2)
        self.assertEqual(page.table.item(0, 3).text(), "categorised")
        self.assertEqual(page.table.item(1, 3).text(), "unmatched")
        self.assertIn("Rules categorised 1 line(s)", page.notice.text())

    def test_save_rule_refusals_show_reason_and_save_nothing(self):
        self.win.load_demo_company()
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsNone(page.do_save_rule([], INCOME))
        self.assertIn("at least one condition", page.notice.text())
        self.assertIsNone(page.do_save_rule([cond("contains", "rent")], UNKNOWN))
        self.assertIn("chart of accounts", page.notice.text())
        self.assertIsNone(page.do_save_rule([cond("contains", "rent")], INCOME, scope_account_id=UNKNOWN))
        self.assertIn("account scope", page.notice.text())
        self.assertIsNone(page.do_save_rule([cond("contains", "x")] * 6, INCOME))
        self.assertIn("at most 5 conditions", page.notice.text())
        self.assertIsNone(page.do_save_rule([cond("contains", "1", field="amount")], INCOME))
        self.assertIn("Is exactly", page.notice.text())
        self.assertEqual(page.list_rules(), ())
        self.assertFalse(page.do_remove_rule("missing"))

    def test_remove_rule_keeps_categorised_lines(self):
        page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-10.00"), "ACME payroll")])
        rule = page.do_save_rule([cond("contains", "payroll")], INCOME)
        page.do_apply_rules()
        self.assertTrue(page.do_remove_rule(rule.rule_id))
        self.assertEqual(page.list_rules(), ())
        self.assertEqual(page.table.item(0, 3).text(), "categorised")

    def test_move_rule_changes_order(self):
        page = self._demo_with_feed([])
        first = page.do_save_rule([cond("contains", "one")], INCOME)
        second = page.do_save_rule([cond("contains", "two")], INCOME)
        moved = page.do_move_rule(second.rule_id, -1)
        self.assertEqual([r.rule_id for r in moved], [second.rule_id, first.rule_id])
        self.assertIsNone(page.do_move_rule("missing", 1))

    def test_export_and_import_rules_csv(self):
        page = self._demo_with_feed([])
        page.do_save_rule([cond("contains", "acme"), cond("is_exactly", "12.5", field="amount")], INCOME,
                          direction="out", match="any", auto_post=True)
        path = Path(self.folder.name) / "rules.csv"
        self.assertEqual(page.do_export_rules(path), path)
        self.assertIn("Rules exported to rules.csv (1 rule(s))", page.notice.text())
        text = path.read_text(encoding="utf-8")
        rules = page.list_rules()
        other = page._store()
        bank_review.remove_bank_rule(other, rules[0].rule_id)
        self.assertEqual(page.do_import_rules(text), 1)
        imported = page.list_rules()[0]
        self.assertEqual((imported.direction, imported.match, imported.auto_post), ("out", "any", True))
        self.assertEqual(len(imported.conditions), 2)
        self.assertIsNone(page.do_import_rules("not,a,valid,header\n1,2,3,4\n"))
        self.assertIn("Rules file row", page.notice.text())
        self.assertEqual(len(page.list_rules()), 1)

    def test_rule_dialog_reads_rows_and_scope(self):
        accounts = [(BANK, "DEMO bank (synthetic)", "BANK"), (INCOME, "DEMO income (synthetic)", "INCOME")]
        dialog = RuleDialog(accounts, None)
        dialog.conditions.cellWidget(0, 2).setText("acme")
        dialog.add_condition("description", "does_not_contain", "void")
        dialog.add_condition("amount", "is_exactly", "12.5")
        dialog.direction.setCurrentIndex(dialog.direction.findData("out"))
        dialog.scope.setCurrentIndex(dialog.scope.findData(BANK))
        dialog.match.setCurrentIndex(dialog.match.findData("any"))
        dialog.category.setCurrentIndex(dialog.category.findData(INCOME))
        dialog.auto_post.setChecked(True)
        self.assertEqual(dialog.values(), {
            "conditions": [("description", "contains", "acme"), ("description", "does_not_contain", "void"),
                           ("amount", "is_exactly", "12.5")],
            "category_account_id": INCOME, "direction": "out", "scope_account_id": BANK, "match": "any",
            "auto_post": True})

    def test_rules_dialog_lists_moves_and_removes_saved_rule(self):
        self.win.load_demo_company()
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        first = page.do_save_rule([cond("contains", "payroll")], INCOME, auto_post=True)
        page.do_save_rule([cond("contains", "office")], INCOME)
        dialog = RulesDialog(page)
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual(dialog.table.item(0, 0).text(), "All: Description Contains 'payroll'")
        self.assertEqual(dialog.table.item(0, 4).text(), "yes")
        self.assertEqual(dialog.table.item(0, 3).text(), "All bank accounts")
        dialog.table.selectRow(1)
        dialog._move(-1)
        self.assertEqual(page.list_rules()[0].conditions[0].value, "office")
        self.assertEqual(dialog.table.item(0, 0).text(), "All: Description Contains 'office'")
        dialog.table.selectRow(0)
        dialog._on_remove()
        self.assertEqual([r.rule_id for r in page.list_rules()], [first.rule_id])
        self.assertIn("Rule removed", dialog.notice.text())


if __name__ == "__main__":
    unittest.main()

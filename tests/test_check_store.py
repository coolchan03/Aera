"""Saved check books: persistence, numbering, print states, payment links, access log and restore."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import check_store, party_book
from aera.backup import backup_company, restore_backup
from aera.check_access import CheckAccessError
from aera.check_flow import CheckDraft, CheckFlowError
from aera.check_store import CheckStoreError
from aera.checks import CheckLayout, LayoutField, PositivePaySpec
from aera.company_records import load_state
from aera.records_store import encode_records
from aera.storage import CompanyStore


def layout():
    return CheckLayout(D("215.90"), D("88.90"), (
        LayoutField("date", D("170"), D("5"), D("35"), D("6")),
        LayoutField("payee", D("20"), D("25"), D("120"), D("8")),
        LayoutField("amount", D("170"), D("25"), D("35"), D("8")),
        LayoutField("memo", D("20"), D("70"), D("80"), D("6")),
    ))


def draft(payment_id="", amount=D("125.50")):
    lines = (("6000 Supplies", "paper", D("100.00")), ("6010 Freight", "shipping", D("25.50")))
    return CheckDraft("DR-1", "Synthetic Vendor", amount, "2026-12-17", "Invoice 77", lines,
                      payment_id=payment_id)


class CheckStoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic bytes")
        vendor = party_book.save_party(self.store, {"name": "Synthetic Vendor", "kind": "vendor"})
        bill = party_book.create_document(self.store, "AP", vendor["id"], "50.00", "2026-12-01")
        self.payment_id = party_book.record_payment(self.store, bill, "10.00", "2026-12-02")
        check_store.create_book(self.store, "operating", "Checking", 3001, layout(), label="Operating")

    def test_create_get_list_and_reopen(self):
        rows = check_store.list_books(self.store)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["book_id"], rows[0]["label"], rows[0]["next_number"]),
                         ("operating", "Operating", 3001))
        reopened = CompanyStore(self.path)
        book = check_store.get_book(reopened, "operating")
        self.assertEqual(book.register.account, "Checking")
        self.assertEqual(book.register.checks, ())
        self.assertIsNone(check_store.get_positive_pay_spec(reopened, "operating"))

    def test_duplicate_id_bad_id_and_bad_spec_are_refused(self):
        before = self.store.load_records()
        with self.assertRaises(CheckStoreError):
            check_store.create_book(self.store, "operating", "Savings", 1, layout())
        for bad_id in ("", "a:b", "x" * 129, 5, None):
            with self.assertRaises(CheckStoreError):
                check_store.create_book(self.store, bad_id, "Savings", 1, layout())
        with self.assertRaises(CheckStoreError):
            check_store.create_book(self.store, "other", "Checking", 1, layout(),
                                    positive_pay_spec={"columns": ["amount"]})
        self.assertEqual(self.store.load_records(), before)

    def test_print_persists_check_voucher_number_and_payment_link(self):
        result = check_store.print_check(self.store, "operating", draft(payment_id=self.payment_id))
        self.assertEqual(result["check"].number, 3001)
        self.assertEqual(result["check"].payment_id, self.payment_id)
        self.assertEqual(result["voucher"].number, 3001)
        reopened = CompanyStore(self.path)
        book = check_store.get_book(reopened, "operating")
        self.assertEqual(book.register.next_number, 3002)
        self.assertEqual(book.register.get(3001).amount, D("125.50"))
        self.assertEqual(book.register.get(3001).payment_id, self.payment_id)
        self.assertEqual(check_store.list_books(reopened)[0]["check_count"], 1)
        before = self.store.load_records()
        with self.assertRaises(CheckStoreError):
            check_store.print_check(self.store, "operating", draft(payment_id="PAY-MISSING"))
        self.assertEqual(self.store.load_records(), before)

    def test_void_and_reprint_are_role_gated_and_access_log_is_saved(self):
        check_store.print_check(self.store, "operating", draft())
        with self.assertRaises(CheckAccessError):
            check_store.void_check(self.store, "operating", 3001, "clerk", "misprinted", "c.user")
        reopened = CompanyStore(self.path)
        book = check_store.get_book(reopened, "operating")
        self.assertEqual(book.register.get(3001).status, "issued")
        log = check_store.access_log(reopened, "operating")
        self.assertEqual([(e.outcome, e.role, e.action, e.check_number) for e in log],
                         [("denied", "clerk", "void", 3001)])
        with self.assertRaises(CheckAccessError):
            check_store.reprint_check(self.store, "operating", 3001, "clerk", "jam", "c.user")
        reprinted = check_store.reprint_check(self.store, "operating", 3001, "administrator",
                                               "printer jam", "admin.user")
        self.assertEqual(reprinted.register.get(3001).print_count, 2)
        voided = check_store.void_check(self.store, "operating", 3001, "accountant",
                                        "misprinted", "a.user")
        self.assertEqual(voided.register.get(3001).status, "void")
        log = check_store.access_log(self.store, "operating")
        self.assertEqual([e.outcome for e in log], ["denied", "denied", "allowed", "allowed"])
        self.assertEqual(log[-1].reason, "misprinted")
        reopened = CompanyStore(self.path)
        self.assertEqual(check_store.get_book(reopened, "operating").register.get(3001).status, "void")

    def test_print_states_and_payment_link_survive_reopen(self):
        check_store.print_check(self.store, "operating", draft())
        waiting = check_store.mark_waiting_to_print(self.store, "operating", 3001)
        self.assertEqual(waiting.register.get(3001).print_state, "waiting_to_print")
        self.assertEqual(CompanyStore(self.path) and check_store.get_book(
            CompanyStore(self.path), "operating").register.get(3001).print_state, "waiting_to_print")
        linked = check_store.link_payment(self.store, "operating", 3001, self.payment_id)
        self.assertEqual(linked.register.get(3001).payment_id, self.payment_id)
        with self.assertRaises(CheckStoreError):
            check_store.link_payment(self.store, "operating", 3001, "PAY-MISSING")
        printed = check_store.mark_printed(self.store, "operating", 3001)
        self.assertEqual(printed.register.get(3001).print_state, "printed")
        check_store.print_check(self.store, "operating", draft())
        with self.assertRaises(CheckFlowError):
            check_store.link_payment(self.store, "operating", 3002, self.payment_id)
        check_store.void_check(self.store, "operating", 3002, "accountant", "misprinted", "a.user")
        with self.assertRaises(CheckFlowError):
            check_store.link_payment(self.store, "operating", 3002, self.payment_id)
        with self.assertRaises(CheckFlowError):
            check_store.mark_printed(self.store, "operating", 3002)

    def test_positive_pay_uses_saved_spec_and_refuses_without_one(self):
        check_store.print_check(self.store, "operating", draft())
        with self.assertRaises(CheckStoreError):
            check_store.positive_pay_for_book(self.store, "operating")
        spec = PositivePaySpec(columns=("check_number", "amount"), delimiter="|", header=True,
                               amount_places=2, include_void=False)
        check_store.set_positive_pay_spec(self.store, "operating", spec)
        reopened = CompanyStore(self.path)
        self.assertEqual(check_store.get_positive_pay_spec(reopened, "operating"), spec)
        self.assertEqual(check_store.positive_pay_for_book(reopened, "operating").splitlines(),
                         ["check_number|amount", "3001|125.50"])
        other = PositivePaySpec(columns=("amount",), delimiter=",", header=False,
                                amount_places=0, include_void=False)
        self.assertEqual(check_store.positive_pay_for_book(reopened, "operating", other).strip(), "126")

    def test_book_round_trip_through_records_and_backup_restore(self):
        check_store.print_check(self.store, "operating", draft())
        check_store.mark_waiting_to_print(self.store, "operating", 3001)
        check_store.link_payment(self.store, "operating", 3001, self.payment_id)
        spec = PositivePaySpec(columns=("check_number", "status"), delimiter=",", header=True,
                               amount_places=2, include_void=True)
        check_store.set_positive_pay_spec(self.store, "operating", spec)
        backup = backup_company(self.path, Path(self.folder.name) / "backups")
        restored_path = Path(self.folder.name) / "restored" / "Restored.aera"
        restored_path.parent.mkdir()
        restore_backup(Path(backup["folder"]), restored_path)
        restored = CompanyStore(restored_path)
        book = check_store.get_book(restored, "operating")
        self.assertEqual(book.register.get(3001).payment_id, self.payment_id)
        self.assertEqual(book.register.get(3001).print_state, "waiting_to_print")
        self.assertEqual(check_store.get_positive_pay_spec(restored, "operating"), spec)
        self.assertEqual(check_store.positive_pay_for_book(restored, "operating"),
                         "check_number,status\n3001,issued\n")

    def test_two_books_are_independent(self):
        check_store.create_book(self.store, "savings", "Savings", 5000, layout(), label="Savings")
        check_store.print_check(self.store, "operating", draft())
        self.assertEqual(check_store.get_book(self.store, "savings").register.checks, ())
        self.assertEqual(check_store.get_book(self.store, "operating").register.next_number, 3002)
        self.assertEqual([row["book_id"] for row in check_store.list_books(self.store)],
                         ["operating", "savings"])

    def test_damaged_saved_data_is_refused_without_crashing(self):
        check_store.print_check(self.store, "operating", draft())
        state = load_state(self.store)
        state["check_books"]["books"]["operating"]["book"]["register"]["checks"][0]["amount"] = "bad"
        self.store.save_records(encode_records(state))
        with self.assertRaises(CheckStoreError):
            check_store.list_books(self.store)
        state = load_state(self.store)
        state["check_books"] = {"books": []}
        self.store.save_records(encode_records(state))
        with self.assertRaises(CheckStoreError):
            check_store.get_book(self.store, "operating")
        with self.assertRaises(CheckStoreError):
            check_store.get_book(self.store, "missing")


if __name__ == "__main__":
    unittest.main()

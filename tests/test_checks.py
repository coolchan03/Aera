import unittest
import tempfile
from pathlib import Path

from aera.checks import CheckBook, CheckError, SQLiteCheckStore


class CheckTests(unittest.TestCase):
    def test_check_registers_number_and_positive_pay_record(self):
        book = CheckBook()
        check = book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        self.assertEqual(check["number"], "1001")
        self.assertEqual(check["status"], "issued")
        self.assertEqual(book.status_history("1001")[0]["source_id"], "invoice-1")
        self.assertEqual(book.positive_pay()[0]["amount"], "125.00")
        self.assertEqual(book.checks()[0]["number"], "1001")

    def test_duplicate_number_and_reprint_require_explicit_history(self):
        book = CheckBook()
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        with self.assertRaises(CheckError):
            book.issue("1001", "vendor-2", "25.00", "invoice-2", "actor-1")
        reprint = book.reprint(" 1001 ", "actor-2", "printer jam")
        self.assertEqual(reprint["number"], "1001")
        self.assertEqual(reprint["reason"], "printer jam")
        self.assertEqual(len(book.history("1001")), 1)

    def test_invalid_amount_and_status_changes_fail_closed(self):
        book = CheckBook()
        with self.assertRaises(CheckError):
            book.issue("1001", "vendor-1", "-1.00", "invoice-1", "actor-1")
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        book.mark(" 1001 ", " void ", "actor-2", "duplicate")
        self.assertEqual([item["status"] for item in book.status_history("1001")],
                         ["issued", "void"])
        with self.assertRaises(CheckError):
            book.mark("1001", "cleared", "actor-2", "late")

    def test_positive_pay_excludes_void_checks(self):
        book = CheckBook()
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        book.issue("1002", "vendor-2", "25.00", "invoice-2", "actor-1")
        book.mark("1002", "void", "actor-2", "duplicate")
        self.assertEqual([item["number"] for item in book.positive_pay()], ["1001"])

    def test_check_source_ids_are_unique_and_identifiers_are_validated(self):
        book = CheckBook()
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        with self.assertRaises(CheckError):
            book.issue("1002", "vendor-2", "25.00", "invoice-1", "actor-1")
        with self.assertRaises(CheckError):
            book.reprint(" ", "actor-2", "printer jam")

    def test_status_and_reprint_sources_are_retained_and_unique(self):
        book = CheckBook()
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        book.mark("1001", "void", "actor-2", "duplicate", source_id="void-evidence")
        self.assertEqual(book.status_history("1001")[-1]["source_id"], "void-evidence")
        with self.assertRaises(CheckError):
            book.reprint("1001", "actor-3", "printer jam", source_id="void-evidence")

        book2 = CheckBook()
        book2.issue("1002", "vendor-2", "25.00", "invoice-2", "actor-1")
        reprint = book2.reprint("1002", "actor-2", "printer jam", source_id="reprint-evidence")
        self.assertEqual(reprint["source_id"], "reprint-evidence")

    def test_issue_batch_is_atomic(self):
        book = CheckBook()
        with self.assertRaises(CheckError):
            book.issue_batch((
                {"number": "1001", "payee_id": "vendor-1", "amount": "10.00",
                 "source_id": "invoice-1", "actor_id": "actor-1"},
                {"number": "1001", "payee_id": "vendor-2", "amount": "20.00",
                 "source_id": "invoice-2", "actor_id": "actor-1"},
            ))
        self.assertEqual(book.checks(), ())

    def test_issue_batch_returns_recorded_checks(self):
        book = CheckBook()
        checks = book.issue_batch((
            {"number": "1001", "payee_id": "vendor-1", "amount": "10.00",
             "source_id": "invoice-1", "actor_id": "actor-1"},))
        self.assertEqual(checks[0]["number"], "1001")

    def test_durable_register_reopens_check_number_history_and_positive_pay(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteCheckStore(Path(folder) / "checks.sqlite")
            book = CheckBook.open(store, "company-1", create=True)
            book.issue("1001", "vendor-1", "125.00", "bill-1", "issuer")
            book.reprint("1001", "operator", "printer jam", source_id="reprint-1")
            book.mark("1001", "cleared", "operator", "confirmed on statement",
                      source_id="clear-1")
            reopened = CheckBook.open(store, "company-1")
            self.assertTrue(reopened.is_durable)
            self.assertEqual(reopened.positive_pay()[0]["number"], "1001")
            self.assertEqual(reopened.history("1001")[0]["source_id"], "reprint-1")
            self.assertEqual(reopened.status_history("1001")[-1]["source_id"], "clear-1")
            self.assertEqual(reopened.positive_pay_csv(),
                             "check_number,payee_id,amount,status,source_id\n"
                             "1001,vendor-1,125.00,cleared,bill-1\n")

    def test_stale_register_writer_is_rejected_without_losing_new_check(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteCheckStore(Path(folder) / "checks.sqlite")
            first = CheckBook.open(store, create=True)
            stale = CheckBook.open(store)
            first.issue("1001", "vendor-1", "125.00", "bill-1", "issuer")
            with self.assertRaisesRegex(CheckError, "changed; reload"):
                stale.issue("1002", "vendor-2", "50.00", "bill-2", "issuer")
            self.assertEqual([item["number"] for item in CheckBook.open(store).checks()], ["1001"])

    def test_bank_csv_reconciles_exact_checks_and_retains_discrepancies(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteCheckStore(Path(folder) / "checks.sqlite")
            book = CheckBook.open(store, "company-1", create=True)
            book.issue("1001", "vendor-1", "125.00", "bill-1", "issuer")
            book.issue("1002", "vendor-2", "50.00", "bill-2", "issuer")
            book.mark("1002", "void", "controller", "duplicate check", source_id="void-2")
            paid = ("check_number,payee_id,amount,status,bank_reference\n"
                    "1001,vendor-1,125.00,paid,BANK-778\n")
            result = book.reconcile_bank_file(
                paid, reconciliation_id="recon-1", statement_source_id="statement-1",
                actor_id="reconciler")
            self.assertEqual(result["status"], "reconciled")
            self.assertEqual(result["matched_checks"], [{
                "check_number": "1001", "status": "paid", "amount": "125.00",
                "bank_reference": "BANK-778"}])
            self.assertEqual(len(result["statement_sha256"]), 64)
            reopened = CheckBook.open(store, "company-1")
            self.assertEqual(reopened.bank_reconciliations[0]["statement_sha256"],
                             result["statement_sha256"])
            replay = reopened.reconcile_bank_file(
                paid, reconciliation_id="recon-1", statement_source_id="statement-1",
                actor_id="reconciler")
            self.assertEqual(replay["statement_sha256"], result["statement_sha256"])
            with self.assertRaisesRegex(CheckError, "different bank evidence"):
                reopened.reconcile_bank_file(
                    paid.replace("BANK-778", "BANK-779"), reconciliation_id="recon-1",
                    statement_source_id="statement-1", actor_id="reconciler")
            discrepancy = reopened.reconcile_bank_file(
                "check_number,payee_id,amount,status,bank_reference\n"
                "1001,vendor-1,124.00,paid,BANK-779\n"
                "1002,vendor-2,50.00,paid,BANK-780\n"
                "9999,vendor-9,9.00,paid,BANK-781\n"
                "1001,vendor-1,125.00,paid,BANK-782\n",
                reconciliation_id="recon-2", statement_source_id="statement-2",
                actor_id="reconciler")
            self.assertEqual(discrepancy["status"], "discrepancy")
            self.assertEqual(discrepancy["discrepancies"], [
                {"check_number": "1001", "reason": "check is already cleared"},
                {"check_number": "1002", "reason": "void check was presented"},
                {"check_number": "9999", "reason": "unknown check number"},
                {"check_number": "1001", "reason": "duplicate or empty bank check number"},
            ])
            returned = CheckBook.open(store, "company-1").reconcile_bank_file(
                "check_number,payee_id,amount,status,bank_reference\n"
                "1001,vendor-1,125.00,returned,BANK-RETURN-1\n",
                reconciliation_id="recon-3", statement_source_id="statement-3",
                actor_id="reconciler")
            self.assertEqual(returned["status"], "reconciled")
            durable_return = CheckBook.open(store, "company-1")
            self.assertEqual(durable_return.checks()[0]["status"], "cleared")
            self.assertEqual(durable_return.bank_reconciliations[-1]["matched_checks"][0]["status"],
                             "returned")


if __name__ == "__main__":
    unittest.main()

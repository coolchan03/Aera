"""Native payroll journal posting: an approved synthetic pay run is posted into a real GnuCash book
through CompanyService.post. Gated by AERA_RUN_NATIVE like tests/test_native.py."""
from datetime import date
from decimal import Decimal
import os
from pathlib import Path
import tempfile
import unittest

from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.payroll_posting import POSTED, post_pay_run
from aera.payroll_v1 import approve_run, run_payroll
from aera.storage import CompanyStore
from test_payroll_v1 import emp, no_tax_confirmed


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativePayrollPostingTests(unittest.TestCase):
    def test_approved_pay_run_posts_a_balanced_journal_to_the_native_book(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-payroll-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            path = Path(folder) / "Native payroll.aera"
            service.create(path, name="Native payroll synthetic company")
            initial = CompanyStore(path).read()
            company = initial.metadata["company_id"]
            native = engine.inspect(initial.native_payload, initial.metadata)
            cash = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            expenses = [a for a in native.book.accounts if a.account_type == "EXPENSE" and not a.placeholder]
            liability = next(a for a in native.book.accounts if a.account_type == "LIABILITY" and not a.placeholder)
            self.assertGreaterEqual(len(expenses), 2)
            accounts = {"wages": expenses[0].account_id, "employer_tax": expenses[1].account_id,
                        "benefit": expenses[1].account_id, "withholding": liability.account_id,
                        "fica": liability.account_id, "futa": liability.account_id,
                        "deductions": liability.account_id, "benefit_payable": liability.account_id,
                        "net_pay": cash.account_id}

            run = approve_run(run_payroll("RUN-NATIVE-1", date(2026, 6, 15), [emp()], "Preparer A", 2026,
                                          no_tax_confirmed()), "Approver B")
            net = run.results[0].net_pay
            posted = post_pay_run(service, path, run, accounts, company_id=company, expected_generation=0,
                                  actor="synthetic-payroll", approved=True)
            self.assertEqual(posted.journal_status, POSTED)
            self.assertTrue(posted.native_transaction_id)

            saved = CompanyStore(path).read()
            self.assertEqual(saved.generation, 1)
            details = engine.inspect(saved.native_payload, saved.metadata).details
            transactions = [t for t in details["transactions"] if t["id"] == posted.native_transaction_id]
            self.assertEqual(len(transactions), 1)
            self.assertEqual(transactions[0]["posted_on"], "2026-06-15")
            total = Decimal("0")
            for split in transactions[0]["splits"]:
                total += Decimal(split["value"]["num"]) / Decimal(split["value"]["denom"])
            self.assertEqual(total, Decimal("0"))
            balance = details["balances"][cash.account_id]
            self.assertEqual(Decimal(balance["num"]) / Decimal(balance["denom"]), -net)

            retry = post_pay_run(service, path, run, accounts, company_id=company, expected_generation=0,
                                 actor="synthetic-payroll", approved=True)
            self.assertEqual(retry.native_transaction_id, posted.native_transaction_id)
            self.assertEqual(CompanyStore(path).read().generation, 1)


if __name__ == "__main__":
    unittest.main()

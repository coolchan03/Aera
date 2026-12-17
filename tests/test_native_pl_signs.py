"""Native P&L sign check: GnuCash stores credit-normal income as a negative balance; the report
presents income as a positive figure. Real GnuCash book, gated by AERA_RUN_NATIVE like test_native.py."""
from decimal import Decimal
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.models import PostingCommand, SplitInput
from aera.reports import Split, profit_and_loss
from aera.storage import CompanyStore


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeProfitAndLossSignTests(unittest.TestCase):
    def test_native_credit_income_is_negative_and_reports_as_positive_income(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-pl-sign-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            path = Path(folder) / "Native sign.aera"
            service.create(path, name="Native sign synthetic company")
            initial = CompanyStore(path).read()
            company = initial.metadata["company_id"]
            native = engine.inspect(initial.native_payload, initial.metadata)
            cash = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
            expense = next(a for a in native.book.accounts if a.account_type == "EXPENSE" and not a.placeholder)
            service.post(path, PostingCommand(str(uuid4()), company, "2026-06-15", "USD", "Native sign receipt",
                                              (SplitInput(cash.account_id, "125.25"),
                                               SplitInput(income.account_id, "-125.25"))),
                         expected_generation=0, actor="synthetic-test", approved=True)
            service.post(path, PostingCommand(str(uuid4()), company, "2026-06-16", "USD", "Native sign expense",
                                              (SplitInput(expense.account_id, "40.00"),
                                               SplitInput(cash.account_id, "-40.00"))),
                         expected_generation=1, actor="synthetic-test", approved=True)
            saved = CompanyStore(path).read()
            details = engine.inspect(saved.native_payload, saved.metadata).details

            def native_value(account_id):
                balance = details["balances"][account_id]
                return Decimal(balance["num"]) / Decimal(balance["denom"])

            # Native convention: income (credit-normal) is negative, expense (debit-normal) is positive.
            self.assertEqual(native_value(income.account_id), Decimal("-125.25"))
            self.assertEqual(native_value(expense.account_id), Decimal("40.00"))

            splits = []
            for transaction in details["transactions"]:
                for split in transaction["splits"]:
                    value = Decimal(split["value"]["num"]) / Decimal(split["value"]["denom"])
                    splits.append(Split(split["id"], transaction["id"], transaction["posted_on"],
                                        split["account_id"], value))
            account_types = {account["id"]: account["type"] for account in details["accounts"]}
            report = profit_and_loss(splits, account_types, "2026-01-01", "2026-12-31", saved.generation)
            self.assertEqual(report.income[income.account_id].amount, Decimal("125.25"))
            self.assertEqual(report.expenses[expense.account_id].amount, Decimal("40.00"))
            self.assertEqual(report.net_income, Decimal("85.25"))
            self.assertNotIn(cash.account_id, report.income)
            self.assertNotIn(cash.account_id, report.expenses)


if __name__ == "__main__":
    unittest.main()

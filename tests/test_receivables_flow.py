"""Invoice to cash and back: payment, card deposit with a fee, credit note and refund, checked in the books."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.ui import book_links, entry_service, sample_company, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class ReceivablesFlowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = sample_company.create(Path(folder.name) / "F.aera", ControlledLedgerEngine())
        self.customer = services.save_party(self.ws, {"kind": "customer", "name": "Flow Customer"})["id"]

    def totals(self):
        types, names, _cash = services.company_types(self.ws)
        out = {}
        for posting in entry_service.saved_postings(self.ws):
            for account, value in posting["splits"]:
                out[names[account]] = out.get(names[account], D("0")) + D(value)
        return out

    def test_every_step_lands_in_the_right_accounts(self):
        before = self.totals()
        first = services.create_document(self.ws, "AR", self.customer, "1000.00", "2026-05-01")
        second = services.create_document(self.ws, "AR", self.customer, "200.00", "2026-05-02")
        services.post_document(self.ws, first)
        services.post_document(self.ws, second)
        paid = services.record_payment(self.ws, first, "400.00", "2026-05-03")
        services.post_payment(self.ws, first, paid)
        deposit = services.record_deposit(self.ws, self.customer, "300.00", "9.00", "2026-05-04")
        services.post_deposit(self.ws, deposit["deposit_id"])
        services.credit_document(self.ws, second, "50.00", "2026-05-05")
        services.refund_document(self.ws, first, paid, "100.00", "2026-05-06")
        after = self.totals()
        changed = {name: after[name] - before.get(name, D("0")) for name in after if after[name] != before.get(name, D("0"))}
        self.assertEqual(changed, {"Operating bank": D("591.00"), "Sales": D("-1150.00"),
                                   "Accounts receivable": D("550.00"), "Office and administration": D("9.00")})
        self.assertEqual(sum(changed.values()), D("0"))
        balances = {d["id"]: D(str(d["balance"])) for d in services.list_documents(self.ws, "AR")}
        open_total = balances[first] + balances[second]
        self.assertEqual(changed["Accounts receivable"], open_total)

    def test_chosen_accounts_are_used_and_a_credit_reverses_what_the_invoice_used(self):
        document = services.create_document(self.ws, "AR", self.customer, "100.00", "2026-05-01")
        services.save_document_accounts(self.ws, {"income": "Other income"})
        services.post_document(self.ws, document)
        services.save_document_accounts(self.ws, {"income": "Sales"})
        before = self.totals()
        services.credit_document(self.ws, document, "40.00", "2026-05-02")
        self.assertEqual(self.totals()["Other income"] - before["Other income"], D("40.00"))
        self.assertEqual(self.totals().get("Sales", D("0")), before.get("Sales", D("0")))
        with self.assertRaises(ValueError):
            services.save_document_accounts(self.ws, {"income": "Operating bank"})

    def test_a_refund_pays_from_the_bank_that_took_the_payment(self):
        chart = services.load_state_of(self.ws)["chart"]
        parent = next(a["parent_id"] for a in chart["accounts"] if a["name"] == "Operating bank")
        services.change_account(self.ws, "create", name="Second bank", account_type="BANK", parent_id=parent,
                                code="1090", description="", placeholder=False)
        document = services.create_document(self.ws, "AR", self.customer, "100.00", "2026-05-01")
        services.post_document(self.ws, document)
        services.save_document_accounts(self.ws, {"bank": "Second bank"})
        paid = services.record_payment(self.ws, document, "100.00", "2026-05-03")
        services.post_payment(self.ws, document, paid)
        services.save_document_accounts(self.ws, {})
        services.refund_document(self.ws, document, paid, "25.00", "2026-05-04")
        self.assertEqual(self.totals()["Second bank"], D("75.00"))

    def test_purchases_by_vendor_and_ledger_entries(self):
        vendor = services.save_party(self.ws, {"kind": "vendor", "name": "Flow Vendor"})["id"]
        bill = services.create_document(self.ws, "AP", vendor, "75.00", "2026-05-01")
        services.post_document(self.ws, bill)
        rows = services.run_report(self.ws, "by_vendor", "2026-05-01", "2026-05-01").rows
        self.assertEqual([list(r) for r in rows], [["Vendor", "Billed"], ["Flow Vendor", "75.00"], ["Total", "75.00"]])
        types, names, _cash = services.company_types(self.ws)
        payable = next(i for i, n in names.items() if n == "Accounts payable")
        ledger = services.run_report(self.ws, "general_ledger", "2026-05-01", "2026-05-01", account=payable)
        entry = next(iter(services.report_entries(self.ws, ledger.rows).values()))
        self.assertIn(["Accounts payable", "-75.00"], entry["lines"])

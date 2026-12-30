"""An action dated in a closed period must be refused and leave nothing behind."""
import unittest
from datetime import date

import test_daily_tasks as daily
import test_sales_and_statements as base
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import sales, services
from aera.ui.worksheet_logic import (CopyDocumentSheet, MemorizedSheet, PayBillsSheet, ReceivePaymentsSheet,
                                     SalesReceiptSheet, WriteOffSheet)


class Tests(unittest.TestCase):
    setUp, net, account, document = base.Tests.setUp, base.Tests.net, daily.Tests.account, daily.Tests.document

    def book(self):
        return load_state(CompanyStore(self.ws.path))["receivables"].to_dict()

    def test_nothing_is_left_behind(self):
        invoice, bill = self.document("AR", "50.00"), self.document("AP", "20.00")
        store = CompanyStore(self.ws.path)
        store.close_period(date(2026, 6, 30), actor="test", expected_generation=store.read().generation)
        before = self.book()
        day = "2026-03-01"
        attempts = {
            "pay": lambda: PayBillsSheet(self.ws).pay({"payment": [[day, self.name("BANK")]], "bills": [[bill, ""]]}),
            "receive": lambda: ReceivePaymentsSheet(self.ws).receive(
                {"payment": [[day, self.name("BANK")]], "invoices": [[invoice, ""]]}),
            "writeoff": lambda: WriteOffSheet(self.ws).write({"writeoff": [[invoice, day, self.name("EXPENSE")]]}),
            "copy": lambda: CopyDocumentSheet(self.ws).make({"copy": [[invoice, day]]}),
            "memorized": lambda: MemorizedSheet(self.ws).enter_due(
                {"memorized": [["r", invoice, "month", day, ""]]}, today=date(2026, 3, 2)),
            "receipt": lambda: SalesReceiptSheet(self.ws).record(
                {"sale": [["Cash sales", day, self.name("BANK"), "", ""]],
                 "lines": [["x", self.name("INCOME"), "1", "5", ""]]}),
        }
        services.save_party(self.ws, {"kind": "customer", "name": "Cash sales"}) if not any(
            p["name"] == "Cash sales" for p in services.list_parties(self.ws)) else None
        for label, attempt in attempts.items():
            with self.subTest(label):
                with self.assertRaises((ValueError, PermissionError, RuntimeError)):
                    attempt()
                after = self.book()
                self.assertEqual([d["id"] for d in after["documents"]], [d["id"] for d in before["documents"]])
                self.assertEqual([d["payments"] + d["credits"] for d in after["documents"]],
                                 [d["payments"] + d["credits"] for d in before["documents"]])


if __name__ == "__main__":
    unittest.main()

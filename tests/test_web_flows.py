"""Route tests for web screen actions that need a controlled ledger engine: loan review/post, lease journals and
tie-out, tax attribute delete and market values. Synthetic data only; the engine double is not GnuCash."""
import json
import tempfile
import threading
import unittest
from decimal import Decimal as D
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from aera import bank_review, security
from aera.company import CompanyService
from aera.loans import LoanRecord
from aera.assets import Asset
from aera.storage import CompanyStore
from aera.web import make_server
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

ROOT = Path(__file__).resolve().parents[1]
MAPPING = {"name": "b", "fields": {"date": "Date", "payee": "Payee", "amount": "Amount"}}
CSV = b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n2027-02-03,Supplies,-25.00\n"
LEASE_ACCOUNTS = {"right_of_use": "Equipment", "liability": "Loans payable", "cash": "Operating bank",
                  "expense": "Operating expenses", "gain": "Other income", "loss": "Office and administration"}


class WebFlowRouteTests(unittest.TestCase):
    def setUp(self):
        root = ROOT / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-web-flows-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "WebFlows.aera"
        self.service = CompanyService(ControlledLedgerEngine())
        self.service.create(self.path, name="Synthetic web flows company")
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        self.server = make_server("127.0.0.1", 0, engine=ControlledLedgerEngine())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.token = self.login("admin", "synthetic-admin-pass")
        from aera.ui import services
        self.ws = services.open_company(self.path)

    def call(self, method, route, body=None, token=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(self.base + route, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", "Bearer " + token)
        try:
            with urlopen(request) as response:
                text = response.read().decode("utf-8")
                return response.status, (json.loads(text) if text.startswith(("{", "[")) else text)
        except HTTPError as error:
            text = error.read().decode("utf-8")
            return error.code, (json.loads(text) if text.startswith(("{", "[")) else text)

    def login(self, username, password):
        status, data = self.call("POST", "/api/login", {"path": str(self.path), "username": username,
                                                       "password": password})
        self.assertEqual(status, 200, data)
        return data["token"]

    def screen(self, key):
        status, body = self.call("GET", f"/api/screen?path={self.path}&key={key}", token=self.token)
        self.assertEqual(status, 200, body)
        return body

    def act(self, key, action, values=None, tables=None):
        return self.call("POST", "/api/screen", {"path": str(self.path), "key": key, "action": action,
                                                 "values": values or {}, "tables": tables or {}},
                         token=self.token)

    def test_loantools_review_and_post_split_through_route(self):
        from aera.ui import services, entry_service
        ids = {name: identity for identity, name, _kind in entry_service.accounts(self.ws)}
        services.save_loan(self.ws, LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))
        services.import_bank_file(self.ws, CSV, "b.csv", bank_account_id=ids["Operating bank"], granted_by="Alex",
                                  mapping=MAPPING)
        book = bank_review.read_book(CompanyStore(self.path))
        provider_id = next(line.provider_id for line in book.lines if line.description == "Van loan")
        status, body = self.act("loantools", "review", {"row": provider_id, "loan": "L-1", "mode": "suggested",
                                                       "fees": "0", "escrow": "0"})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["message"].startswith("Ready to post."), body["message"])
        review_rows = dict(body["results"]["rows"])
        self.assertEqual(review_rows["Can post"], "Yes")
        self.assertEqual(review_rows["Interest"], "30.00")
        values = {"row": provider_id, "loan": "L-1", "mode": "suggested", "fees": "0", "escrow": "0",
                  "source": "Loan agreement", "loan_account": "Loans payable",
                  "interest_account": "Office and administration", "fee_account": "", "escrow_account": ""}
        status, body = self.act("loantools", "post", values)
        self.assertEqual(status, 200, body)
        self.assertIn("Payment 1 is in the books: interest 30.00, principal 990.07", body["message"])
        self.assertIn("Approved by admin.", body["message"])
        status, body = self.act("loantools", "history", {"loan": "L-1"})
        self.assertEqual(status, 200, body)
        history = body["results"]["rows"]
        self.assertTrue(history, body)
        self.assertEqual((history[-1][1], history[-1][4], history[-1][6]), ("payment_posted", "admin", "admin"))
        status, body = self.act("loantools", "post", values)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["message"], "Payment 1 is already in the books. No new posting was made.")
        status, body = self.act("loantools", "history", {"loan": "L-1"})
        self.assertEqual(len(body["results"]["rows"]), len(history), "A retry must not add another approval record.")

    def test_lease_commencement_payment_cost_tieout_and_remeasurement_through_route(self):
        status, body = self.act("leases", "new", {"new_id": "office", "commencement": "2026-01-01", "months": "12",
                                                 "payment": "1000.00", "rate": "6", "timing": "arrears",
                                                 "source": "Lease", "approved_by": "Alex"})
        self.assertEqual(status, 200, body)
        row = {"row": "office:1", **LEASE_ACCOUNTS}
        status, body = self.act("leases", "commencement", row)
        self.assertEqual((status, body["message"]), (200, "commencement is in the books."))
        status, body = self.act("leases", "tieout", row)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["message"].startswith("Does not tie out."), body["message"])
        status, body = self.act("leases", "pay", {"row": "office:1", "source": "bank-1"})
        self.assertEqual((status, body["message"]), (200, "Month 1's payment is recorded."))
        status, body = self.act("leases", "payment", row)
        self.assertEqual((status, body["message"]), (200, "payment:1 is in the books."))
        status, body = self.act("leases", "cost", row)
        self.assertEqual((status, body["message"]), (200, "cost:1 is in the books."))
        status, body = self.act("leases", "tieout", row)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["message"].startswith("Ties out."), body["message"])
        self.assertIn("Liability: schedule 10677.02, ledger 10677.02", body["message"])
        status, body = self.act("leases", "modify", {"lease": "office", "effective_period": "1",
                                                     "new_payments": ",".join(["1100.00"] * 11),
                                                     "new_rate": "12", "source": "Amendment",
                                                     "reason": "More space", "approved_by": "Alex"})
        self.assertEqual(status, 200, body)
        self.assertIn("modified from month 2", body["message"])
        status, body = self.act("leases", "postjournal", {"lease": "office", "journal": "remeasurement:1",
                                                          **LEASE_ACCOUNTS})
        self.assertEqual((status, body["message"]), (200, "Lease journal remeasurement:1 is in the books."))
        status, body = self.act("leases", "postjournal", {"lease": "office", "journal": "remeasurement:1",
                                                          **LEASE_ACCOUNTS})
        self.assertEqual(status, 400, body)

    def test_tax_attribute_save_delete_through_route(self):
        from aera.ui import services
        services.save_asset(self.ws, Asset("MACHINE", "Synthetic machine", "2026-01-05", "2026-01-05",
                                           D("5000.00"), True, "Wears out", D("100")))
        status, body = self.act("taxdepreciation", "save", {"asset": "MACHINE", "jurisdiction": "US-federal",
                                                            "method": "MACRS", "years": "5", "source": "2026 return"})
        self.assertEqual((status, body["message"]), (200, "Saved."))
        status, body = self.act("taxdepreciation", "report", {"jurisdiction": "US-federal", "year": "2026"})
        self.assertEqual(status, 200, body)
        self.assertIn(["MACHINE", "1000.00"], [r[:2] for r in body["results"]["rows"]])
        status, body = self.act("taxdepreciation", "delete", {"asset": "MACHINE", "jurisdiction": "US-federal"})
        self.assertEqual((status, body["message"]), (200, "Deleted."))
        status, body = self.act("taxdepreciation", "report", {"jurisdiction": "US-federal", "year": "2026"})
        self.assertEqual(status, 200, body)
        row = next(r for r in body["results"]["rows"] if r[0] == "MACHINE")
        self.assertEqual(row[1], "MISSING")
        self.assertEqual(row[3], "Record how this asset is depreciated for US-federal.")
        self.assertIn("Missing: MACHINE", body["message"])

    def test_market_value_is_saved_and_reported_through_route(self):
        from aera.ui import services
        services.save_asset(self.ws, Asset("TRUCK", "Synthetic truck", "2026-01-05", "2026-01-05",
                                           D("2500.00"), True, "Wears out", D("100")))
        status, body = self.act("assettools", "market", {"asset": "TRUCK", "as_of": "2026-06-30", "value": "3100.00",
                                                         "provider": "Appraiser", "reference": "Report 7"})
        self.assertEqual((status, body["message"]), (200, "Saved."))
        rows = self.screen("assettools")["tables"][0]["rows"]
        row = next(r for r in rows if r[0] == "TRUCK")
        self.assertEqual((str(row[3]), row[4]), ("3100.00", "2026-06-30"))


if __name__ == "__main__":
    unittest.main()

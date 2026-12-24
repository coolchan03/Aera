"""The web app offers the screens the desktop app has, with the same calculations and role checks."""
import base64
from urllib.parse import quote
import unittest

from tests import test_web


class WebScreenTests(unittest.TestCase):
    call, start = test_web.WebApiTests.call, test_web.WebApiTests.start

    def setUp(self):
        test_web.WebApiTests.setUp(self)
        self.admin = self.login("admin", "synthetic-admin-pass")
        self.viewer = self.login("viewer", "synthetic-user-pass")

    def login(self, name, password):
        status, body = self.call("POST", "/api/login", {"path": str(self.path), "username": name,
                                                        "password": password})
        self.assertEqual(status, 200, body)
        return body["token"]

    def screen(self, key, token=None):
        return self.call("GET", f"/api/screen?path={self.path}&key={key}", token=token or self.admin)

    def act(self, key, action, values=None, tables=None, token=None):
        return self.call("POST", "/api/screen", {"path": str(self.path), "key": key, "action": action,
                                                 "values": values or {}, "tables": tables or {}},
                         token=token or self.admin)

    def test_every_desktop_only_screen_is_offered_and_opens(self):
        status, body = self.call("GET", f"/api/screens?path={self.path}", token=self.admin)
        self.assertEqual(status, 200, body)
        keys = [s["key"] for s in body]
        for key in ("orders", "mileage", "funds", "jobs", "group", "close", "accruals", "forecasts", "workpapers",
                    "loanrates", "employees", "inventory", "rules", "checks", "taxforms", "payrollactions",
                    "credits"):
            self.assertIn(key, keys)
            status, screen = self.screen(key)
            self.assertEqual(status, 200, (key, screen))

    def test_a_role_without_payroll_cannot_see_or_use_payroll_screens(self):
        keys = [s["key"] for s in self.call("GET", f"/api/screens?path={self.path}", token=self.viewer)[1]]
        self.assertNotIn("employees", keys)
        self.assertEqual(self.screen("employees", self.viewer)[0], 403)
        self.assertEqual(self.act("employees", "save", tables={"employees": []}, token=self.viewer)[0], 403)

    def test_a_worksheet_saves_and_calculates(self):
        rows = {"costs": [["Job A", "labor", "400"], ["Job A", "materials", "250"]]}
        status, body = self.act("jobs", "save", tables=rows)
        self.assertEqual(status, 200, body)
        self.assertEqual(self.screen("jobs")[1]["tables"][0]["rows"], rows["costs"])
        status, body = self.act("jobs", "calculate", tables=rows)
        self.assertIn(["Job A", "All", "650"], body["results"]["rows"])

    def test_bad_rows_are_refused_and_nothing_is_stored(self):
        status, body = self.act("jobs", "save", tables={"costs": [["Job A", "labor", "abc"]]})
        self.assertEqual(status, 400, body)
        self.assertEqual(self.screen("jobs")[1]["tables"][0]["rows"], [])

    def test_a_check_is_printed_as_a_pdf_and_listed(self):
        values = {"payee": "Example", "amount": "12.50", "date": "2026-12-04", "account": "Operating expenses",
                  "first_number": "1001"}
        status, body = self.act("checks", "print", values)
        self.assertEqual(status, 200, body)
        self.assertTrue(base64.b64decode(body["file"]["content_b64"]).startswith(b"%PDF"))
        self.assertEqual(self.screen("checks")[1]["tables"][0]["rows"][0][0], "1001")


class LoanAssetLeaseWebScreenTests(unittest.TestCase):
    """The loan, lease, tax depreciation, asset, bank import and entry tag screens on the web."""
    call, start = test_web.WebApiTests.call, test_web.WebApiTests.start
    setUp, login, screen, act = (WebScreenTests.setUp, WebScreenTests.login, WebScreenTests.screen,
                                 WebScreenTests.act)

    def workspace(self):
        from aera.ui import services
        return services.open_company(self.path)

    def test_the_new_screens_open(self):
        for key in ("loantools", "leases", "taxdepreciation", "assettools", "bankimports", "entrytags"):
            status, body = self.screen(key)
            self.assertEqual(status, 200, (key, body))
        names = [f["name"] for f in self.screen("group")[1]["fields"]]
        self.assertIn("company_password", names)

    def test_property_purchase_tax_report_and_repair_check(self):
        values = {"land_id": "LAND", "building_id": "BLDG", "description": "Elm St", "acquisition_date": "2025-03-01",
                  "placed_in_service": "2025-03-01", "total_cost": "125000.00", "land_value": "25000",
                  "building_value": "100000", "allocation_basis": "Assessment", "business_use_pct": "100"}
        status, body = self.act("assettools", "property", values)
        self.assertEqual((status, body["message"]), (200, "Building 100000.00, land 25000.00. The land is not depreciated."))
        status, body = self.act("taxdepreciation", "save", {"asset": "BLDG", "jurisdiction": "US-federal",
                                                            "method": "MACRS", "years": "39", "source": "2025 return"})
        self.assertEqual(status, 200, body)
        # 100,000 nonresidential real property placed in service in March: Table A-7a 2.033% = 2,033.00.
        status, body = self.act("taxdepreciation", "report", {"jurisdiction": "US-federal", "year": "2025"})
        self.assertEqual(body["message"], "Total 2,033.00.")
        status, body = self.act("assettools", "repair", {"repair_amount": "900", "betterment": "Yes"})
        self.assertIn("Review it", body["message"])

    def test_a_lease_is_saved_and_a_month_paid(self):
        status, body = self.act("leases", "new", {"new_id": "office", "commencement": "2026-01-01", "months": "12",
                                                  "payment": "1000.00", "rate": "6", "timing": "arrears",
                                                  "source": "Lease", "approved_by": "Alex"})
        self.assertEqual(status, 200, body)
        rows = self.screen("leases")[1]["tables"][0]["rows"]
        # PV 11,618.93; month 1 interest 58.09, liability 10,677.02.
        self.assertEqual(rows[0][:6], ["office:1", "2026-01-31", "1000.00", "58.09", "1000.00", "10677.02"])
        status, body = self.act("leases", "pay", {"row": "office:1", "source": "bank-1"})
        self.assertEqual((status, body["message"]), (200, "Month 1's payment is recorded."))

    def test_the_check_layout_is_saved_and_a_sample_printed(self):
        status, body = self.act("checklayout", "sample", {"payee_x": "30"})
        self.assertEqual(status, 200, body)
        self.assertTrue(base64.b64decode(body["file"]["content_b64"]).startswith(b"%PDF"))
        status, body = self.act("checklayout", "save", {"payee_x": "30"})
        self.assertEqual(status, 200, body)
        fields = {f["name"]: f.get("value", f.get("default")) for f in self.screen("checklayout")[1]["fields"]}
        self.assertEqual(fields["payee_x"], "30")
        self.assertEqual(self.act("checklayout", "save", {"payee_x": "500"})[0], 400)

    def test_a_tag_report_amount_opens_its_entries(self):
        # The figures are checked in test_entry_tags; this checks the route passes the cell through.
        from unittest import mock
        with mock.patch("aera.ui.services.tag_entries_text", return_value="2026-05-01  Lumber: 300.00") as found:
            status, body = self.call("GET", f"/api/reports/tag-entries?path={self.path}&kind=by_job"
                                            f"&start=2026-01-01&end=2026-12-31&value=Kitchen"
                                            f"&account={quote('Office & supplies')}", token=self.admin)
        self.assertEqual((status, body), (200, {"text": "2026-05-01  Lumber: 300.00"}))
        self.assertEqual(found.call_args.args[1:], ("2026-01-01", "2026-12-31", "by_job", "Kitchen",
                                                    "Office & supplies"))

    def test_a_loan_statement_is_checked(self):
        from decimal import Decimal as D
        from aera.loans import LoanRecord
        from aera.ui import services
        services.save_loan(self.workspace(), LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))
        status, body = self.act("loantools", "statement", {"row": "L-1:1", "interest": "30.00", "principal": "990.07",
                                                           "statement_date": "2027-02-05", "source": "Statement"})
        self.assertEqual((status, body["message"]), (200, "The statement matches the schedule."))
        status, body = self.act("loantools", "split", {"loan": "L-1", "amount": "1020.07", "approved_by": "Alex",
                                                       "source": "Loan agreement"})
        self.assertEqual(status, 200, body)

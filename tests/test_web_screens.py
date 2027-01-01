"""The web app offers the screens the desktop app has, with the same calculations and role checks."""
import base64
import json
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
                    "loanrates", "taxora", "employees", "employerrates", "openingpayroll", "dewithholding", "payoffquote", "periodlock", "exchange", "loanapproval", "inventory", "rules", "checks", "taxforms", "payrollactions",
                    "credits", "itemized", "statereturns"):
            self.assertIn(key, keys)
            status, screen = self.screen(key)
            self.assertEqual(status, 200, (key, screen))

    def test_every_screen_in_the_navigation_is_in_a_menu(self):
        import re
        from aera.web import INDEX_HTML
        found = {name: set(re.findall(r"'([a-z]+|s:[a-z]+)'", re.search(name + r"=\[\[(.*?)\]\];", INDEX_HTML).group(1)))
                 for name in ("NAV_GROUPS", "const MENUS")}
        self.assertGreater(len(found["NAV_GROUPS"]), 60)
        self.assertEqual(found["NAV_GROUPS"] - found["const MENUS"], set())

    def taxora_choices(self, tables, token=None):
        return self.call("POST", "/api/screen/choices", {"path": str(self.path), "key": "taxora", "tables": tables},
                         token=token or self.admin)

    def test_pick_lists_follow_the_return_chosen(self):
        status, lists = self.taxora_choices({"settings": [["schedule-c", "2026", "cash"]], "accounts": []})
        self.assertEqual(status, 200, lists)
        self.assertIn("supplies", lists["accounts"]["2"])
        _, lists = self.taxora_choices({"settings": [["1065", "2026", "cash"]], "accounts": []})
        self.assertNotIn("supplies", lists["accounts"]["2"])

    def test_load_then_export_gives_a_file(self):
        rows = {"settings": [["1120-S", "2026", "accrual"]], "accounts": []}
        status, loaded = self.act("taxora", "load", tables=rows)
        self.assertEqual(status, 200, loaded)
        status, out = self.act("taxora", "export", tables=loaded["tables"])
        self.assertEqual(status, 200, out)
        self.assertEqual(json.loads(base64.b64decode(out["file"]["content_b64"]))["tax_type"], "1120-S")

    def test_a_file_that_is_not_from_taxora_is_refused_in_plain_words(self):
        status, body = self.call("POST", "/api/taxora/preview", {"path": str(self.path), "content": "nope"},
                                 token=self.admin)
        self.assertEqual(status, 400)
        self.assertIn("not a Taxora adjustments file", body["error"])

    def test_a_role_without_payroll_cannot_see_or_use_payroll_screens(self):
        keys = [s["key"] for s in self.call("GET", f"/api/screens?path={self.path}", token=self.viewer)[1]]
        self.assertNotIn("employees", keys)
        self.assertNotIn("statereturns", keys)
        self.assertEqual(self.screen("statereturns", self.viewer)[0], 403)
        self.assertEqual(self.screen("employees", self.viewer)[0], 403)
        self.assertEqual(self.act("employees", "save", tables={"employees": []}, token=self.viewer)[0], 403)

    def test_state_returns_builds_a_texas_worksheet_and_pdf_from_approved_runs(self):
        from datetime import date
        from decimal import Decimal as D
        from unittest import mock
        from aera.payroll_v1 import EmployeeResult, PayRun
        wages = D("4000")
        employee = EmployeeResult(
            employee_id="T1", name="Alpha", state="TX", gross=wages, pretax=D("0"), posttax=D("0"),
            fica_wages=wages, income_tax=D("0"), state_income_tax=D("0"), ss_employee=D("0"),
            medicare_employee=D("0"), additional_medicare=D("0"), ss_employer=D("0"),
            medicare_employer=D("0"), futa_employer=D("0"), net_pay=wages, suta_employer=D("108.00"),
            suta_figured=True)
        run = PayRun("R1", date(2026, 2, 15), 2026, "Preparer", "approved", "Approver", (employee,))
        values = {"state": "Texas - TWC Form C-3", "quarter": "1", "year": "2026", "rate": "2.7",
                  "training": ""}
        with mock.patch("aera.payroll_run_store.load_pay_runs", return_value=[run]):
            status, body = self.act("statereturns", "preview", values)
            self.assertEqual(status, 200, body)
            lines = dict(body["results"]["rows"])
            self.assertEqual(lines["Item 14 - Taxable wages paid this quarter"], "$4,000.00")
            self.assertEqual(lines["Item 15 - Tax due (Item 14 x Item 4)"], "$108.00")
            self.assertIn("Reconciles with payroll SUTA", body["message"])
            self.assertEqual(body["tables"]["employees"][0][0], "T1")
            status, body = self.act("statereturns", "pdf", values)
            self.assertEqual(status, 200, body)
            self.assertTrue(base64.b64decode(body["file"]["content_b64"]).startswith(b"%PDF"))

    def test_state_returns_screen_checks_needed_inputs_and_missing_pay_runs(self):
        status, body = self.act("statereturns", "preview", {"state": "Texas - TWC Form C-3", "quarter": "1",
                                                             "year": "2026", "rate": "1.0", "training": ""})
        self.assertEqual(status, 400, body)
        self.assertIn("No approved Texas pay runs", body["error"])
        status, body = self.act("statereturns", "preview", {"state": "Mississippi - MDES Form UI-2/UI-3",
                                                             "quarter": "1", "year": "2026", "rate": "1.0",
                                                             "training": ""})
        self.assertEqual(status, 400, body)
        self.assertIn("training contribution rate", body["error"])
        status, body = self.act("statereturns", "preview", {"state": "Texas - TWC Form C-3", "quarter": "x",
                                                             "year": "2026", "rate": "1.0"})
        self.assertEqual(status, 400, body)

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

    def test_a_kind_of_tag_of_its_own_is_offered_on_the_reports_page(self):
        status, body = self.act("entrytags", "addkind", {"kind": "Truck"})
        self.assertEqual(status, 200, body)
        status, body = self.call("GET", f"/api/reports/tag-kinds?path={self.path}", token=self.admin)
        self.assertEqual((status, body), (200, [{"kind": "by_tag1", "name": "Profit and Loss by Truck"}]))

    def test_property_purchase_tax_report_and_repair_check(self):
        values = {"land_id": "LAND", "building_id": "BLDG", "description": "Elm St", "acquisition_date": "2025-03-01",
                  "placed_in_service": "2025-03-01", "total_cost": "125000.00", "land_value": "25000",
                  "building_value": "100000", "allocation_basis": "Assessment", "business_use_pct": "100"}
        status, body = self.act("assettools", "preview", values)
        self.assertEqual(status, 200, body)
        self.assertIn("Building BLDG: 100,000.00", body["message"])
        self.assertIn("Nothing is saved or posted", body["message"])
        self.assertEqual(self.screen("assettools")[1]["tables"][0]["rows"], [])
        status, body = self.act("assettools", "property", values)
        self.assertEqual((status, body["message"]), (200, "Building 100000.00, land 25000.00. The land is not depreciated."))
        status, body = self.act("taxdepreciation", "save", {"asset": "BLDG", "jurisdiction": "US-federal",
                                                            "method": "MACRS", "years": "39", "source": "2025 return"})
        self.assertEqual(status, 200, body)
        # 100,000 nonresidential real property placed in service in March: Table A-7a 2.033% = 2,033.00.
        status, body = self.act("taxdepreciation", "report", {"jurisdiction": "US-federal", "year": "2025"})
        self.assertEqual(body["message"], "Total 2,033.00.")
        status, body = self.act("taxdepreciation", "booktax", {"asset": "BLDG", "jurisdiction": "US-federal",
                                                               "book_life": "39", "book_salvage": "0"})
        self.assertEqual(status, 200, body)
        self.assertIn("Book vs tax worksheet for BLDG", body["message"])
        self.assertEqual(str(body["results"]["rows"][0][0]), "2025")
        self.assertEqual(body["results"]["rows"][0][1], "2,564.10")
        self.assertEqual(body["results"]["rows"][0][2], "2,033.00")
        status, body = self.act("taxdepreciation", "booktax", {"asset": "BLDG", "jurisdiction": "US-federal",
                                                               "book_life": "", "book_salvage": "0"})
        self.assertIn("No book schedule", body["message"])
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

    def test_lease_modify_terminate_classify_and_book_tax_actions(self):
        status, body = self.act("leases", "new", {"new_id": "mod2", "commencement": "2026-01-01", "months": "12",
                                                  "payment": "1000.00", "rate": "6", "timing": "arrears",
                                                  "source": "Lease", "approved_by": "Alex"})
        self.assertEqual(status, 200, body)
        changes = self.screen("leases")[1]["tables"][1]["rows"]
        self.assertEqual([row[1] for row in changes], ["Original terms"])
        labels = {f["name"]: f["label"] for f in self.screen("leases")[1]["fields"]}
        self.assertEqual(labels["effective_period"], "Completed months before the change")
        # Seven payments after month 6 would run to month 13 on a 12-month lease and are refused.
        status, body = self.act("leases", "modify", {"lease": "mod2", "effective_period": "6",
                                                      "new_payments": ",".join(["1200.00"] * 7),
                                                      "new_rate": "6", "source": "Amendment",
                                                      "reason": "More space", "approved_by": "Alex"})
        self.assertEqual(status, 400, body)
        self.assertIn("run past the end of the lease term", body["error"])
        status, body = self.act("leases", "modify", {"lease": "mod2", "effective_period": "6",
                                                      "new_payments": ",".join(["1200.00"] * 6),
                                                      "new_rate": "6", "source": "Amendment",
                                                      "reason": "More space", "approved_by": "Alex"})
        self.assertEqual(status, 200, body)
        self.assertIn("modified from month 7", body["message"])
        months = self.screen("leases")[1]
        self.assertTrue(any(row[0] == "mod2:7" and row[2] == "1200.00" for row in months["tables"][0]["rows"]))
        self.assertTrue(any(row[0] == "mod2:6" and row[2] == "1000.00" for row in months["tables"][0]["rows"]))
        changes = self.screen("leases")[1]["tables"][1]["rows"]
        self.assertIn("Modification", [row[1] for row in changes])
        status, body = self.act("leases", "booktax", {"lease": "mod2"})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["results"]["rows"]), 12)
        self.assertIn("Worksheet only", body["message"])
        status, body = self.act("leases", "classify", {
            "new_id": "cls", "class_term": "60", "class_life": "120", "class_pv": "8000", "class_fair": "10000",
            "class_rule": "Policy memo 1", "class_term_threshold": "0.75", "class_pv_threshold": "0.9",
            "class_transfer": "No", "class_purchase": "No"})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["message"].startswith("Operating lease under Policy memo 1"))
        status, body = self.act("leases", "terminate", {"lease": "mod2", "after_period": "9",
                                                        "penalty": "250.00", "source": "Letter", "reason": "Moved out"})
        self.assertEqual(status, 200, body)
        changes = self.screen("leases")[1]["tables"][1]["rows"]
        self.assertIn("Termination", [row[1] for row in changes])
        status, body = self.act("leases", "booktax", {"lease": "mod2"})
        self.assertEqual(len(body["results"]["rows"]), 9)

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

    def test_loan_tools_offer_review_post_and_history_actions(self):
        status, body = self.screen("loantools")
        self.assertEqual(status, 200, body)
        actions = {a["name"] for a in body["actions"]}
        self.assertTrue({"statement", "split", "review", "post", "history"} <= actions)
        status, body = self.act("loantools", "history", {"loan": ""})
        self.assertEqual(status, 200, body)
        self.assertIn("No approvals recorded", body["message"])
        status, body = self.act("loantools", "review", {})
        self.assertEqual(status, 400, body)
        self.assertIn("Nothing was posted", body["error"])

    def test_lease_screen_offers_new_lease_fields(self):
        status, body = self.screen("leases")
        self.assertEqual(status, 200, body)
        names = [f["name"] for f in body["fields"]]
        for wanted in ("new_id", "commencement", "months", "payment", "timing"):
            self.assertIn(wanted, names)
        self.assertIn("Save new lease", [a["label"] for a in body["actions"]])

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

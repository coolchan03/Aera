"""The web app offers the screens the desktop app has, with the same calculations and role checks."""
import base64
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

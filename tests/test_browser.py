"""The in-browser app: open, change and take away a company file through the web app's own routes."""
import json
import tempfile
import unittest
from pathlib import Path

from aera.browser import Browser


class BrowserTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.browser = Browser(Path(folder.name) / "work")

    def call(self, opened, method, url, body=None):
        headers = {"Authorization": "Bearer " + opened["token"], "Content-Type": "application/json"}
        reply = json.loads(self.browser.request(method, url, json.dumps(headers),
                                                None if body is None else json.dumps(body)))
        self.assertLess(reply["status"], 300, reply["body"])
        return json.loads(reply["body"])

    def test_voiding_from_review_and_excluding_bank_lines(self):
        opened = json.loads(self.browser.example())
        path = opened["path"]
        rows = self.call(opened, "GET", f"/api/postings?path={path}")["postings"]
        self.call(opened, "POST", "/api/postings/void",
                  {"path": path, "command_id": rows[0]["command_id"], "reason": "entered twice"})
        self.assertEqual(len(self.call(opened, "GET", f"/api/postings?path={path}")["postings"]), len(rows) + 1)
        lines = self.call(opened, "GET", f"/api/banking?path={path}")["book"]["lines"]
        waiting = [l["provider_id"] for l in lines if l["status"] in ("unmatched", "categorised")][:2]
        self.assertEqual(self.call(opened, "POST", "/api/banking/exclude",
                                   {"path": path, "provider_ids": waiting, "excluded": True})["changed"], len(waiting))
        after = self.call(opened, "GET", f"/api/banking?path={path}")["book"]["lines"]
        self.assertEqual([l["status"] for l in after if l["provider_id"] in waiting], ["excluded"] * len(waiting))
        self.call(opened, "GET", f"/api/checks?path={path}")

    def test_new_post_download_and_upload_again(self):
        opened = json.loads(self.browser.new("My Company"))
        self.assertFalse(opened["sign_in"])
        accounts = self.call(opened, "GET", f"/api/accounts?path={opened['path']}")
        ids = {accounts["names"][a]: a for a in accounts["types"]}
        bank, other = ids["Operating bank"], ids["Office and administration"]
        self.call(opened, "POST", "/api/postings", {"posted_on": "2026-03-05", "description": "First entry",
                  "splits": [{"account_id": bank, "value": "25.00"}, {"account_id": other, "value": "-25.00"}]})
        data = self.browser.download()
        again = json.loads(self.browser.upload("My Company.aera", data))
        postings = self.call(again, "GET", f"/api/postings?path={again['path']}")["postings"]
        self.assertEqual([p["description"] for p in postings], ["First entry"])

    def test_every_screen_of_the_example_company_answers(self):
        opened = json.loads(self.browser.example())
        path = opened["path"]
        for route in ("home", "dashboard", "accounts", "postings"):
            self.call(opened, "GET", f"/api/{route}?path={path}")
        for screen in self.call(opened, "GET", "/api/screens"):
            self.call(opened, "GET", f"/api/screen?path={path}&key={screen['key']}")

    def test_a_file_that_is_not_a_company_is_refused(self):
        with self.assertRaisesRegex(ValueError, "cannot be opened"):
            self.browser.upload("x.aera", b"not a company")


class NoQtTests(unittest.TestCase):
    def test_the_browser_app_loads_without_the_desktop_toolkit(self):
        import subprocess
        import sys
        code = "import sys; sys.modules['PySide6'] = None; import aera.browser, tempfile; aera.browser.Browser(tempfile.mkdtemp()).example()"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])

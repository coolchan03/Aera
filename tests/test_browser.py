"""The in-browser app: open, change and take away a company file through the web app's own routes."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aera.browser import Browser

ROOT = Path(__file__).resolve().parents[1]


class BrowserTests(unittest.TestCase):
    PASSWORD = "synthetic-pass-1"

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

    def raw(self, method, url, token=None, body=None):
        """One request that may be refused; returns (status, parsed body or {})."""
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        reply = json.loads(self.browser.request(method, url, json.dumps(headers),
                                                None if body is None else json.dumps(body)))
        return reply["status"], json.loads(reply["body"]) if reply["body"] else {}

    def sign_in(self, path, username, password=None):
        return self.raw("POST", "/api/login", None,
                        {"path": path, "username": username, "password": self.PASSWORD if password is None else password})

    def company_with_users(self, name="Roles Co"):
        """A reopened company that has one admin (owner), plus the admin's login."""
        opened = json.loads(self.browser.new(name))
        status, _user = self.raw("POST", "/api/users", opened["token"],
                                 {"path": opened["path"], "username": "owner", "password": self.PASSWORD, "role": "admin"})
        self.assertEqual(status, 201)
        again = json.loads(self.browser.upload(name + ".aera", self.browser.download()))
        self.assertTrue(again["sign_in"])
        status, login = self.sign_in(again["path"], "owner")
        self.assertEqual(status, 200)
        return again, login["token"]

    def add_user(self, admin_token, path, username, role):
        status, body = self.raw("POST", "/api/users", admin_token,
                                {"path": path, "username": username, "password": self.PASSWORD, "role": role})
        self.assertEqual(status, 201, body)
        return body

    def test_local_token_stops_working_when_first_user_is_added_and_first_user_must_be_admin(self):
        opened = json.loads(self.browser.new("Local Roles"))
        self.assertFalse(opened["sign_in"])
        self.assertEqual(opened["user"], {"username": "You", "role": "admin"})
        token, path = opened["token"], opened["path"]
        self.assertEqual(self.raw("GET", f"/api/users?path={path}", token)[0], 200)
        self.assertEqual(self.sign_in(path, "owner")[0], 409)  # no users exist yet

        status, body = self.raw("POST", "/api/users", token,
                                {"path": path, "username": "clerk", "password": self.PASSWORD, "role": "user"})
        self.assertEqual(status, 400)
        self.assertIn("admin", body["error"])
        self.assertEqual(self.raw("GET", f"/api/accounts?path={path}", token)[0], 200)

        status, _user = self.raw("POST", "/api/users", token,
                                 {"path": path, "username": "owner", "password": self.PASSWORD, "role": "admin"})
        self.assertEqual(status, 201)
        self.assertEqual(self.raw("GET", f"/api/accounts?path={path}", token)[0], 401)
        self.assertEqual(self.raw("POST", "/api/users", token,
                                  {"path": path, "username": "other", "password": self.PASSWORD, "role": "admin"})[0], 401)
        status, login = self.sign_in(path, "owner")
        self.assertEqual(status, 200)
        self.assertEqual(self.raw("GET", f"/api/users?path={path}", login["token"])[0], 200)

    def test_setup_route_first_admin_also_ends_local_access(self):
        opened = json.loads(self.browser.new("Setup Roles"))
        path, local_token = opened["path"], opened["token"]
        status, body = self.raw("POST", "/api/setup", None,
                                {"path": path, "username": "owner", "password": self.PASSWORD})
        self.assertEqual(status, 201, body)
        self.assertEqual(body["user"]["role"], "admin")
        self.assertEqual(self.raw("GET", f"/api/accounts?path={path}", local_token)[0], 401)
        self.assertEqual(self.sign_in(path, "owner")[0], 200)

    def test_reopened_file_with_users_requires_sign_in_and_rejects_old_tokens(self):
        opened = json.loads(self.browser.new("Locked Co"))
        local_token, path = opened["token"], opened["path"]
        status, _user = self.raw("POST", "/api/users", local_token,
                                 {"path": path, "username": "owner", "password": self.PASSWORD, "role": "admin"})
        self.assertEqual(status, 201)
        data = self.browser.download()

        again = json.loads(self.browser.upload("Locked Co.aera", data))
        self.assertTrue(again["sign_in"])
        self.assertNotIn("token", again)
        self.assertNotIn("user", again)
        self.assertEqual(self.raw("GET", f"/api/accounts?path={again['path']}", local_token)[0], 401)
        self.assertEqual(self.raw("GET", f"/api/accounts?path={again['path']}")[0], 401)
        # An old local token is not accepted even when asked against the new copy's path.
        self.assertEqual(self.raw("GET", f"/api/accounts?path={path}", local_token)[0], 401)

        status, wrong = self.sign_in(again["path"], "owner", "not-the-password")
        self.assertEqual(status, 401)
        self.assertIn("Wrong username or password", wrong["error"])
        status, login = self.sign_in(again["path"], "owner")
        self.assertEqual(status, 200)
        self.assertEqual(login["user"]["username"], "owner")
        self.assertEqual(login["user"]["role"], "admin")
        self.assertEqual(login["path"], again["path"])
        self.assertEqual(self.raw("GET", f"/api/accounts?path={again['path']}", login["token"])[0], 200)

        # Opening or creating another company clears every old session.
        self.browser.new("Next Co")
        self.assertEqual(self.raw("GET", f"/api/accounts?path={again['path']}", login["token"])[0], 401)

    def test_roles_are_enforced_for_managers_and_users_in_browser(self):
        opened, admin = self.company_with_users("Role Checks")
        path = opened["path"]
        self.add_user(admin, path, "manager1", "manager")
        self.add_user(admin, path, "clerk", "user")

        status, login = self.sign_in(path, "manager1")
        self.assertEqual(status, 200)
        manager = login["token"]
        self.assertEqual(login["user"]["role"], "manager")
        self.assertEqual(self.raw("GET", f"/api/backups?path={path}", manager)[0], 200)
        self.assertEqual(self.raw("GET", f"/api/users?path={path}", manager)[0], 403)
        self.assertEqual(self.raw("POST", "/api/users", manager,
                                  {"path": path, "username": "newbie", "password": self.PASSWORD, "role": "user"})[0], 403)

        status, login = self.sign_in(path, "clerk")
        self.assertEqual(status, 200)
        clerk = login["token"]
        self.assertEqual(login["user"]["role"], "user")
        self.assertEqual(self.raw("GET", f"/api/users?path={path}", clerk)[0], 403)
        self.assertEqual(self.raw("GET", f"/api/backups?path={path}", clerk)[0], 403)
        self.assertEqual(self.raw("POST", "/api/accounts", clerk,
                                  {"path": path, "action": "create", "name": "Synthetic Expense",
                                   "account_type": "EXPENSE"})[0], 403)
        self.assertEqual(self.raw("POST", "/api/users", clerk,
                                  {"path": path, "username": "newbie", "password": self.PASSWORD, "role": "user"})[0], 403)

        # A user may still view accounts and post an ordinary journal entry.
        status, accounts = self.raw("GET", f"/api/accounts?path={path}", clerk)
        self.assertEqual(status, 200)
        ids = {accounts["names"][a]: a for a in accounts["types"]}
        status, body = self.raw("POST", "/api/postings", clerk,
                                {"path": path, "posted_on": "2026-03-05", "description": "Clerk entry",
                                 "splits": [{"account_id": ids["Operating bank"], "value": "12.00"},
                                            {"account_id": ids["Office and administration"], "value": "-12.00"}]})
        self.assertEqual(status, 201, body)

        # A role change applies to a session that is already signed in; deactivation ends it.
        status, _body = self.raw("POST", "/api/users/role", admin,
                                 {"path": path, "username": "clerk", "role": "manager"})
        self.assertEqual(status, 200)
        self.assertEqual(self.raw("GET", f"/api/backups?path={path}", clerk)[0], 200)
        self.assertEqual(self.raw("POST", "/api/users/role", admin,
                                  {"path": path, "username": "clerk", "role": "user"})[0], 200)
        self.assertEqual(self.raw("GET", f"/api/backups?path={path}", clerk)[0], 403)
        self.assertEqual(self.raw("POST", "/api/users/active", admin,
                                  {"path": path, "username": "clerk", "active": False})[0], 200)
        self.assertEqual(self.raw("GET", f"/api/accounts?path={path}", clerk)[0], 401)
        self.assertEqual(self.sign_in(path, "clerk")[0], 401)

        # Signing out removes the token on the browser's own session list.
        self.assertEqual(self.raw("POST", "/api/logout", manager, {})[0], 200)
        self.assertEqual(self.raw("GET", f"/api/accounts?path={path}", manager)[0], 401)

    def test_login_is_confined_to_browser_workspace(self):
        outside = Path(self.browser.folder).parent / "Outside.aera"
        status, body = self.sign_in(str(outside), "owner")
        self.assertEqual(status, 403)
        self.assertIn("outside", body["error"])
        self.assertEqual(self.sign_in(str(Path(self.browser.folder) / "Missing.aera"), "owner")[0], 404)
        self.assertEqual(self.sign_in(str(Path(self.browser.folder) / "Wrong.txt"), "owner")[0], 400)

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

    def test_opening_another_company_keeps_existing_work_files(self):
        opened = json.loads(self.browser.new("Alpha"))
        path_a = Path(opened["path"])
        data = self.browser.download()
        digest = hashlib.sha256(data).hexdigest()
        opened_b = json.loads(self.browser.example())
        self.assertTrue(path_a.is_file())
        self.assertEqual(hashlib.sha256(path_a.read_bytes()).hexdigest(), digest)
        self.assertNotEqual(path_a, Path(opened_b["path"]))

    def test_invalid_upload_keeps_current_company_bytes_session_and_dirty_state(self):
        opened = json.loads(self.browser.new("Keep Me"))
        path = Path(opened["path"])
        accounts = self.call(opened, "GET", f"/api/accounts?path={opened['path']}")
        ids = {accounts["names"][a]: a for a in accounts["types"]}
        bank, other = ids["Operating bank"], ids["Office and administration"]
        self.call(opened, "POST", "/api/postings", {"posted_on": "2026-03-05", "description": "Still here",
                  "splits": [{"account_id": bank, "value": "25.00"}, {"account_id": other, "value": "-25.00"}]})
        before = path.read_bytes()
        self.assertTrue(json.loads(self.browser.status())["dirty"])
        with self.assertRaisesRegex(ValueError, "cannot be opened"):
            self.browser.upload("Broken.aera", b"not a company")
        self.assertEqual(self.browser.path, path)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.browser.folder.glob(".incoming-*")), [])
        postings = self.call(opened, "GET", f"/api/postings?path={opened['path']}")["postings"]
        self.assertEqual([p["description"] for p in postings], ["Still here"])
        self.assertTrue(json.loads(self.browser.status())["dirty"])

    def test_colliding_names_do_not_overwrite_existing_files(self):
        first = json.loads(self.browser.new("Same Name"))
        data_first = self.browser.download()
        second = json.loads(self.browser.new("Same Name"))
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(Path(first["path"]).read_bytes(), data_first)
        self.assertTrue(Path(second["path"]).is_file())

    def test_upload_with_a_colliding_name_keeps_the_open_file(self):
        opened = json.loads(self.browser.new("Copy"))
        original_path = Path(opened["path"])
        original = self.browser.download()
        self.browser.new("Second")
        other = self.browser.download()
        reopened = json.loads(self.browser.upload("Copy.aera", other))
        self.assertNotEqual(reopened["path"], str(original_path))
        self.assertEqual(original_path.read_bytes(), original)
        self.assertEqual(Path(reopened["path"]).read_bytes(), other)

    def test_dirty_flag_tracks_changes_and_download_clears_it(self):
        opened = json.loads(self.browser.new("Dirty Check"))
        self.assertFalse(opened["dirty"])
        accounts = self.call(opened, "GET", f"/api/accounts?path={opened['path']}")
        ids = {accounts["names"][a]: a for a in accounts["types"]}
        self.call(opened, "POST", "/api/postings", {"posted_on": "2026-03-05", "description": "Change",
                  "splits": [{"account_id": ids["Operating bank"], "value": "1.00"},
                             {"account_id": ids["Office and administration"], "value": "-1.00"}]})
        self.assertTrue(json.loads(self.browser.status())["dirty"])
        self.assertEqual(self.browser.snapshot(), self.browser.snapshot())
        self.assertTrue(json.loads(self.browser.status())["dirty"])
        self.browser.download()
        self.assertFalse(json.loads(self.browser.status())["dirty"])


class BrowserPageScriptTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is needed to check the page's JavaScript")
    def test_boot_and_worker_scripts_parse(self):
        for name in ("boot.js", "worker.js"):
            done = subprocess.run(["node", "--check", str(ROOT / "browser" / name)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr[:500])

    def test_boot_script_protects_unsaved_work_and_keeps_a_recovery_copy(self):
        source = (ROOT / "browser" / "boot.js").read_text(encoding="utf-8")
        for needed in ("indexedDB", "showSaveFilePicker", "beforeunload", "Discard changes and continue",
                       "Save to file, then continue", "Back to the open company", "aeraDirty"):
            self.assertIn(needed, source)
        self.assertNotRegex(source, r"(?<![A-Za-z.])(alert|prompt|confirm)\(")
        self.assertNotIn("old.unlink", (ROOT / "src" / "aera" / "browser.py").read_text(encoding="utf-8"))
        worker = (ROOT / "browser" / "worker.js").read_text(encoding="utf-8")
        self.assertIn("call === 'snapshot'", worker)

    def test_boot_sign_in_uses_the_open_company_and_keeps_the_shell_hidden(self):
        source = (ROOT / "browser" / "boot.js").read_text(encoding="utf-8")
        for needed in ("function showSignIn(file)", "function ensureSignInCompany()", "Sign in with one of them.",
                       "This file has user accounts", "attributeFilter: ['class']"):
            self.assertIn(needed, source)
        # The sign-in screen must hide every part of the signed-in application shell.
        self.assertRegex(source, r"for \(const id of \['shell', 'toolbar', 'signout', 'newwin', 'menu'\]\)")
        self.assertIn("const list = state.path ? [{ path: state.path, metadata:", source)


class NoQtTests(unittest.TestCase):
    def test_the_browser_app_loads_without_the_desktop_toolkit(self):
        import subprocess
        import sys
        code = "import sys; sys.modules['PySide6'] = None; import aera.browser, tempfile; aera.browser.Browser(tempfile.mkdtemp()).example()"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])

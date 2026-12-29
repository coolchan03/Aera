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

    def test_local_writes_budgets_attachments_and_backups_stay_inside_the_workspace(self):
        opened = json.loads(self.browser.example())
        path = opened["path"]
        accounts = self.call(opened, "GET", f"/api/accounts?path={path}")
        expense = next(i for i, n in accounts["names"].items() if n == "Office and administration")
        self.call(opened, "POST", "/api/budgets", {"name": "Browser budget", "rows": [
            {"account": expense, "period": "2026-01", "amount": "10.00"}]})
        self.assertIn("Browser budget",
                      [b["name"] for b in self.call(opened, "GET", f"/api/budgets?path={path}")])
        self.call(opened, "POST", "/api/benchmarks", {"metric": "synthetic", "value": "1", "unit": "USD",
                  "source": "fixture", "as_of": "2026-01-01", "limits": "test only"})
        self.call(opened, "POST", "/api/attachments", {"transaction_id": "synthetic-tx", "file_name": "note.txt",
                  "data_b64": "aGVsbG8="})
        attachments = self.call(opened, "GET", f"/api/attachments?path={path}")
        self.assertIn("note.txt", [a.get("file_name") for a in (attachments if isinstance(attachments, list)
                                                              else attachments.get("attachments", []))])
        root = str(Path(self.browser.folder) / "Aera backups")
        made = self.call(opened, "POST", "/api/backup/create", {"root": root})
        self.assertTrue(Path(made["folder"]).is_dir())
        listed = self.call(opened, "GET", f"/api/backups?path={path}&root={root}")
        self.assertEqual(len(listed), 1)
        status, body = self.raw("POST", "/api/backup/create", opened["token"],
                                {"path": path, "root": "/tmp/outside-the-workspace"})
        self.assertEqual(status, 403, body)
        status, body = self.raw("GET", f"/api/backups?path={path}&root=/tmp", opened["token"])
        self.assertEqual(status, 403, body)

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

    def test_encrypted_company_uploads_with_password_and_reopens_in_the_workspace(self):
        from aera import encryption
        opened = json.loads(self.browser.new("Locked Co", "synthetic-pass-2"))
        self.assertTrue(opened["encrypted"])
        data = self.browser.download()
        encryption.forget_key(opened["path"])

        other_folder = tempfile.TemporaryDirectory()
        self.addCleanup(other_folder.cleanup)
        other = Browser(Path(other_folder.name) / "work")
        with self.assertRaisesRegex(ValueError, "encrypted"):
            other.upload("Locked Co.aera", data)
        with self.assertRaisesRegex(ValueError, "Wrong company password"):
            other.upload("Locked Co.aera", data, "wrong-password")
        again = json.loads(other.upload("Locked Co.aera", data, "synthetic-pass-2"))
        self.assertTrue(again["encrypted"])

        def other_call(opened, method, url, body=None):
            headers = {"Authorization": "Bearer " + opened["token"], "Content-Type": "application/json"}
            reply = json.loads(other.request(method, url, json.dumps(headers),
                                             None if body is None else json.dumps(body)))
            self.assertLess(reply["status"], 300, reply["body"])
            return json.loads(reply["body"])

        accounts = other_call(again, "GET", f"/api/accounts?path={again['path']}")
        ids = {accounts["names"][a]: a for a in accounts["types"]}
        other_call(again, "POST", "/api/postings", {"posted_on": "2026-03-05", "description": "Encrypted entry",
                   "splits": [{"account_id": ids["Operating bank"], "value": "9.00"},
                              {"account_id": ids["Office and administration"], "value": "-9.00"}]})
        saved = other.download()
        encryption.forget_key(again["path"])
        reopened = json.loads(other.upload("Locked Co copy.aera", saved, "synthetic-pass-2"))
        postings = other_call(reopened, "GET", f"/api/postings?path={reopened['path']}")["postings"]
        self.assertEqual([p["description"] for p in postings], ["Encrypted entry"])

    def test_workspace_lists_and_reopens_companies_without_uploading_again(self):
        alpha = json.loads(self.browser.new("Alpha"))
        beta = json.loads(self.browser.new("Beta"))
        files = json.loads(self.browser.files())
        self.assertEqual(sorted(f["name"] for f in files), ["Alpha", "Beta"])
        self.assertTrue(next(f for f in files if f["name"] == "Beta")["current"])
        reopened = json.loads(self.browser.open_file(alpha["path"]))
        self.assertEqual(reopened["name"], "Alpha")
        self.assertEqual(self.browser.path, Path(alpha["path"]))
        with self.assertRaisesRegex(ValueError, "work folder"):
            self.browser.open_file(str(Path(self.browser.folder).parent / "Outside.aera"))

    def test_archived_bank_feed_and_server_ai_explain_that_they_are_unavailable(self):
        opened = json.loads(self.browser.new("Browser Limits"))
        path = opened["path"]
        status, status_body = self.raw("GET", f"/api/banking/simplefin?path={path}", opened["token"])
        self.assertEqual(status, 200)
        self.assertIn("archived", status_body["credential"]["error"].lower())
        for route, body in (("/api/banking/sync", {"access_url": ""}),
                            ("/api/banking/simplefin/connect", {"setup_token": "x"}),
                            ("/api/banking/simplefin/revoke", {})):
            status, answer = self.raw("POST", route, opened["token"], dict(body, path=path))
            self.assertEqual(status, 503, answer)
            self.assertIn("archived", answer["error"].lower())
        status, provider = self.raw("GET", f"/api/ai/provider?path={path}", opened["token"])
        self.assertEqual(status, 200)
        self.assertFalse(provider["status"]["api_key_set"])
        self.assertIn("desktop or server", provider["status"]["error"])
        for route, body in (("/api/ai/ask", {"question": "x"}), ("/api/ai/categorize", {}),
                            ("/api/ai/check", {}), ("/api/ai/provider", {"url": "http://example.invalid"}),
                            ("/api/ai/key", {"action": "save", "url": "https://example.invalid", "key": "x"}),
                            ("/api/ai/settings", {"url": "http://example.invalid", "model": "x"})):
            status, answer = self.raw("POST", route, opened["token"], dict(body, path=path))
            self.assertEqual(status, 503, answer)
            self.assertIn("desktop or server", answer["error"])
        status, answer = self.raw("POST", "/api/ocr/receipt", opened["token"], {"path": path, "data_b64": "aGVsbG8="})
        self.assertEqual(status, 503, answer)
        self.assertIn("Tesseract", answer["error"])
        status, answer = self.raw("POST", "/api/ocr/statement", opened["token"], {"path": path, "data_b64": "aGVsbG8="})
        self.assertEqual(status, 503, answer)
        self.assertIn("Tesseract", answer["error"])
        for route in ("/api/companies/create", "/api/demo"):
            status, answer = self.raw("POST", route, opened["token"], {"name": "X"})
            self.assertEqual(status, 403, answer)
            self.assertIn("browser start screen", answer["error"])

    def test_statement_with_a_pdf_text_layer_is_read_without_tesseract(self):
        import base64
        from reportlab.pdfgen import canvas
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        pdf = Path(folder.name) / "statement.pdf"
        canvas_obj = canvas.Canvas(str(pdf))
        canvas_obj.drawString(72, 720, "03/04/2026 Office Depot -42.10")
        canvas_obj.save()
        opened = json.loads(self.browser.new("Text Statement"))
        status, answer = self.raw("POST", "/api/ocr/statement", opened["token"], {
            "path": opened["path"], "file_name": "statement.pdf", "year": 2026,
            "data_b64": base64.b64encode(pdf.read_bytes()).decode()})
        self.assertEqual(status, 200, answer)
        self.assertEqual(len(answer["lines"]), 1)
        self.assertEqual(answer["lines"][0]["description"], "Office Depot")
        self.assertEqual(answer["lines"][0]["page"], 1)

    def test_open_file_encrypted_needs_its_password_and_keeps_the_open_company_on_failure(self):
        from aera import encryption
        opened = json.loads(self.browser.new("Encrypted Reopen", "synthetic-pass-3"))
        path = Path(opened["path"])
        encryption.forget_key(path)
        with self.assertRaisesRegex(ValueError, "encrypted"):
            self.browser.open_file(opened["path"])
        with self.assertRaisesRegex(ValueError, "Wrong company password"):
            self.browser.open_file(opened["path"], "wrong-password")
        self.assertEqual(self.browser.path, path)
        self.assertTrue(path.is_file())
        again = json.loads(self.browser.open_file(opened["path"], "synthetic-pass-3"))
        self.assertTrue(again["encrypted"])
        self.assertFalse(again["dirty"])

    def test_backup_restore_paths_are_confined_to_the_browser_workspace(self):
        opened = json.loads(self.browser.example())
        status, answer = self.raw("POST", "/api/backup/restore", opened["token"], {
            "path": opened["path"], "folder": str(Path(self.browser.folder) / "Aera backups"),
            "destination": "/tmp/escaped.aera"})
        self.assertEqual(status, 403, answer)
        self.assertIn("outside", answer["error"])
        self.assertFalse(Path("/tmp/escaped.aera").exists())
        status, answer = self.raw("POST", "/api/backup/create", opened["token"], {
            "path": opened["path"], "root": "../escaped-backups"})
        self.assertEqual(status, 403, answer)

    def test_backup_schedule_and_run_work_inside_the_browser_workspace_by_default(self):
        opened = json.loads(self.browser.example())
        path, token = opened["path"], opened["token"]
        schedule = self.call(opened, "GET", f"/api/backup/schedule?path={path}")
        self.assertTrue(Path(schedule["external_folder"]).resolve().is_relative_to(self.browser.folder))
        saved = self.call(opened, "POST", "/api/backup/schedule", {"keep": 2, "interval_days": 7})
        self.assertTrue(Path(saved["external_folder"]).resolve().is_relative_to(self.browser.folder))
        made = self.call(opened, "POST", "/api/backup/run", {"force": True})
        self.assertTrue(made["ran"])
        self.assertTrue(Path(made["backup"]["folder"]).resolve().is_relative_to(self.browser.folder))
        listed = self.call(opened, "GET", f"/api/backups?path={path}")
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["verified"])
        # An explicit relative folder also resolves inside the workspace, never against the process folder.
        made_again = self.call(opened, "POST", "/api/backup/create", {"root": "Named backups"})
        self.assertEqual(Path(made_again["folder"]).resolve().parent, (self.browser.folder / "Named backups").resolve())
        # Restore a backup to a new company file and reopen it.
        restored = self.call(opened, "POST", "/api/backup/restore", {
            "folder": made["backup"]["folder"], "destination": "Restored copy.aera"})
        self.assertTrue(Path(restored["path"]).is_file())
        again = json.loads(self.browser.open_file(restored["path"]))
        self.assertFalse(again["encrypted"])
        third = json.loads(self.browser.open_file(restored["path"]))
        self.assertEqual({k: v for k, v in third.items() if k != "token"},
                         {k: v for k, v in again.items() if k != "token"})
        self.assertTrue(third["token"])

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
        for needed in ("start-password", "fillWorkFiles", "call('files')", "open_file", "encrypted file",
                       "simplifySignIn", "boot-open-start", "openStart('signin')", "Back to sign in"):
            self.assertIn(needed, source)
        self.assertIn("call('files')", source)
        # Server-only sign-in controls are hidden in the browser edition.
        for needed in ("label[for=\"dir\"]", "loadCompanies", "login.querySelector('details')"):
            self.assertIn(needed, source)

    def test_boot_sign_in_uses_the_open_company_and_keeps_the_shell_hidden(self):
        source = (ROOT / "browser" / "boot.js").read_text(encoding="utf-8")
        for needed in ("function showSignIn(file)", "function ensureSignInCompany()", "Sign in with one of them.",
                       "This file has user accounts", "attributeFilter: ['class']"):
            self.assertIn(needed, source)
        # The sign-in screen must hide every part of the signed-in application shell.
        self.assertRegex(source, r"for \(const id of \['shell', 'toolbar', 'signout', 'newwin', 'menu'\]\)")
        self.assertIn("const list = state.path ? [{ path: state.path, metadata:", source)


class NoQtTests(unittest.TestCase):
    def test_pbkdf2_fallback_matches_the_standard_when_pyodide_hashlib_lacks_it(self):
        import os
        import sys
        code = ("import hashlib; del hashlib.pbkdf2_hmac; import aera.browser; "
                "print(hashlib.pbkdf2_hmac('sha256', b'password', b'salt', 1, 32).hex())")
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertEqual(done.stdout.strip(),
                         "120fb6cffcf8b32c43e7225256c4f837a86548c92ccc35480805987cb70be17b")

    def test_the_browser_app_loads_without_the_desktop_toolkit(self):
        import subprocess
        import sys
        code = "import sys; sys.modules['PySide6'] = None; import aera.browser, tempfile; aera.browser.Browser(tempfile.mkdtemp()).example()"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])

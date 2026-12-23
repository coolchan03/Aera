"""Web server boundaries: cross-site requests, host-level actions, folder confinement, live sessions."""
import http.client
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from aera import security, web
from aera.company import CompanyService
from aera.storage import CompanyStore
from tests.test_company import WorkflowOnlyEngine

PASSWORD = "synthetic-admin-pass"


class Server(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / ".runtime"
        base.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(prefix="aera-websec-", dir=base)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "companies"
        self.outside = Path(folder.name) / "outside"
        for path in (self.root, self.outside):
            path.mkdir()
        self.path = self.company(self.root / "In.aera")
        security.create_user(CompanyStore(self.path), "admin", PASSWORD, role="admin")
        self.server = web.make_server("127.0.0.1", 0, engine=WorkflowOnlyEngine(), root=self.root)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def company(self, path):
        CompanyService(WorkflowOnlyEngine()).create(path, name="Synthetic")
        return path

    def call(self, method, route, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        self.addCleanup(connection.close)
        sent = {"Content-Type": "application/json"}
        sent.update(headers or {})
        connection.request(method, route, None if body is None else json.dumps(body), sent)
        response = connection.getresponse()
        text = response.read().decode("utf-8")
        return response.status, (json.loads(text) if text.startswith(("{", "[")) else text)

    def login(self, username="admin"):
        status, data = self.call("POST", "/api/login",
                                 {"path": str(self.path), "username": username, "password": PASSWORD})
        self.assertEqual(status, 200, data)
        return {"Authorization": "Bearer " + data["token"]}


class CrossSiteTests(Server):
    def test_post_without_a_json_content_type_is_refused(self):
        status, _ = self.call("POST", "/api/demo", {"dir": str(self.root)}, {"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        self.assertFalse((self.root / "demo").exists())

    def test_a_host_name_that_is_not_local_is_refused(self):
        status, _ = self.call("GET", "/api/companies?dir=" + str(self.root), headers={"Host": "evil.example:80"})
        self.assertEqual(status, 403)

    def test_localhost_and_ip_address_hosts_are_accepted(self):
        for host in ("localhost:8000", "10.0.2.2:8000", "[::1]:8000"):
            status, _ = self.call("GET", "/api/companies?dir=" + str(self.root), headers={"Host": host})
            self.assertEqual(status, 200, host)

    def test_negative_content_length_is_refused(self):
        status, _ = self.call("POST", "/api/login", headers={"Content-Length": "-1"})
        self.assertEqual(status, 400)


class HostActionTests(Server):
    def test_setup_create_and_demo_are_only_for_this_computer(self):
        bare = self.company(self.root / "NoUsers.aera")
        with mock.patch.object(web.AeraWebHandler, "_local_client", return_value=False):
            for route, body in (("/api/setup", {"path": str(bare), "username": "x1", "password": PASSWORD}),
                                ("/api/companies/create", {"dir": str(self.root), "name": "New"}),
                                ("/api/demo", {"dir": str(self.root)})):
                status, _ = self.call("POST", route, body)
                self.assertEqual(status, 403, route)
            self.login()  # signing in from another device still works
        self.assertEqual(security.user_count(CompanyStore(bare)), 0)

    def test_paths_outside_the_company_folder_are_refused(self):
        stray = self.company(self.outside / "Stray.aera")
        for method, route, body in (
                ("GET", "/api/companies?dir=" + str(self.outside), None),
                ("GET", "/api/companies?dir=" + str(self.root / ".." / "outside"), None),
                ("POST", "/api/setup", {"path": str(stray), "username": "x1", "password": PASSWORD}),
                ("POST", "/api/login", {"path": str(stray), "username": "x1", "password": PASSWORD}),
                ("POST", "/api/companies/create", {"dir": str(self.outside), "name": "New"}),
                ("POST", "/api/demo", {"dir": str(self.outside)})):
            status, _ = self.call(method, route, body)
            self.assertEqual(status, 403, route)
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["Stray.aera"])


class LiveSessionTests(Server):
    def setUp(self):
        super().setUp()
        security.create_user(CompanyStore(self.path), "second", PASSWORD, role="admin")

    def test_a_deactivated_user_loses_the_open_session(self):
        auth = self.login("second")
        security.set_active(CompanyStore(self.path), "second", False)
        status, _ = self.call("GET", "/api/me", headers=auth)
        self.assertEqual(status, 401)

    def test_a_demoted_user_loses_the_old_permissions(self):
        auth = self.login("second")
        security.set_role(CompanyStore(self.path), "second", "user")
        status, _ = self.call("GET", "/api/users?path=" + str(self.path), headers=auth)
        self.assertEqual(status, 403)


class ScriptInjectionTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is needed to run the page's JavaScript")
    def test_quoted_handler_arguments_stay_one_string(self):
        functions = "\n".join(line for line in web.INDEX_HTML.splitlines()
                              if line.startswith(("const esc=", "function hq(")))
        attack = 'x");alert(1);//\\'
        script = functions + """
const attr=hq(%s);
const decoded=attr.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&');
let got=[]; new Function('f','f('+decoded+')')((...a)=>{got=a;});
process.stdout.write(JSON.stringify(got));
""" % json.dumps(attack)
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [attack])


class HandlerQuotingTests(unittest.TestCase):
    def test_no_handler_wraps_an_escaped_value_in_quotes(self):
        # The HTML parser decodes &#39; before the script runs, so '...esc(v)...' can be broken out of.
        import re
        source = Path(web.__file__).read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\\\\''\+esc\([^)]*\)", source), [])


class LockoutTests(Server):
    def attempt(self, password, username="admin"):
        return self.call("POST", "/api/login",
                         {"path": str(self.path), "username": username, "password": password})[0]

    def test_five_wrong_passwords_lock_that_name_even_for_the_right_one(self):
        for _ in range(5):
            self.assertEqual(self.attempt("wrong-password"), 401)
        self.assertEqual(self.attempt(PASSWORD), 429)

    def test_the_lock_ends_after_the_wait(self):
        with mock.patch.object(web.time, "monotonic", return_value=1000.0):
            for _ in range(5):
                self.attempt("wrong-password")
        with mock.patch.object(web.time, "monotonic", return_value=1000.0 + web.LOCKOUT_SECONDS + 1):
            self.assertEqual(self.attempt(PASSWORD), 200)

    def test_success_clears_the_count(self):
        for _ in range(4):
            self.attempt("wrong-password")
        self.assertEqual(self.attempt(PASSWORD), 200)
        for _ in range(4):
            self.assertEqual(self.attempt("wrong-password"), 401)


class TransportTests(unittest.TestCase):
    def test_a_network_address_needs_tls_or_an_explicit_opt_in(self):
        for host in ("0.0.0.0", "192.168.1.5", "server.lan"):
            with self.assertRaises(SystemExit):
                web.check_transport(host, None, False)
            web.check_transport(host, "cert.pem", False)
            web.check_transport(host, None, True)
        for host in ("127.0.0.1", "localhost", "::1"):
            web.check_transport(host, None, False)

    @unittest.skipUnless(shutil.which("openssl"), "openssl is needed to make a test certificate")
    def test_the_server_speaks_tls_when_given_a_certificate(self):
        import ssl
        from urllib.request import urlopen
        with tempfile.TemporaryDirectory() as folder:
            cert, key = Path(folder) / "c.pem", Path(folder) / "k.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                            "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
            server = web.make_server("127.0.0.1", 0, certfile=cert, keyfile=key)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                context = ssl.create_default_context(cafile=str(cert))
                url = f"https://127.0.0.1:{server.server_address[1]}/"
                with urlopen(url, context=context, timeout=10) as response:
                    self.assertIn(b"Aera Web", response.read())
            finally:
                server.shutdown()
                server.server_close()
